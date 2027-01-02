"""Build first-round normal-month CP-SAT models, pre-rest reselection, and feasibility diagnostics."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from itertools import combinations, product
from math import comb, isfinite, prod
from random import Random
from time import monotonic
from typing import Any, Literal
from uuid import UUID

from ortools.sat.python import cp_model

from .calendar import Day, expand
from .contracts import Configuration, Fixed, IndependentSlot
from .domain import Assignment, RoleClosureRecord, SubstitutionNeed
from .policy import effective_policy
from .rest import MonthInput, build_month_input
from .staffing import daily_role_minimums
from .validation import violations

LegalStatus = Literal["FEASIBLE", "INFEASIBLE", "NO_SOLUTION_FOUND", "MODEL_INVALID"]
AttemptStatus = Literal["FEASIBLE", "INFEASIBLE", "TIMEOUT", "MODEL_INVALID"]


@dataclass(frozen=True)
class InfeasibilityDiagnostic:
    code: str
    rule_id: str
    message: str
    date: date | None = None
    shift_id: UUID | None = None
    role_id: UUID | None = None
    original_staff_id: UUID | None = None
    details: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class BuiltNormalMonth:
    model: cp_model.CpModel
    actual_variables: dict[Assignment, cp_model.IntVar]
    virtual_variables: dict[Assignment, cp_model.IntVar]
    role_closures: tuple[RoleClosureRecord, ...]
    substitution_needs: tuple[SubstitutionNeed, ...]
    diagnostics: tuple[InfeasibilityDiagnostic, ...]


@dataclass(frozen=True)
class PreRestAttempt:
    attempt_index: int
    seed: int
    rest_dates_by_staff: dict[UUID, tuple[date, ...]]
    status: AttemptStatus
    elapsed_seconds: float
    diagnostics: tuple[InfeasibilityDiagnostic, ...] = ()


@dataclass(frozen=True)
class NormalMonthResult:
    status: LegalStatus
    stop_reason: str
    month_input: MonthInput
    actual_assignments: tuple[Assignment, ...]
    virtual_assignments: tuple[Assignment, ...]
    role_closures: tuple[RoleClosureRecord, ...]
    substitution_needs: tuple[SubstitutionNeed, ...]
    attempts: tuple[PreRestAttempt, ...]
    diagnostics: tuple[InfeasibilityDiagnostic, ...]
    all_combinations_exhausted: bool
    remaining_budget_seconds: float
    validation_errors: tuple[str, ...] = ()


def _shifts_overlap(shifts: Mapping[UUID, Any], a: UUID, b: UUID) -> bool:
    sa, sb = shifts[a], shifts[b]
    return sa.start_time < sb.end_time and sb.start_time < sa.end_time


def _analyze_day_substitutions(
    config: Configuration,
    day_date: date,
    available: Mapping[UUID, frozenset[UUID]],
    off: Mapping[UUID, frozenset[UUID]],
    required: Mapping[UUID, frozenset[UUID]],
    fixed: Sequence[Fixed],
    rests_today: frozenset[UUID],
    max_shifts: int,
) -> tuple[
    list[Fixed],
    list[RoleClosureRecord],
    list[SubstitutionNeed],
    list[InfeasibilityDiagnostic],
    set[tuple[UUID, date]],
]:
    shifts = {s.shift_id: s for s in config.shifts}
    ft_staff = sorted((s for s in config.staff if s.employment_type == "FT"), key=lambda row: row.staff_id)

    unavailable_fixed: list[Fixed] = []
    closures: list[RoleClosureRecord] = []
    for f in fixed:
        staff_avail = available.get(f.staff_id, frozenset()) - off.get(f.staff_id, frozenset())
        if not (f.shift_id in staff_avail and f.staff_id not in rests_today):
            unavailable_fixed.append(f)
            if not f.allow_substitution:
                closures.append(
                    RoleClosureRecord(
                        date=day_date,
                        shift_id=f.shift_id,
                        role_id=f.role_id,
                        original_staff_id=f.staff_id,
                    )
                )

    closed_cells = {(c.shift_id, c.role_id) for c in closures}
    unavailable_ids = {f.template_id for f in unavailable_fixed}
    immovable_by_staff: dict[UUID, list[Fixed]] = defaultdict(list)
    for f in fixed:
        if f.template_id not in unavailable_ids and (f.shift_id, f.role_id) not in closed_cells:
            immovable_by_staff[f.staff_id].append(f)

    sub_needs: list[SubstitutionNeed] = []
    diagnostics: list[InfeasibilityDiagnostic] = []
    forced_occupied: set[tuple[UUID, date]] = set()

    needed_per_cell: dict[tuple[UUID, UUID], list[Fixed]] = defaultdict(list)
    for f in unavailable_fixed:
        if f.allow_substitution and (f.shift_id, f.role_id) not in closed_cells:
            needed_per_cell[f.shift_id, f.role_id].append(f)

    for (shift_id, role_id), missing_fixed in needed_per_cell.items():
        for f in missing_fixed:
            eligible: list[UUID] = []
            excluded: dict[UUID, tuple[str, ...]] = {}
            for s in ft_staff:
                person = s.staff_id
                if person == f.staff_id or role_id not in s.role_ids:
                    continue
                reasons: list[str] = []
                if shift_id not in available.get(person, frozenset()):
                    reasons.append("REGULAR_UNAVAILABLE")
                if shift_id in off.get(person, frozenset()):
                    reasons.append("PERSONAL_OFF")
                if person in rests_today:
                    reasons.append("SYSTEM_PRE_REST")
                immovable = immovable_by_staff.get(person, [])
                if len(immovable) >= max_shifts:
                    reasons.append("DAILY_SHIFT_LIMIT_REACHED")
                if any(im.shift_id == shift_id for im in immovable):
                    reasons.append("FIXED_SHIFT_CONFLICT")
                elif any(_shifts_overlap(shifts, im.shift_id, shift_id) for im in immovable):
                    reasons.append("FIXED_TIME_OVERLAP")
                req_shifts = required.get(person, frozenset())
                if any(rs != shift_id and _shifts_overlap(shifts, rs, shift_id) for rs in req_shifts):
                    reasons.append("REQUIRED_TIME_OVERLAP")
                if reasons:
                    excluded[person] = tuple(reasons)
                else:
                    eligible.append(person)

            need = SubstitutionNeed(
                date=day_date,
                shift_id=shift_id,
                role_id=role_id,
                original_staff_id=f.staff_id,
                eligible_candidates=tuple(eligible),
                excluded_reasons=excluded,
            )
            sub_needs.append(need)
            if len(eligible) < len(missing_fixed):
                diagnostics.append(
                    InfeasibilityDiagnostic(
                        code="NO_LEGAL_SUBSTITUTE",
                        rule_id="CPF-REQ-009",
                        message="原固定人員請假且無足夠合法代班正職",
                        date=day_date,
                        shift_id=shift_id,
                        role_id=role_id,
                        original_staff_id=f.staff_id,
                        details={
                            "needed": len(missing_fixed),
                            "eligibleCount": len(eligible),
                            "excluded": {str(k): list(v) for k, v in excluded.items()},
                        },
                    )
                )
            elif len(eligible) == len(missing_fixed):
                for person in eligible:
                    forced_occupied.add((person, day_date))

    return unavailable_fixed, closures, sub_needs, diagnostics, forced_occupied


def _add_day_model(
    model: cp_model.CpModel,
    target_vars: dict[Assignment, cp_model.IntVar],
    config: Configuration,
    day_date: date,
    weekday: int,
    open_shifts: frozenset[UUID],
    available: Mapping[UUID, frozenset[UUID]],
    off: Mapping[UUID, frozenset[UUID]],
    required: Mapping[UUID, frozenset[UUID]],
    fixed: Sequence[Fixed],
    rests_today: frozenset[UUID],
    max_shifts: int,
    rest_vars: dict | None = None,
) -> tuple[list[RoleClosureRecord], list[SubstitutionNeed], list[InfeasibilityDiagnostic]]:
    shifts = {s.shift_id: s for s in config.shifts}
    unavailable_fixed, closures, sub_needs, diagnostics, _ = _analyze_day_substitutions(
        config=config,
        day_date=day_date,
        available=available,
        off=off,
        required=required,
        fixed=fixed,
        rests_today=rests_today,
        max_shifts=max_shifts,
    )
    unavailable_ids = {f.template_id for f in unavailable_fixed}
    closed = {(c.shift_id, c.role_id) for c in closures}

    staffing: dict[tuple[UUID, UUID], list[cp_model.IntVar]] = defaultdict(list)
    at_shift: dict[tuple[UUID, UUID], list[cp_model.IntVar]] = defaultdict(list)
    staff_work: dict[UUID, list[tuple[UUID, cp_model.IntVar]]] = defaultdict(list)
    role_day: dict[tuple[UUID, UUID], list[cp_model.IntVar]] = defaultdict(list)

    slots = [s for s in config.coverage.slots if s.weekday == weekday and s.shift_id in open_shifts]
    for slot in slots:
        shift = slot.shift_id
        roles = (
            [(slot.role_id, slot.maximum_count)]
            if isinstance(slot, IndependentSlot)
            else [(r.role_id, r.maximum_count) for r in slot.role_requirements]
        )
        for role, upper in roles:
            if (shift, role) in closed or not upper or not slot.maximum_count:
                continue
            for s in config.staff:
                person = s.staff_id
                if (
                    s.employment_type != "FT"
                    or role not in s.role_ids
                    or shift not in available.get(person, frozenset())
                    or person in rests_today
                    or shift in off.get(person, frozenset())
                ):
                    continue
                row = Assignment(person, day_date, shift, role)
                assigned = model.new_bool_var("assignment")
                target_vars[row] = assigned
                staffing[shift, role].append(assigned)
                at_shift[person, shift].append(assigned)
                staff_work[person].append((shift, assigned))
                role_day[role, person].append(assigned)

    for s in config.staff:
        person = s.staff_id
        if s.employment_type != "FT":
            continue
        work = staff_work[person]
        if work:
            total = sum(v for _, v in work)
            rest = (rest_vars or {}).get((person, day_date), 0)
            model.add(total >= 1 - rest)
            model.add(total <= max_shifts * (1 - rest))
        # CPF-REQ-007: at most one role per person per shift; CPF-REQ-005: no overlapping shifts.
        seen_shifts = {sh for sh, _ in work}
        for sh in seen_shifts:
            if len(at_shift[person, sh]) > 1:
                model.add(sum(at_shift[person, sh]) <= 1)
        for (a, x), (b, y) in combinations(work, 2):
            if a != b and _shifts_overlap(shifts, a, b):
                model.add(x + y <= 1)
        for shift in required.get(person, ()):
            model.add(sum(at_shift[person, shift]) == 1)

    replacements: dict[tuple[UUID, UUID], int] = defaultdict(int)
    for f in fixed:
        cell = (f.shift_id, f.role_id)
        if cell in closed:
            continue
        if f.template_id in unavailable_ids:
            if f.allow_substitution:
                replacements[cell] += 1
        else:
            model.add(target_vars.get(Assignment(f.staff_id, day_date, f.shift_id, f.role_id), 0) == 1)
            replacements[cell] += 1
    for cell, minimum in replacements.items():
        model.add(sum(staffing[cell]) >= minimum)

    for slot in slots:
        shift = slot.shift_id
        if isinstance(slot, IndependentSlot):
            if (shift, slot.role_id) in closed:
                continue
            total = sum(staffing[shift, slot.role_id])
        else:
            total = 0
            for r in slot.role_requirements:
                if (shift, r.role_id) not in closed:
                    count = sum(staffing[shift, r.role_id])
                    model.add_linear_constraint(count, r.minimum_count, r.maximum_count)
                    total += count
        model.add_linear_constraint(total, slot.minimum_full_time, slot.maximum_count)

    # Automatic bounds already follow from the shift constraints and each employee's daily limit.
    if config.coverage.daily_distinct_minimums:
        for role_id, minimum in daily_role_minimums(config, weekday, open_shifts, closed, max_shifts).items():
            present = []
            for (role, _), work in role_day.items():
                if role != role_id:
                    continue
                worked = model.new_bool_var("distinct_person")
                model.add_max_equality(worked, work)
                present.append(worked)
            model.add(sum(present) >= minimum)

    return closures, sub_needs, diagnostics


def build_normal(config: Configuration, days: Sequence[Day], rests: Mapping[UUID, Sequence[date]]):
    """Backwards-compatible feasibility model builder for explicit day slices."""
    model = cp_model.CpModel()
    variables: dict[Assignment, cp_model.IntVar] = {}
    for day in days:
        if day.special_closed or not day.open_shifts:
            continue
        rests_today = frozenset(p for p, rdates in rests.items() if day.date in rdates)
        _add_day_model(
            model=model,
            target_vars=variables,
            config=config,
            day_date=day.date,
            weekday=day.weekday,
            open_shifts=day.open_shifts,
            available=day.available,
            off=day.off,
            required=day.required,
            fixed=day.fixed,
            rests_today=rests_today,
            max_shifts=2,
        )
    return model, variables


def normal(config: Configuration, days: Sequence[Day], rests: Mapping[UUID, Sequence[date]]):
    """Backwards-compatible single-shot feasibility solver."""
    model, variables = build_normal(config, days, rests)
    error = model.validate()
    if error:
        raise ValueError(error)
    solver = cp_model.CpSolver()
    solver.parameters.num_search_workers = 1
    solver.parameters.max_time_in_seconds = 5
    status = solver.solve(model)
    if status == cp_model.INFEASIBLE:
        return None
    if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        raise RuntimeError(solver.status_name(status))
    return [row for row, var in variables.items() if solver.value(var)]


def selected_input(mi, rest_vars, solver):
    if not rest_vars:
        return mi
    return mi.with_rest_selection(
        selected_rests={
            sid: tuple(
                d for d in plan.candidate_dates if solver.value(rest_vars[sid, d])
            )
            if plan.rest_dates
            else ()
            for sid, plan in mi.rest_plans.items()
        }
    )


def build_normal_month(
    month_input: MonthInput, *, include_virtual_weekly: bool = True, rest_vars=None
) -> BuiltNormalMonth:
    """Build full-month normal CP-SAT model separating actual in-month days and virtual weekly-pattern days."""
    model = cp_model.CpModel()
    actual_vars: dict[Assignment, cp_model.IntVar] = {}
    virtual_vars: dict[Assignment, cp_model.IntVar] = {}
    all_closures: list[RoleClosureRecord] = []
    all_sub_needs: list[SubstitutionNeed] = []
    all_diagnostics: list[InfeasibilityDiagnostic] = []

    max_shifts = month_input.policy["dailyRules"]["maxShifts"]
    rests_map = {sid: plan.rest_dates for sid, plan in month_input.rest_plans.items()}

    if rest_vars is not None:
        rests_map = {}
        for sid, plan in month_input.rest_plans.items():
            if plan.rest_dates:
                for d in plan.candidate_dates:
                    rest_vars[sid, d] = model.new_bool_var("pre_rest")
                model.add(sum(rest_vars[sid, d] for d in plan.candidate_dates) == len(plan.rest_dates))

    for day in month_input.days:
        if day.counts_for_month_metrics:
            rests_today = frozenset(p for p, rdates in rests_map.items() if day.date in rdates)
            closures, sub_needs, diags = _add_day_model(
                model=model,
                target_vars=actual_vars,
                config=month_input.config,
                day_date=day.date,
                weekday=day.weekday,
                open_shifts=day.open_shifts,
                available=day.available,
                off=day.off,
                required=day.required,
                fixed=day.fixed,
                rest_vars=rest_vars,
                rests_today=rests_today,
                max_shifts=max_shifts,
            )
            all_closures.extend(closures)
            all_sub_needs.extend(sub_needs)
            all_diagnostics.extend(diags)
        elif include_virtual_weekly and day.virtual_weekly is not None:
            _add_day_model(
                model=model,
                target_vars=virtual_vars,
                config=month_input.config,
                day_date=day.date,
                weekday=day.weekday,
                open_shifts=day.weekly_pattern_open_shifts,
                available=day.weekly_pattern_available,
                off={},
                required={},
                fixed=day.weekly_pattern_fixed,
                rests_today=frozenset(),
                max_shifts=max_shifts,
            )

    return BuiltNormalMonth(
        model=model,
        actual_variables=actual_vars,
        virtual_variables=virtual_vars,
        role_closures=tuple(all_closures),
        substitution_needs=tuple(all_sub_needs),
        diagnostics=tuple(all_diagnostics),
    )


def _total_rest_combinations(month_input: MonthInput) -> int:
    counts = [
        comb(len(plan.candidate_dates), min(len(plan.candidate_dates), plan.whole_days_needed))
        for plan in month_input.rest_plans.values()
    ]
    return prod(counts) if counts else 1


def _rest_signature(rest_dates_by_staff: Mapping[UUID, tuple[date, ...]]) -> tuple[tuple[UUID, tuple[date, ...]], ...]:
    return tuple((sid, tuple(rest_dates_by_staff[sid])) for sid in sorted(rest_dates_by_staff))


def _iter_rest_combinations(
    base_input: MonthInput,
    *,
    seed: int,
    max_attempts: int,
    total_combinations: int,
    candidate_rest_combinations: Sequence[Mapping[UUID, Sequence[date]]] | None,
) -> Iterator[tuple[int, MonthInput, dict[UUID, tuple[date, ...]], bool]]:
    """Lazily yield unique (attempt_seed, attempt_input, combo, is_final_known) tuples."""
    ft_ids = sorted(base_input.rest_plans)
    seen: set[tuple[tuple[UUID, tuple[date, ...]], ...]] = set()
    emitted = 0

    if candidate_rest_combinations is not None:
        unique_items: list[tuple[int, MonthInput, dict[UUID, tuple[date, ...]]]] = []
        for idx, raw_combo in enumerate(candidate_rest_combinations):
            if len(unique_items) >= max_attempts:
                break
            attempt_seed = seed + idx
            attempt_input = base_input.with_rest_selection(seed=attempt_seed, selected_rests=raw_combo)
            combo = {sid: attempt_input.rest_plans[sid].rest_dates for sid in ft_ids}
            sig = _rest_signature(combo)
            if sig in seen:
                continue
            seen.add(sig)
            unique_items.append((attempt_seed, attempt_input, combo))
        last_idx = len(unique_items) - 1
        for idx, (attempt_seed, attempt_input, combo) in enumerate(unique_items):
            yield attempt_seed, attempt_input, combo, (idx == last_idx)
        return

    if total_combinations <= max_attempts:
        per_staff_choices = [
            list(
                combinations(
                    base_input.rest_plans[sid].candidate_dates,
                    min(len(base_input.rest_plans[sid].candidate_dates), base_input.rest_plans[sid].whole_days_needed),
                )
            )
            for sid in ft_ids
        ]
        all_combos = [
            {sid: tuple(choice) for sid, choice in zip(ft_ids, combo, strict=True)}
            for combo in product(*per_staff_choices)
        ]
        rng = Random(seed)
        rng.shuffle(all_combos)
        last_idx = len(all_combos) - 1
        for idx, combo in enumerate(all_combos):
            attempt_seed = seed + idx
            attempt_input = base_input.with_rest_selection(seed=attempt_seed, selected_rests=combo)
            yield attempt_seed, attempt_input, combo, (idx == last_idx)
        return

    probe_limit = max_attempts * 8
    for step in range(probe_limit):
        if emitted >= max_attempts:
            break
        attempt_seed = seed + step
        attempt_input = base_input.with_rest_selection(seed=attempt_seed)
        combo = {sid: attempt_input.rest_plans[sid].rest_dates for sid in ft_ids}
        sig = _rest_signature(combo)
        if sig in seen:
            continue
        seen.add(sig)
        emitted += 1
        yield attempt_seed, attempt_input, combo, (emitted == max_attempts)


def _max_non_overlapping_shifts(
    shifts: Mapping[UUID, Any],
    shift_ids: set[UUID],
    max_shifts: int,
) -> int:
    if not shift_ids or max_shifts <= 0:
        return 0
    ordered = list(shift_ids)
    if len(ordered) <= 1 or max_shifts == 1:
        return 1
    best = 1
    for i, a in enumerate(ordered):
        for b in ordered[i + 1 :]:
            if not _shifts_overlap(shifts, a, b):
                best = max(best, 2)
                if best >= max_shifts:
                    return max_shifts
    if max_shifts <= 2:
        return min(best, max_shifts)
    # General fallback for max_shifts > 2
    def _bt(idx: int, chosen: list[UUID]) -> int:
        res = len(chosen)
        if res == max_shifts or idx == len(ordered):
            return res
        cand = ordered[idx]
        if all(not _shifts_overlap(shifts, cand, prev) for prev in chosen):
            res = max(res, _bt(idx + 1, [*chosen, cand]))
        return max(res, _bt(idx + 1, chosen))

    return _bt(0, [])


def _analyze_day_supply_demand(
    config: Configuration,
    day: Day,
    *,
    closed_cells: set[tuple[UUID, UUID]],
    rests_today: frozenset[UUID],
    max_shifts: int,
    check_excess_staff: bool,
    optional_rests: frozenset[UUID] = frozenset(),
) -> list[InfeasibilityDiagnostic]:
    """Check actionable daily supply/demand infeasibility (CPF-REQ-030)."""
    if not day.open_shifts:
        return []
    shifts_map = {s.shift_id: s for s in config.shifts}
    open_shifts = set(day.open_shifts)
    role_open = {
        r.role_id: {s for w in r.weekly_open if w.weekday == day.weekday for s in w.shift_ids}
        for r in config.roles
    }
    slots = [s for s in config.coverage.slots if s.weekday == day.weekday and s.shift_id in open_shifts]
    if not slots:
        return []

    ft_staff = [s for s in config.staff if s.employment_type == "FT"]
    staff_shifts: dict[UUID, set[UUID]] = defaultdict(set)
    staff_by_shift_role: dict[tuple[UUID, UUID], set[UUID]] = defaultdict(set)
    staff_by_shift: dict[UUID, set[UUID]] = defaultdict(set)
    staff_by_role: dict[UUID, set[UUID]] = defaultdict(set)

    for shift in open_shifts:
        for role_id, r_shifts in role_open.items():
            if shift not in r_shifts or (shift, role_id) in closed_cells:
                continue
            for s in ft_staff:
                person = s.staff_id
                if (
                    role_id not in s.role_ids
                    or shift not in day.available.get(person, frozenset())
                    or person in rests_today
                    or shift in day.off.get(person, frozenset())
                ):
                    continue
                staff_shifts[person].add(shift)
                staff_by_shift_role[shift, role_id].add(person)
                staff_by_shift[shift].add(person)
                staff_by_role[role_id].add(person)

    diags: list[InfeasibilityDiagnostic] = []
    required_min_total = 0
    max_slots_total = 0

    for slot in slots:
        sh = slot.shift_id
        if isinstance(slot, IndependentSlot):
            if (sh, slot.role_id) in closed_cells:
                continue
            required_min_total += slot.minimum_full_time
            max_slots_total += slot.maximum_count
            avail_cnt = len(staff_by_shift_role[sh, slot.role_id])
            if avail_cnt < slot.minimum_full_time:
                diags.append(
                    InfeasibilityDiagnostic(
                        code="DAILY_STAFF_SHORTAGE_FOR_MINIMUM",
                        rule_id="CPF-REQ-004",
                        message=f"{day.date.isoformat()} 該班可用正職人數({avail_cnt})少於最低正職需求({slot.minimum_full_time})",
                        date=day.date,
                        shift_id=sh,
                        role_id=slot.role_id,
                        details={
                            "shortageKind": "SLOT_MINIMUM_FT",
                            "availableStaffCount": avail_cnt,
                            "requiredMinimumShifts": slot.minimum_full_time,
                        },
                    )
                )
        else:
            open_reqs = [r for r in slot.role_requirements if (sh, r.role_id) not in closed_cells]
            if not open_reqs:
                continue
            effective_max = min(slot.maximum_count, sum(r.maximum_count for r in open_reqs))
            required_min_total += slot.minimum_full_time
            max_slots_total += effective_max
            avail_shift_cnt = len(staff_by_shift[sh])
            if avail_shift_cnt < slot.minimum_full_time:
                diags.append(
                    InfeasibilityDiagnostic(
                        code="DAILY_STAFF_SHORTAGE_FOR_MINIMUM",
                        rule_id="CPF-REQ-004",
                        message=f"{day.date.isoformat()} 該班可用正職人數({avail_shift_cnt})少於最低正職需求({slot.minimum_full_time})",
                        date=day.date,
                        shift_id=sh,
                        details={
                            "shortageKind": "SLOT_MINIMUM_FT",
                            "availableStaffCount": avail_shift_cnt,
                            "requiredMinimumShifts": slot.minimum_full_time,
                        },
                    )
                )
            for req in open_reqs:
                role_avail = len(staff_by_shift_role[sh, req.role_id])
                if role_avail < req.minimum_count:
                    diags.append(
                        InfeasibilityDiagnostic(
                            code="DAILY_STAFF_SHORTAGE_FOR_MINIMUM",
                            rule_id="CPF-REQ-004",
                            message=f"{day.date.isoformat()} 該職務可用正職人數({role_avail})少於最低需求({req.minimum_count})",
                            date=day.date,
                            shift_id=sh,
                            role_id=req.role_id,
                            details={
                                "shortageKind": "ROLE_MINIMUM",
                                "availableStaffCount": role_avail,
                                "requiredMinimumShifts": req.minimum_count,
                            },
                        )
                    )

    max_assignable_shifts = sum(
        _max_non_overlapping_shifts(shifts_map, shs, max_shifts) for shs in staff_shifts.values()
    )
    if max_assignable_shifts < required_min_total:
        diags.append(
            InfeasibilityDiagnostic(
                code="DAILY_STAFF_SHORTAGE_FOR_MINIMUM",
                rule_id="CPF-REQ-004",
                message=(
                    f"{day.date.isoformat()} 全日可用正職最大可排班數({max_assignable_shifts})"
                    f"少於當日最低正職需求總和({required_min_total})"
                ),
                date=day.date,
                details={
                    "shortageKind": "DAILY_TOTAL_SHIFTS",
                    "availableStaffCount": len(staff_shifts),
                    "maxAssignableShifts": max_assignable_shifts,
                    "requiredMinimumShifts": required_min_total,
                },
            )
        )

    for role_id, minimum in daily_role_minimums(config, day.weekday, open_shifts, closed_cells, max_shifts).items():
        distinct_avail = len(staff_by_role[role_id])
        if distinct_avail < minimum:
            diags.append(
                InfeasibilityDiagnostic(
                    code="DAILY_STAFF_SHORTAGE_FOR_MINIMUM",
                    rule_id="CPF-REQ-006",
                    message=(
                        f"{day.date.isoformat()} 可用不同正職人數({distinct_avail})"
                        f"少於當日不同正職最低要求({minimum})"
                    ),
                    date=day.date,
                    role_id=role_id,
                    details={
                        "shortageKind": "DAILY_DISTINCT_STAFF",
                        "availableStaffCount": distinct_avail,
                        "requiredMinimumShifts": minimum,
                    },
                )
            )

    if check_excess_staff:
        active_staff_count = len(staff_shifts.keys() - optional_rests)
        if active_staff_count > max_slots_total:
            diags.append(
                InfeasibilityDiagnostic(
                    code="DAILY_CAPACITY_EXCEEDED_BY_STAFF",
                    rule_id="CPF-REQ-020",
                    message=(
                        f"{day.date.isoformat()} 必須上班之正職人數({active_staff_count})"
                        f"超過當日開放總名額上限({max_slots_total})"
                    ),
                    date=day.date,
                    details={
                        "activeStaffCount": active_staff_count,
                        "maxTotalSlots": max_slots_total,
                        "excessStaff": active_staff_count - max_slots_total,
                    },
                )
            )

    return diags


def _analyze_attempt_supply_demand(
    month_input: MonthInput,
    rests_by_staff: Mapping[UUID, tuple[date, ...]],
    role_closures: Sequence[RoleClosureRecord],
    max_shifts: int,
    *,
    joint: bool = False,
) -> tuple[InfeasibilityDiagnostic, ...]:
    closed_by_date: dict[date, set[tuple[UUID, UUID]]] = defaultdict(set)
    for rc in role_closures:
        closed_by_date[rc.date].add((rc.shift_id, rc.role_id))
    found: list[InfeasibilityDiagnostic] = []
    for day in month_input.days:
        optional_rests = frozenset()
        if not day.counts_for_month_metrics:
            if not joint or day.virtual_weekly is None:
                continue
            # Virtual calendar padding has no pre-rest decisions.
            day = replace(day, open_shifts=day.weekly_pattern_open_shifts,
                          available=day.weekly_pattern_available, fixed=day.weekly_pattern_fixed,
                          off={}, required={})
            _, closures, _, _, _ = _analyze_day_substitutions(
                config=month_input.config, day_date=day.date, available=day.available,
                off={}, required={}, fixed=day.fixed, rests_today=frozenset(), max_shifts=max_shifts)
            closed_by_date[day.date].update((c.shift_id, c.role_id) for c in closures)
        elif joint:
            # A shortage must hold even with everyone present. For excess,
            # count only people who cannot take a system rest on this date.
            optional_rests = frozenset(sid for sid, plan in month_input.rest_plans.items()
                                       if plan.rest_dates and day.date in plan.candidate_dates)
        rests_today = frozenset(sid for sid, dates in rests_by_staff.items() if day.date in dates)
        found.extend(
            _analyze_day_supply_demand(
                month_input.config,
                day,
                closed_cells=closed_by_date[day.date],
                rests_today=rests_today,
                max_shifts=max_shifts,
                check_excess_staff=True,
                optional_rests=optional_rests,
            )
        )
    return tuple(found)


def _pre_rest_independent_analysis(
    config: Configuration,
    days: Sequence[Day],
    max_shifts: int,
) -> tuple[
    tuple[RoleClosureRecord, ...],
    tuple[SubstitutionNeed, ...],
    tuple[InfeasibilityDiagnostic, ...],
    frozenset[tuple[UUID, date]],
]:
    """Evaluate fixed closures, forced substitutes, and zero-rest infeasibility before pre-rest planning."""
    closures: list[RoleClosureRecord] = []
    sub_needs: list[SubstitutionNeed] = []
    diagnostics: list[InfeasibilityDiagnostic] = []
    forced_occupied: set[tuple[UUID, date]] = set()
    for day in days:
        if not day.counts_for_month_metrics:
            continue
        closed_cells, day_closures, day_sub_needs, day_diags, day_forced = _analyze_day_substitutions(
            config=config,
            day_date=day.date,
            available=day.available,
            off=day.off,
            required=day.required,
            fixed=day.fixed,
            rests_today=frozenset(),
            max_shifts=max_shifts,
        )
        closures.extend(day_closures)
        sub_needs.extend(day_sub_needs)
        diagnostics.extend(day_diags)
        forced_occupied.update(day_forced)
    return tuple(closures), tuple(sub_needs), tuple(diagnostics), frozenset(forced_occupied)


def solve_legal_normal_month(
    config: Configuration | Mapping[str, Any],
    *,
    policy: Mapping[str, Any] | None = None,
    seed: int = 0,
    occupied: Iterable[tuple[UUID, date]] = (),
    max_attempts: int = 32,
    total_budget_seconds: float = 120.0,
    per_attempt_seconds: float = 5.0,
    candidate_rest_combinations: Sequence[Mapping[UUID, Sequence[date]]] | None = None,
    clock: Callable[[], float] = monotonic,
    deadline: float | None = None,
    on_attempt: Callable[[int], None] | None = None,
    joint: bool = False,
) -> NormalMonthResult:
    """Solve legal normal-month feasibility across pre-rest combinations within a shared deadline."""
    if max_attempts <= 0:
        raise ValueError("max_attempts must be positive")
    if (
        not isfinite(total_budget_seconds)
        or not isfinite(per_attempt_seconds)
        or total_budget_seconds <= 0
        or per_attempt_seconds <= 0
    ):
        raise ValueError("Time budgets must be finite and positive")

    if deadline is None:
        start_time = clock()
        deadline = start_time + total_budget_seconds
    validated = config if isinstance(config, Configuration) else Configuration.model_validate(config)
    resolved_policy = effective_policy(validated) if policy is None else dict(policy)
    max_shifts = resolved_policy["dailyRules"]["maxShifts"]

    # Analyze zero-rest fixed closures, forced substitutes, and pre-rest-independent infeasibility first.
    preview_days = tuple(expand(validated))
    zero_closures, zero_sub_needs, independent_diags, forced_occupied = _pre_rest_independent_analysis(
        validated, preview_days, max_shifts
    )
    effective_occupied = frozenset(occupied) | forced_occupied
    base_input = build_month_input(validated, policy=policy, seed=seed, occupied=effective_occupied)

    if independent_diags:
        return NormalMonthResult(
            status="INFEASIBLE",
            stop_reason="NO_LEGAL_SUBSTITUTE",
            month_input=base_input,
            actual_assignments=(),
            virtual_assignments=(),
            role_closures=zero_closures,
            substitution_needs=zero_sub_needs,
            attempts=(),
            diagnostics=independent_diags,
            all_combinations_exhausted=True,
            remaining_budget_seconds=max(0.0, deadline - clock()),
        )

    total_combinations = _total_rest_combinations(base_input)
    attempts: list[PreRestAttempt] = []
    proved_infeasible_sigs: set[tuple[tuple[UUID, tuple[date, ...]], ...]] = set()
    last_input = base_input
    last_closures: tuple[RoleClosureRecord, ...] = zero_closures
    last_sub_needs: tuple[SubstitutionNeed, ...] = zero_sub_needs
    last_diags: tuple[InfeasibilityDiagnostic, ...] = ()
    timed_out = False
    any_attempt_timed_out = False

    combo_iter = _iter_rest_combinations(
        base_input,
        seed=seed,
        max_attempts=max_attempts,
        total_combinations=total_combinations,
        candidate_rest_combinations=candidate_rest_combinations,
    )

    if joint:
        total_combinations = 1
        combo_iter = iter([(seed, base_input, {}, True)])

    for attempt_idx, (attempt_seed, attempt_input, combo, is_final_known) in enumerate(combo_iter):
        now = clock()
        remaining = deadline - now
        if remaining <= 0:
            timed_out = True
            break
        if on_attempt is not None:
            on_attempt(attempt_idx + 1)

        last_input = attempt_input
        rest_vars = {} if joint else None
        built = build_normal_month(attempt_input, rest_vars=rest_vars)
        last_closures = built.role_closures
        last_sub_needs = built.substitution_needs

        model_error = built.model.validate()
        if model_error:
            elapsed = max(0.0, clock() - now)
            diag = InfeasibilityDiagnostic(code="MODEL_INVALID", rule_id="CPF-REQ-029", message=model_error)
            attempts.append(
                PreRestAttempt(
                    attempt_index=attempt_idx,
                    seed=attempt_seed,
                    rest_dates_by_staff=combo,
                    status="MODEL_INVALID",
                    elapsed_seconds=elapsed,
                    diagnostics=(diag,),
                )
            )
            return NormalMonthResult(
                status="MODEL_INVALID",
                stop_reason="MODEL_INVALID",
                month_input=attempt_input,
                actual_assignments=(),
                virtual_assignments=(),
                role_closures=built.role_closures,
                substitution_needs=built.substitution_needs,
                attempts=tuple(attempts),
                diagnostics=(diag,),
                all_combinations_exhausted=False,
                remaining_budget_seconds=max(0.0, deadline - clock()),
            )

        solver = cp_model.CpSolver()
        solver.parameters.num_search_workers = 1
        attempt_limit = remaining if (total_combinations == 1 or is_final_known) else min(per_attempt_seconds, remaining)
        if joint:
            attempt_limit = deadline - clock()
            if attempt_limit <= 0:
                timed_out = True
                break
        solver.parameters.max_time_in_seconds = max(0.001, attempt_limit)
        status = solver.solve(built.model)
        elapsed = max(0.0, clock() - now)

        if status in (cp_model.OPTIMAL, cp_model.FEASIBLE):
            actual = tuple(
                sorted(
                    (row for row, var in built.actual_variables.items() if solver.value(var)),
                    key=lambda r: (r.date, str(r.shift_id), str(r.role_id), str(r.staff_id)),
                )
            )
            virtual = tuple(
                sorted(
                    (row for row, var in built.virtual_variables.items() if solver.value(var)),
                    key=lambda r: (r.date, str(r.shift_id), str(r.role_id), str(r.staff_id)),
                )
            )
            if joint:
                attempt_input = selected_input(attempt_input, rest_vars, solver)
                combo = {sid: plan.rest_dates for sid, plan in attempt_input.rest_plans.items()}
                built = build_normal_month(attempt_input)
            v_errors = tuple(
                violations(
                    attempt_input.config,
                    attempt_input.in_month_days,
                    combo,
                    actual,
                    virtual_assignments=virtual,
                    max_shifts=max_shifts,
                )
            )
            if v_errors:
                raise RuntimeError(f"Independent validation failed for solved normal schedule: {v_errors}")

            attempts.append(
                PreRestAttempt(
                    attempt_index=attempt_idx,
                    seed=attempt_seed,
                    rest_dates_by_staff=combo,
                    status="FEASIBLE",
                    elapsed_seconds=elapsed,
                )
            )
            return NormalMonthResult(
                status="FEASIBLE",
                stop_reason="FEASIBLE_FOUND",
                month_input=attempt_input,
                actual_assignments=actual,
                virtual_assignments=virtual,
                role_closures=built.role_closures,
                substitution_needs=built.substitution_needs,
                attempts=tuple(attempts),
                diagnostics=(),
                all_combinations_exhausted=False,
                remaining_budget_seconds=max(0.0, deadline - clock()),
                validation_errors=(),
            )

        if status == cp_model.INFEASIBLE:
            proved_infeasible_sigs.add(_rest_signature(combo))
            attempt_diags = (
                built.diagnostics
                or _analyze_attempt_supply_demand(attempt_input, combo, built.role_closures, max_shifts, joint=joint)
                or (
                    InfeasibilityDiagnostic(
                        code="HARD_CONSTRAINTS_INFEASIBLE",
                        rule_id="CPF-REQ-004",
                        message="所有預排休組合均無法滿足硬條件" if joint else "此組預排休方案無法滿足硬條件",
                    ),
                )
            )
            last_diags = attempt_diags
            attempts.append(
                PreRestAttempt(
                    attempt_index=attempt_idx,
                    seed=attempt_seed,
                    rest_dates_by_staff=combo,
                    status="INFEASIBLE",
                    elapsed_seconds=elapsed,
                    diagnostics=attempt_diags,
                )
            )
            continue

        # UNKNOWN / per-attempt timeout
        any_attempt_timed_out = True
        timeout_diag = InfeasibilityDiagnostic(
            code="ATTEMPT_TIMEOUT",
            rule_id="CPF-REQ-029",
            message="單次預排休方案於時限內未取得解",
        )
        last_diags = (timeout_diag,)
        attempts.append(
            PreRestAttempt(
                attempt_index=attempt_idx,
                seed=attempt_seed,
                rest_dates_by_staff=combo,
                status="TIMEOUT",
                elapsed_seconds=elapsed,
                diagnostics=(timeout_diag,),
            )
        )
        if deadline - clock() <= 0:
            timed_out = True
            break

    all_exhausted = len(proved_infeasible_sigs) == total_combinations
    if all_exhausted:
        final_status: LegalStatus = "INFEASIBLE"
        stop_reason = "ALL_COMBINATIONS_INFEASIBLE"
    elif timed_out or any_attempt_timed_out or (deadline - clock() <= 0):
        final_status = "NO_SOLUTION_FOUND"
        stop_reason = "TIME_LIMIT_REACHED"
    elif candidate_rest_combinations is not None and len(attempts) < max_attempts:
        final_status = "NO_SOLUTION_FOUND"
        stop_reason = "CANDIDATE_LIST_EXHAUSTED"
    else:
        final_status = "NO_SOLUTION_FOUND"
        stop_reason = "ATTEMPT_LIMIT_REACHED"

    return NormalMonthResult(
        status=final_status,
        stop_reason=stop_reason,
        month_input=last_input,
        actual_assignments=(),
        virtual_assignments=(),
        role_closures=last_closures,
        substitution_needs=last_sub_needs,
        attempts=tuple(attempts),
        diagnostics=last_diags,
        all_combinations_exhausted=all_exhausted,
        remaining_budget_seconds=max(0.0, deadline - clock()),
    )

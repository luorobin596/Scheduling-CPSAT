"""Freeze verified normal-month snapshots and apply dynamic two-tier backfill (CPF-REQ-024..026, API-REQ-010/011)."""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from fractions import Fraction
from hashlib import blake2b
from itertools import combinations
from time import monotonic
from typing import Any, Literal
from uuid import UUID

from .contracts import Configuration, IndependentSlot
from .domain import (
    Assignment,
    AssignmentSource,
    AssignmentStage,
    BackfillStep,
    BackfillTier,
    FinalSnapshot,
    Metrics,
    NormalSnapshot,
    PreRestDayStatus,
    PreRestTrace,
    RemainingShortfall,
    RoleClosureRecord,
    StageStaffSummary,
    SubstitutionNeed,
    TracedAssignment,
    WeeklyTargets,
)
from .normal import (
    InfeasibilityDiagnostic,
    PreRestAttempt,
)
from .rest import MonthInput
from .scoring import (
    compute_weekly_targets,
    extract_month_metrics,
    pattern_sets,
    score as independent_score,
)
from .validation import final_violations, violations


@dataclass(frozen=True)
class BackfillResult:
    month_input: MonthInput
    normal_snapshot: NormalSnapshot
    final_snapshot: FinalSnapshot
    validation_errors: tuple[str, ...]


@dataclass(frozen=True)
class MonthScheduleResult:
    status: str
    stop_reason: str
    proof_scope: str
    month_input: MonthInput
    normal_snapshot: NormalSnapshot | None
    final_snapshot: FinalSnapshot | None
    validation_errors: tuple[str, ...]
    layers: tuple[Any, ...]
    diagnostics: tuple[InfeasibilityDiagnostic, ...]
    pre_rest_attempts: tuple[PreRestAttempt, ...]
    remaining_budget_seconds: float


def _sort_key(row: Assignment) -> tuple[date, str, str, str]:
    return (row.date, str(row.shift_id), str(row.role_id), str(row.staff_id))


def _shifts_overlap(shifts: Mapping[UUID, Any], a: UUID, b: UUID) -> bool:
    sa, sb = shifts[a], shifts[b]
    return sa.start_time < sb.end_time and sb.start_time < sa.end_time


def _tie_break_digest(seed: int, staff_id: UUID, day_date: date, cand: Sequence[Assignment]) -> bytes:
    payload = "|".join(
        [
            str(seed),
            day_date.isoformat(),
            str(staff_id),
            ",".join(f"{a.shift_id}:{a.role_id}" for a in cand),
        ]
    ).encode("utf-8")
    return blake2b(payload, digest_size=16).digest()


def _closed_cells_for_day(day, rests_today: frozenset[UUID]) -> set[tuple[UUID, UUID]]:
    closed: set[tuple[UUID, UUID]] = set()
    for f in day.fixed:
        staff_avail = day.available.get(f.staff_id, frozenset()) - day.off.get(f.staff_id, frozenset())
        if not (f.shift_id in staff_avail and f.staff_id not in rests_today) and not f.allow_substitution:
            closed.add((f.shift_id, f.role_id))
    return closed


def _derive_role_closures(month_input: MonthInput) -> tuple[RoleClosureRecord, ...]:
    rests_map = {sid: frozenset(plan.rest_dates) for sid, plan in month_input.rest_plans.items()}
    records: list[RoleClosureRecord] = []
    for day in month_input.in_month_days:
        if not day.counts_for_month_metrics:
            continue
        rests_today = frozenset(sid for sid, rdates in rests_map.items() if day.date in rdates)
        for f in day.fixed:
            staff_avail = day.available.get(f.staff_id, frozenset()) - day.off.get(f.staff_id, frozenset())
            if not (f.shift_id in staff_avail and f.staff_id not in rests_today) and not f.allow_substitution:
                records.append(
                    RoleClosureRecord(
                        date=day.date,
                        shift_id=f.shift_id,
                        role_id=f.role_id,
                        original_staff_id=f.staff_id,
                    )
                )
    records.sort(key=lambda r: (r.date, str(r.shift_id), str(r.role_id), str(r.original_staff_id)))
    return tuple(records)


def _trace_normal_assignments(
    month_input: MonthInput,
    normal_actual: Sequence[Assignment],
) -> tuple[TracedAssignment, ...]:
    """Label each normal assignment by source precedence: FIXED > PERSONAL_REQUIRED > SUBSTITUTE > NORMAL_SYSTEM."""
    rests_map = {sid: frozenset(plan.rest_dates) for sid, plan in month_input.rest_plans.items()}
    days_by_date = {d.date: d for d in month_input.in_month_days}
    sorted_rows = sorted(normal_actual, key=_sort_key)

    # Track remaining needed substitute slots per (date, shift_id, role_id).
    sub_needed: Counter[tuple[date, UUID, UUID]] = Counter()
    immovable_fixed: set[tuple[UUID, date, UUID, UUID]] = set()
    for d in month_input.in_month_days:
        if not d.counts_for_month_metrics:
            continue
        rests_today = frozenset(sid for sid, rdates in rests_map.items() if d.date in rdates)
        closed = _closed_cells_for_day(d, rests_today)
        for f in d.fixed:
            if (f.shift_id, f.role_id) in closed:
                continue
            avail = d.available.get(f.staff_id, frozenset()) - d.off.get(f.staff_id, frozenset())
            if f.shift_id in avail and f.staff_id not in rests_today:
                immovable_fixed.add((f.staff_id, d.date, f.shift_id, f.role_id))
            elif f.allow_substitution:
                sub_needed[d.date, f.shift_id, f.role_id] += 1

    traced: list[TracedAssignment] = []
    for row in sorted_rows:
        day = days_by_date[row.date]
        source: AssignmentSource
        if (row.staff_id, row.date, row.shift_id, row.role_id) in immovable_fixed:
            source = "FIXED"
        elif row.shift_id in day.required.get(row.staff_id, frozenset()):
            source = "PERSONAL_REQUIRED"
        elif sub_needed[row.date, row.shift_id, row.role_id] > 0:
            sub_needed[row.date, row.shift_id, row.role_id] -= 1
            source = "SUBSTITUTE"
        else:
            source = "NORMAL_SYSTEM"
        traced.append(
            TracedAssignment(
                staff_id=row.staff_id,
                date=row.date,
                shift_id=row.shift_id,
                role_id=row.role_id,
                stage="NORMAL",
                source=source,
            )
        )
    return tuple(traced)


def _max_non_overlapping_count(
    shift_ids: Iterable[UUID],
    shifts: Mapping[UUID, Any],
    max_shifts: int,
) -> int:
    pool = sorted(set(shift_ids), key=str)
    for size in range(min(max_shifts, len(pool)), 0, -1):
        for combo in combinations(pool, size):
            if not any(_shifts_overlap(shifts, a, b) for a, b in combinations(combo, 2)):
                return size
    return 0


def _compute_remaining_shortfalls(
    month_input: MonthInput,
    final_assignments: Sequence[Assignment],
) -> tuple[RemainingShortfall, ...]:
    config = month_input.config
    rests_map = {sid: frozenset(plan.rest_dates) for sid, plan in month_input.rest_plans.items()}
    role_counts: Counter[tuple[date, UUID, UUID]] = Counter(
        (r.date, r.shift_id, r.role_id) for r in final_assignments
    )
    shift_counts: Counter[tuple[date, UUID]] = Counter((r.date, r.shift_id) for r in final_assignments)

    shortfalls: list[RemainingShortfall] = []
    for day in month_input.in_month_days:
        if not day.counts_for_month_metrics:
            continue
        rests_today = frozenset(sid for sid, rdates in rests_map.items() if day.date in rdates)
        closed = _closed_cells_for_day(day, rests_today)
        for slot in config.coverage.slots:
            if slot.weekday != day.weekday or slot.shift_id not in day.open_shifts:
                continue
            if isinstance(slot, IndependentSlot):
                if (slot.shift_id, slot.role_id) in closed:
                    continue
                assigned = role_counts[day.date, slot.shift_id, slot.role_id]
                gap = max(0, slot.target_count - assigned)
                if gap > 0:
                    shortfalls.append(
                        RemainingShortfall(
                            date=day.date,
                            weekday=day.weekday,
                            shift_id=slot.shift_id,
                            role_id=slot.role_id,
                            counting_mode="INDEPENDENT",
                            target_count=slot.target_count,
                            assigned_count=assigned,
                            shortfall=gap,
                        )
                    )
            else:
                assigned = shift_counts[day.date, slot.shift_id]
                gap = max(0, slot.target_count - assigned)
                if gap > 0:
                    closed_here = tuple(
                        sorted(
                            (r.role_id for r in slot.role_requirements if (slot.shift_id, r.role_id) in closed),
                            key=str,
                        )
                    )
                    shortfalls.append(
                        RemainingShortfall(
                            date=day.date,
                            weekday=day.weekday,
                            shift_id=slot.shift_id,
                            role_id=None,
                            counting_mode="SHARED",
                            target_count=slot.target_count,
                            assigned_count=assigned,
                            shortfall=gap,
                            closed_roles=closed_here,
                        )
                    )
    shortfalls.sort(key=lambda s: (s.date, str(s.shift_id), "" if s.role_id is None else str(s.role_id)))
    return tuple(shortfalls)


def freeze_normal_snapshot(
    month_input: MonthInput,
    actual_assignments: Sequence[Assignment],
    virtual_assignments: Sequence[Assignment] = (),
    *,
    weekly_targets: WeeklyTargets | None = None,
    role_closures: Sequence[RoleClosureRecord] | None = None,
    substitution_needs: Sequence[SubstitutionNeed] = (),
    proven_prefix: int = 0,
    saturday_pair_proven: bool = False,
    ac_priority: bool = False,
) -> NormalSnapshot:
    """Validate and freeze an immutable Round-1 NormalSnapshot before any backfill mutates working counters."""
    config = month_input.config
    max_shifts = month_input.policy["dailyRules"]["maxShifts"]
    rests_map = {sid: plan.rest_dates for sid, plan in month_input.rest_plans.items()}

    normal_actual = tuple(sorted(actual_assignments, key=_sort_key))
    normal_virtual = tuple(sorted(virtual_assignments, key=_sort_key))
    normal_errors = violations(
        config,
        month_input.in_month_days,
        rests_map,
        normal_actual,
        virtual_assignments=normal_virtual,
        max_shifts=max_shifts,
    )
    if normal_errors:
        raise ValueError(f"Cannot freeze invalid normal snapshot: {normal_errors}")

    wt = weekly_targets if weekly_targets is not None else compute_weekly_targets(month_input)
    normal_metrics, normal_sat_pairs = extract_month_metrics(
        month_input, normal_actual, normal_virtual, weekly_targets=wt
    )
    normal_score = independent_score(normal_metrics, ac_priority=ac_priority)
    normal_traced = _trace_normal_assignments(month_input, normal_actual)
    resolved_closures = _derive_role_closures(month_input) if role_closures is None else tuple(role_closures)
    return NormalSnapshot(
        actual_assignments=normal_actual,
        virtual_assignments=normal_virtual,
        traced_assignments=normal_traced,
        weekly_targets=wt,
        metrics=normal_metrics,
        score=normal_score,
        proven_prefix=proven_prefix,
        saturday_pair_count=normal_sat_pairs,
        saturday_pair_proven=saturday_pair_proven,
        ac_priority=ac_priority,
        role_closures=resolved_closures,
        substitution_needs=tuple(substitution_needs),
    )


def backfill_normal_snapshot(
    month_input: MonthInput,
    actual_assignments: Sequence[Assignment],
    virtual_assignments: Sequence[Assignment] = (),
    *,
    weekly_targets: WeeklyTargets | None = None,
    role_closures: Sequence[RoleClosureRecord] | None = None,
    substitution_needs: Sequence[SubstitutionNeed] = (),
    proven_prefix: int = 0,
    saturday_pair_proven: bool = False,
    ac_priority: bool = False,
    seed: int | None = None,
    selected_extra: tuple[Assignment, ...] | None = None,
    fair: bool = False,
) -> BackfillResult:
    """Freeze a verified normal snapshot and run dynamic two-tier backfill on SYSTEM_PRE_REST days."""
    config = month_input.config
    max_shifts = month_input.policy["dailyRules"]["maxShifts"]
    rests_map = {sid: plan.rest_dates for sid, plan in month_input.rest_plans.items()}

    # Freeze normal snapshot before any backfill mutates working counters (CPF-REQ-024).
    normal_snapshot = freeze_normal_snapshot(
        month_input,
        actual_assignments,
        virtual_assignments,
        weekly_targets=weekly_targets,
        role_closures=role_closures,
        substitution_needs=substitution_needs,
        proven_prefix=proven_prefix,
        saturday_pair_proven=saturday_pair_proven,
        ac_priority=ac_priority,
    )
    normal_actual = normal_snapshot.actual_assignments
    normal_virtual = normal_snapshot.virtual_assignments
    normal_traced = normal_snapshot.traced_assignments
    wt = normal_snapshot.weekly_targets
    normal_metrics = normal_snapshot.metrics

    effective_seed = month_input.seed if seed is None else seed
    shifts = {s.shift_id: s for s in config.shifts}
    shift_minutes = {s.shift_id: s.paid_minutes for s in config.shifts}
    ft_staff = {s.staff_id: s for s in config.staff if s.employment_type == "FT"}
    ft_ids = wt.staff_ids
    extra_role_ids = frozenset(UUID(str(r)) for r in month_input.policy["extraPolicy"]["roleIds"])

    days_by_date = {d.date: d for d in month_input.in_month_days if d.counts_for_month_metrics}
    closed_by_date: dict[date, set[tuple[UUID, UUID]]] = {}
    slots_by_date: dict[date, list] = {}
    for day_date, day in days_by_date.items():
        rests_today = frozenset(sid for sid, rdates in rests_map.items() if day_date in rdates)
        closed_by_date[day_date] = _closed_cells_for_day(day, rests_today)
        slots_by_date[day_date] = [
            slot for slot in config.coverage.slots if slot.weekday == day.weekday and slot.shift_id in day.open_shifts
        ]

    # Dynamic state updated immediately after every backfill step (CPF-REQ-025).
    current_minutes: dict[UUID, int] = {
        sid: normal_metrics.hours[i] for i, sid in enumerate(ft_ids)
    }
    role_counts: Counter[tuple[date, UUID, UUID]] = Counter(
        (r.date, r.shift_id, r.role_id) for r in normal_actual
    )
    shift_counts: Counter[tuple[date, UUID]] = Counter((r.date, r.shift_id) for r in normal_actual)
    filled_on_rest: dict[tuple[UUID, date], list[Assignment]] = defaultdict(list)

    # Weekly-target upper-bound guardrail (CPF-REQ-024/025/026):
    # Backfill on applicable weekdays may not push any staff's weekly late/AC/early counts
    # above configured mode targets (or above an already-exceeded normal count).
    cp = config.comfort_policy
    applicable_weekdays = frozenset(cp.applicable_weekdays)
    late_sets, early_sets, comb_set, _ = pattern_sets(config)
    cap_late = cp.ac_target + cp.other_late_target
    cap_ac = cp.ac_target
    cap_early = cp.early_target
    week_idx_by_week = {w: i for i, w in enumerate(wt.weeks)}
    staff_idx_by_id = {sid: i for i, sid in enumerate(ft_ids)}
    cur_late = [list(row) for row in normal_metrics.late]
    cur_ac = [list(row) for row in normal_metrics.ac]
    cur_early = [list(row) for row in normal_metrics.early]
    limit_late = [[max(cap_late, v) for v in row] for row in normal_metrics.late]
    limit_ac = [[max(cap_ac, v) for v in row] for row in normal_metrics.ac]
    limit_early = [[max(cap_early, v) for v in row] for row in normal_metrics.early]

    def _weekly_pattern_deltas(
        sid: UUID, day_date: date, cand_rows: Sequence[Assignment]
    ) -> tuple[int, int, int, int, int] | None:
        day = days_by_date[day_date]
        if day.weekday not in applicable_weekdays:
            return None
        wi = week_idx_by_week[day.week_index]
        pi = staff_idx_by_id[sid]
        prev_shifts = frozenset(a.shift_id for a in filled_on_rest[sid, day_date])
        new_shifts = prev_shifts | frozenset(a.shift_id for a in cand_rows)
        d_late = int(new_shifts in late_sets) - int(prev_shifts in late_sets)
        d_ac = int(comb_set is not None and new_shifts == comb_set) - int(
            comb_set is not None and prev_shifts == comb_set
        )
        d_early = int(new_shifts in early_sets) - int(prev_shifts in early_sets)
        return wi, pi, d_late, d_ac, d_early

    def _weekly_candidate_check(
        sid: UUID, day_date: date, cand_rows: Sequence[Assignment]
    ) -> tuple[bool, int]:
        deltas = _weekly_pattern_deltas(sid, day_date, cand_rows)
        if deltas is None:
            return True, 0
        wi, pi, d_late, d_ac, d_early = deltas
        next_late = cur_late[wi][pi] + d_late
        next_ac = cur_ac[wi][pi] + d_ac
        next_early = cur_early[wi][pi] + d_early
        if (
            next_late > limit_late[wi][pi]
            or next_ac > limit_ac[wi][pi]
            or next_early > limit_early[wi][pi]
        ):
            return False, 0
        def_before = (
            max(0, cap_late - cur_late[wi][pi])
            + max(0, cap_ac - cur_ac[wi][pi])
            + max(0, cap_early - cur_early[wi][pi])
        )
        def_after = (
            max(0, cap_late - next_late)
            + max(0, cap_ac - next_ac)
            + max(0, cap_early - next_early)
        )
        return True, def_before - def_after

    pre_rest_pairs: list[tuple[UUID, date]] = [
        (sid, rest_day)
        for sid in ft_ids
        for rest_day in month_input.rest_plans[sid].rest_dates
        if rest_day in days_by_date
    ]

    def _eligible_single_options(sid: UUID, day_date: date) -> list[Assignment]:
        day = days_by_date[day_date]
        person = ft_staff[sid]
        already = filled_on_rest[sid, day_date]
        if len(already) >= max_shifts:
            return []
        already_shifts = {a.shift_id for a in already}
        avail = day.available.get(sid, frozenset()) - day.off.get(sid, frozenset())
        closed = closed_by_date[day_date]

        options: list[Assignment] = []
        for slot in slots_by_date[day_date]:
            sh = slot.shift_id
            if sh not in avail or sh in already_shifts:
                continue
            if any(_shifts_overlap(shifts, sh, prev) for prev in already_shifts):
                continue
            if isinstance(slot, IndependentSlot):
                role = slot.role_id
                if role not in extra_role_ids or role not in person.role_ids or (sh, role) in closed:
                    continue
                cur = role_counts[day_date, sh, role]
                if cur < slot.target_count and cur < slot.maximum_count:
                    options.append(Assignment(sid, day_date, sh, role))
            else:
                cur_total = shift_counts[day_date, sh]
                if cur_total >= slot.target_count or cur_total >= slot.maximum_count:
                    continue
                for req in slot.role_requirements:
                    role = req.role_id
                    if role not in extra_role_ids or role not in person.role_ids or (sh, role) in closed:
                        continue
                    if role_counts[day_date, sh, role] < req.maximum_count:
                        options.append(Assignment(sid, day_date, sh, role))
        options.sort(key=_sort_key)
        return options

    backfill_steps: list[BackfillStep] = []
    backfill_assignments: list[Assignment] = []
    backfill_traced: list[TracedAssignment] = []

    permitted = None if selected_extra is None else set(selected_extra)
    initial_minutes = current_minutes.copy()
    fairness_first = fair and ac_priority
    round_idx = 0
    while True:
        double_candidates: list[tuple[int, int, bytes, UUID, date, tuple[Assignment, ...]]] = []
        single_candidates: list[tuple[int, int, bytes, UUID, date, tuple[Assignment, ...]]] = []

        for sid, day_date in pre_rest_pairs:
            opts = _eligible_single_options(sid, day_date)
            if permitted is not None:
                opts = [a for a in opts if a in permitted]
            if not opts:
                continue
            cur_mins = current_minutes[sid] - (initial_minutes[sid] if fair else 0)
            already_len = len(filled_on_rest[sid, day_date])
            if already_len == 0 and max_shifts >= 2:
                for a1, a2 in combinations(opts, 2):
                    if a1.shift_id == a2.shift_id:
                        continue
                    if _shifts_overlap(shifts, a1.shift_id, a2.shift_id):
                        continue
                    pair = (a1, a2)
                    ok, deficit_gain = _weekly_candidate_check(sid, day_date, pair)
                    if not ok:
                        continue
                    double_candidates.append(
                        (
                            cur_mins,
                            -deficit_gain,
                            _tie_break_digest(effective_seed, sid, day_date, pair),
                            sid,
                            day_date,
                            pair,
                        )
                    )
            if fairness_first or not double_candidates:
                for opt in opts:
                    single = (opt,)
                    ok, deficit_gain = _weekly_candidate_check(sid, day_date, single)
                    if not ok:
                        continue
                    single_candidates.append(
                        (
                            cur_mins,
                            -deficit_gain,
                            _tie_break_digest(effective_seed, sid, day_date, single),
                            sid,
                            day_date,
                            single,
                        )
                    )

        # v3 prefers a double among staff tied for least backfill.
        if double_candidates and (
            not fairness_first or not single_candidates
            or min(c[0] for c in double_candidates) <= min(c[0] for c in single_candidates)
        ):
            double_candidates.sort(key=lambda item: (item[0], item[1], item[2]))
            _, _, _, chosen_sid, chosen_date, chosen_rows = double_candidates[0]
            tier: BackfillTier = "DOUBLE"
        elif single_candidates:
            single_candidates.sort(key=lambda item: (item[0], item[1], item[2]))
            _, _, _, chosen_sid, chosen_date, chosen_rows = single_candidates[0]
            tier = "SINGLE"
        else:
            break

        round_idx += 1
        deltas = _weekly_pattern_deltas(chosen_sid, chosen_date, chosen_rows)
        if deltas is not None:
            wi, pi, d_late, d_ac, d_early = deltas
            cur_late[wi][pi] += d_late
            cur_ac[wi][pi] += d_ac
            cur_early[wi][pi] += d_early
        before = current_minutes[chosen_sid]
        added = sum(shift_minutes[a.shift_id] for a in chosen_rows)
        after = before + added
        current_minutes[chosen_sid] = after
        for row in chosen_rows:
            role_counts[row.date, row.shift_id, row.role_id] += 1
            shift_counts[row.date, row.shift_id] += 1
            filled_on_rest[chosen_sid, chosen_date].append(row)
            backfill_assignments.append(row)
            backfill_traced.append(
                TracedAssignment(
                    staff_id=row.staff_id,
                    date=row.date,
                    shift_id=row.shift_id,
                    role_id=row.role_id,
                    stage="FINAL_EXTRA",
                    source="EXTRA_BACKFILL",
                    pre_rest_date=chosen_date,
                    backfill_round=round_idx,
                )
            )
        backfill_steps.append(
            BackfillStep(
                round_index=round_idx,
                staff_id=chosen_sid,
                date=chosen_date,
                assignments=chosen_rows,
                current_minutes_before=before,
                added_minutes=added,
                current_minutes_after=after,
                tier=tier,
            )
        )

    if permitted is not None and set(backfill_assignments) != permitted:
        raise ValueError("Joint backfill failed replay")
    final_assignments = tuple(sorted((*normal_actual, *backfill_assignments), key=_sort_key))
    sorted_backfill = tuple(sorted(backfill_assignments, key=_sort_key))
    all_traced = tuple(
        sorted(
            (*normal_traced, *backfill_traced),
            key=lambda t: (t.date, str(t.shift_id), str(t.role_id), str(t.staff_id)),
        )
    )

    # Pre-rest traceability (UNFILLED / PARTIALLY_FILLED / FULLY_FILLED relative to qualified-open available shifts).
    pre_rest_traces: list[PreRestTrace] = []
    for sid, day_date in pre_rest_pairs:
        filled = tuple(sorted(filled_on_rest[sid, day_date], key=_sort_key))
        day = days_by_date[day_date]
        person = ft_staff[sid]
        avail = day.available.get(sid, frozenset()) - day.off.get(sid, frozenset())
        closed = closed_by_date[day_date]
        qualified_open_shifts: set[UUID] = set()
        for slot in slots_by_date[day_date]:
            if slot.shift_id not in avail or not slot.maximum_count:
                continue
            if isinstance(slot, IndependentSlot):
                if slot.role_id in person.role_ids and (slot.shift_id, slot.role_id) not in closed:
                    qualified_open_shifts.add(slot.shift_id)
            else:
                if any(
                    req.maximum_count and req.role_id in person.role_ids and (slot.shift_id, req.role_id) not in closed
                    for req in slot.role_requirements
                ):
                    qualified_open_shifts.add(slot.shift_id)
        max_possible = _max_non_overlapping_count(qualified_open_shifts, shifts, max_shifts)
        status: PreRestDayStatus
        if not filled:
            status = "UNFILLED"
        elif max_possible > 0 and len(filled) >= max_possible:
            status = "FULLY_FILLED"
        else:
            status = "PARTIALLY_FILLED"
        pre_rest_traces.append(PreRestTrace(staff_id=sid, date=day_date, status=status, filled_shifts=filled))

    # Final stage metrics (separate from frozen normal snapshot: final singles, final Saturday shifts/pairs).
    final_metrics, final_sat_pairs = extract_month_metrics(
        month_input, final_assignments, normal_virtual, weekly_targets=wt
    )
    special_policy = month_input.policy.get("specialDayPolicy", {})
    special_weekday = special_policy.get("weekday", 6)
    special_role_raw = special_policy.get("roleId")
    special_role_id = UUID(str(special_role_raw)) if special_role_raw is not None else None

    def _sat_stats(rows: Sequence[Assignment]) -> tuple[dict[UUID, int], dict[UUID, int]]:
        sat_shifts: Counter[UUID] = Counter()
        sat_role_per_day: Counter[tuple[UUID, date]] = Counter()
        for r in rows:
            day = days_by_date.get(r.date)
            if day is None or day.weekday != special_weekday:
                continue
            sat_shifts[r.staff_id] += 1
            if special_role_id is not None and r.role_id == special_role_id:
                sat_role_per_day[r.staff_id, r.date] += 1
        sat_pairs: Counter[UUID] = Counter()
        for (sid, _d), cnt in sat_role_per_day.items():
            if cnt >= 2:
                sat_pairs[sid] += 1
        return sat_shifts, sat_pairs

    norm_sat_shifts, norm_sat_pairs_by_staff = _sat_stats(normal_actual)
    fin_sat_shifts, fin_sat_pairs_by_staff = _sat_stats(final_assignments)

    staff_summaries: list[StageStaffSummary] = []
    for i, sid in enumerate(ft_ids):
        cap = month_input.rest_plans[sid].capacity_minutes
        n_min = normal_metrics.hours[i]
        bf_min = sum(shift_minutes[a.shift_id] for a in sorted_backfill if a.staff_id == sid)
        f_min = n_min + bf_min
        staff_summaries.append(
            StageStaffSummary(
                staff_id=sid,
                capacity_minutes=cap,
                normal_minutes=n_min,
                backfill_minutes=bf_min,
                final_minutes=f_min,
                normal_ratio=Fraction(n_min, cap) if cap else None,
                normal_singles=normal_metrics.singles[i],
                final_singles=final_metrics.singles[i],
                normal_saturday_shifts=norm_sat_shifts[sid],
                final_saturday_shifts=fin_sat_shifts[sid],
                normal_saturday_pairs=norm_sat_pairs_by_staff[sid],
                final_saturday_pairs=fin_sat_pairs_by_staff[sid],
            )
        )

    final_snapshot = FinalSnapshot(
        assignments=final_assignments,
        backfill_assignments=sorted_backfill,
        traced_assignments=all_traced,
        backfill_steps=tuple(backfill_steps),
        pre_rest_traces=tuple(pre_rest_traces),
        remaining_shortfalls=_compute_remaining_shortfalls(month_input, final_assignments),
        staff_summaries=tuple(staff_summaries),
        final_saturday_pair_count=final_sat_pairs,
    )

    v_errors = tuple(final_violations(month_input, normal_snapshot, final_snapshot))
    return BackfillResult(
        month_input=month_input,
        normal_snapshot=normal_snapshot,
        final_snapshot=final_snapshot,
        validation_errors=v_errors,
    )


def apply_month_backfill(
    normal_result,
    *,
    seed: int | None = None,
) -> MonthScheduleResult:
    """Consume an optimize_normal_month result, freeze its normal snapshot, and apply dynamic backfill."""
    if normal_result.status not in ("OPTIMAL", "FEASIBLE"):
        return MonthScheduleResult(
            status=normal_result.status,
            stop_reason=normal_result.stop_reason,
            proof_scope=normal_result.proof_scope,
            month_input=normal_result.month_input,
            normal_snapshot=None,
            final_snapshot=None,
            validation_errors=(),
            layers=normal_result.layers,
            diagnostics=normal_result.diagnostics,
            pre_rest_attempts=normal_result.pre_rest_attempts,
            remaining_budget_seconds=normal_result.remaining_budget_seconds,
        )

    bf = backfill_normal_snapshot(
        normal_result.month_input,
        normal_result.actual_assignments,
        normal_result.virtual_assignments,
        weekly_targets=None,
        role_closures=normal_result.role_closures,
        substitution_needs=normal_result.substitution_needs,
        proven_prefix=normal_result.proven_prefix,
        saturday_pair_proven=normal_result.saturday_pair_proven,
        ac_priority=normal_result.ac_priority,
        seed=seed,
        selected_extra=normal_result.extra_plan,
        fair=normal_result.extra_info is not None,
    )
    # CPF-REQ-029: Reject inconsistent normal_result metrics/score/targets rather than silently overwriting.
    if normal_result.weekly_targets is not None and normal_result.weekly_targets != bf.normal_snapshot.weekly_targets:
        raise ValueError("Inconsistent normal_result.weekly_targets compared to independent recomputation")
    if normal_result.metrics is not None and normal_result.metrics != bf.normal_snapshot.metrics:
        raise ValueError("Inconsistent normal_result.metrics compared to independent recomputation")
    if normal_result.score is not None and normal_result.score != bf.normal_snapshot.score:
        raise ValueError("Inconsistent normal_result.score compared to independent recomputation")
    if (
        normal_result.saturday_pair_count is not None
        and normal_result.saturday_pair_count != bf.normal_snapshot.saturday_pair_count
    ):
        raise ValueError("Inconsistent normal_result.saturday_pair_count compared to independent recomputation")

    if bf.validation_errors:
        raise RuntimeError(f"Independent final verification failed: {bf.validation_errors}")
    return MonthScheduleResult(
        status=normal_result.status,
        stop_reason=normal_result.stop_reason,
        proof_scope=normal_result.proof_scope,
        month_input=normal_result.month_input,
        normal_snapshot=bf.normal_snapshot,
        final_snapshot=bf.final_snapshot,
        validation_errors=bf.validation_errors,
        layers=normal_result.layers,
        diagnostics=normal_result.diagnostics,
        pre_rest_attempts=normal_result.pre_rest_attempts,
        remaining_budget_seconds=normal_result.remaining_budget_seconds,
    )


def solve_full_month(
    config: Configuration | Mapping[str, Any],
    *,
    policy: Mapping[str, Any] | None = None,
    seed: int = 0,
    occupied: Iterable[tuple[UUID, date]] = (),
    max_attempts: int = 32,
    total_budget_seconds: float = 120.0,
    per_attempt_seconds: float = 5.0,
    candidate_rest_combinations: Sequence[Mapping[UUID, Sequence[date]]] | None = None,
    stop_after_layer: int | None = None,
    ac_priority: bool = False,
    clock: Callable[[], float] = monotonic,
) -> MonthScheduleResult:
    """End-to-end Phase 1 entry point: normal-month fairness optimization followed by verified dynamic backfill."""
    from .solver import optimize_normal_month

    normal_res = optimize_normal_month(
        config,
        # The public Phase 1 default is the certified fixed-rest 19-layer
        # model. Opt into v3 (joint dates + AC priority) as a unit.
        joint=ac_priority and candidate_rest_combinations is None,
        ac_priority=ac_priority,
        policy=policy,
        seed=seed,
        occupied=occupied,
        max_attempts=max_attempts,
        total_budget_seconds=total_budget_seconds,
        per_attempt_seconds=per_attempt_seconds,
        candidate_rest_combinations=candidate_rest_combinations,
        stop_after_layer=stop_after_layer,
        clock=clock,
    )
    return apply_month_backfill(normal_res, seed=seed)

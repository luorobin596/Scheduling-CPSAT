from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from fractions import Fraction
from itertools import combinations
from math import gcd, isfinite
from time import monotonic
from typing import Any, Literal
from uuid import UUID

from ortools.sat.python import cp_model

from .bounds import normal_lower_bound
from .contracts import Configuration
from .domain import Assignment, Metrics
from .exact_ratio import BASE, RatioDispersionHandle, ratio_objectives
from .normal import (
    BuiltNormalMonth,
    InfeasibilityDiagnostic,
    PreRestAttempt,
    RoleClosureRecord,
    SubstitutionNeed,
    build_normal_month,
    solve_legal_normal_month,
    selected_input,
)
from .rest import MonthInput
from .scoring import (
    objective_names,
    WeeklyTargets,
    compute_weekly_targets,
    extract_month_metrics,
    pattern_sets as _pattern_sets,
    score as independent_score,
)
from .validation import violations

OptimizationStatus = Literal[
    "OPTIMAL",
    "FEASIBLE",
    "INFEASIBLE",
    "NO_SOLUTION_FOUND",
    "MODEL_NUMERIC_LIMIT",
    "MODEL_INVALID",
]
LayerStatus = Literal["PROVEN_OPTIMAL", "FEASIBLE", "NOT_PROVEN", "SKIPPED"]


class NumericLimitError(ValueError):
    pass


@dataclass(frozen=True)
class LayerOutcome:
    layer: int
    name: str
    status: LayerStatus
    value: int | Fraction | None
    elapsed_seconds: float
    by_bound: bool = False


@dataclass(frozen=True)
class NormalMonthOptimizationResult:
    status: OptimizationStatus
    stop_reason: str
    month_input: MonthInput
    actual_assignments: tuple[Assignment, ...]
    virtual_assignments: tuple[Assignment, ...]
    role_closures: tuple[RoleClosureRecord, ...]
    substitution_needs: tuple[SubstitutionNeed, ...]
    pre_rest_attempts: tuple[PreRestAttempt, ...]
    weekly_targets: WeeklyTargets | None
    metrics: Metrics | None
    score: tuple[int | Fraction, ...] | None
    proven_prefix: int
    saturday_pair_count: int | None
    saturday_pair_proven: bool
    layers: tuple[LayerOutcome, ...]
    diagnostics: tuple[InfeasibilityDiagnostic, ...]
    proof_scope: str
    remaining_budget_seconds: float
    ac_priority: bool = False
    extra_plan: tuple[Assignment, ...] | None = None
    extra_info: dict | None = None


@dataclass
class _Incumbent:
    actual: tuple[Assignment, ...]
    virtual: tuple[Assignment, ...]
    metrics: Metrics
    score: tuple[int | Fraction, ...]
    sat_pairs: int
    selected: MonthInput | None = None


@dataclass(frozen=True)
class _EncodedMonthObjectives:
    built: BuiltNormalMonth
    groups: tuple[list[cp_model.IntVar], ...]
    ac_priority: bool
    denominator: int
    sat_pair_total: cp_model.IntVar | None
    builder: _ObjectiveBuilder | None = None
    dispersion_handle: RatioDispersionHandle | None = None
    rests: dict | None = None
    counts: tuple = ()


class _ObjectiveBuilder:
    """Shared exact-integer CP-SAT arithmetic and multi-component objective builder."""

    def __init__(self, model: cp_model.CpModel, *, safe_limit: int = (1 << 62) - 1) -> None:
        self.model = model
        self.safe_limit = safe_limit
        self.bounds: dict[int, tuple[int, int]] = {}
        self._counter = 0
        self.last_dispersion_handle: RatioDispersionHandle | None = None

    def checked(self, value: int) -> int:
        if value < 0 or value > self.safe_limit:
            raise NumericLimitError("MODEL_NUMERIC_LIMIT: exact integer bound exceeds safe range")
        return value

    def register_bool(self, var: cp_model.IntVar) -> cp_model.IntVar:
        self.bounds[var.index] = (0, 1)
        return var

    def make_bool_var(self, label: str) -> cp_model.IntVar:
        self._counter += 1
        return self.register_bool(self.model.new_bool_var(f"{label}_{self._counter}"))

    def variable(self, low: int, high: int, label: str) -> cp_model.IntVar:
        self.checked(abs(low))
        self.checked(abs(high))
        self._counter += 1
        var = self.model.new_int_var(low, high, f"{label}_{self._counter}")
        self.bounds[var.index] = (low, high)
        return var

    def add_sum(self, values: Iterable[cp_model.IntVar], label: str) -> cp_model.IntVar:
        vals = list(values)
        if not vals:
            return self.variable(0, 0, label)
        low = sum(self.bounds[v.index][0] for v in vals)
        high = self.checked(sum(self.bounds[v.index][1] for v in vals))
        total = self.variable(low, high, label)
        self.model.add(total == sum(vals))
        return total

    def maximum(self, values: Iterable[cp_model.IntVar], label: str) -> cp_model.IntVar:
        vals = list(values)
        if not vals:
            return self.variable(0, 0, label)
        result = self.variable(
            max(self.bounds[v.index][0] for v in vals),
            max(self.bounds[v.index][1] for v in vals),
            label,
        )
        self.model.add_max_equality(result, vals)
        return result

    def spread(self, values: Sequence[cp_model.IntVar]) -> cp_model.IntVar:
        if len(values) < 2:
            return self.variable(0, 0, "zero_spread")
        high = self.maximum(values, "maximum")
        low = self.variable(
            min(self.bounds[v.index][0] for v in values),
            min(self.bounds[v.index][1] for v in values),
            "minimum",
        )
        self.model.add_min_equality(low, values)
        result = self.variable(0, self.bounds[high.index][1] - self.bounds[low.index][0], "spread")
        self.model.add(result == high - low)
        return result

    def squared(self, value: cp_model.IntVar) -> cp_model.IntVar:
        low, high = self.bounds[value.index]
        result = self.variable(0, self.checked(max(abs(low), abs(high)) ** 2), "square")
        self.model.add_multiplication_equality(result, [value, value])
        return result

    def dispersion(self, values: Sequence[cp_model.IntVar]) -> cp_model.IntVar:
        # Q = sum over unordered pairs (x_i - x_j)^2, exactly equivalent to N*sum(x_i^2) - (sum x_i)^2.
        squares = []
        for first, second in combinations(values, 2):
            low = self.bounds[first.index][0] - self.bounds[second.index][1]
            high = self.bounds[first.index][1] - self.bounds[second.index][0]
            diff = self.variable(low, high, "difference")
            self.model.add(diff == first - second)
            squares.append(self.squared(diff))
        return self.add_sum(squares, "dispersion")

    def deficits(
        self,
        rows: Sequence[Sequence[cp_model.IntVar]],
        targets: Sequence[Sequence[int]],
    ) -> list[cp_model.IntVar]:
        gaps = []
        for row, goals in zip(rows, targets, strict=True):
            for val, target in zip(row, goals, strict=True):
                gap = self.variable(0, target if isinstance(target, int) else 7, "deficit")
                self.model.add_max_equality(gap, [0, target - val])
                gaps.append(gap)
        return [
            self.add_sum(gaps, "total_deficits"),
            self.add_sum((self.squared(v) for v in gaps), "deficit_squares"),
        ]

    def deviations(
        self,
        rows: Sequence[Sequence[cp_model.IntVar]],
        targets: Sequence[Sequence[int]],
    ) -> list[cp_model.IntVar]:
        devs = []
        for row, goals in zip(rows, targets, strict=True):
            for val, target in zip(row, goals, strict=True):
                low, high = self.bounds[val.index]
                diff_low = low - (target if isinstance(target, int) else 7)
                diff_high = high - (target if isinstance(target, int) else 0)
                diff = self.variable(diff_low, diff_high, "deviation_diff")
                self.model.add(diff == val - target)
                dev = self.variable(0, max(abs(diff_low), abs(diff_high)), "deviation")
                self.model.add_abs_equality(dev, diff)
                devs.append(dev)
        return [
            self.add_sum(devs, "total_deviations"),
            self.add_sum((self.squared(v) for v in devs), "deviation_squares"),
        ]

    def build_objectives(
        self,
        *,
        monthly_singles: Sequence[cp_model.IntVar],
        hours_vars: Sequence[cp_model.IntVar],
        scaled_capacities: Sequence[int],
        weekly_singles: Sequence[Sequence[cp_model.IntVar]],
        late_vars: Sequence[Sequence[cp_model.IntVar]],
        late_targets: Sequence[Sequence[int]],
        ac_vars: Sequence[Sequence[cp_model.IntVar]],
        ac_targets: Sequence[Sequence[int]],
        early_vars: Sequence[Sequence[cp_model.IntVar]],
        early_targets: Sequence[Sequence[int]],
        other_rows: Sequence[Sequence[cp_model.IntVar]],
        lazy_dispersion: bool = False,
        ac_priority: bool = False,
    ) -> tuple[tuple[list[cp_model.IntVar], ...], int]:
        if lazy_dispersion:
            ratio_range, ratio_q, denominator, handle = ratio_objectives(
                self.model,
                self.variable,
                hours_vars,
                scaled_capacities,
                self.bounds,
                checked=self.checked,
                lazy_dispersion=True,
            )
            self.last_dispersion_handle = handle
        else:
            ratio_range, ratio_q, denominator = ratio_objectives(
                self.model,
                self.variable,
                hours_vars,
                scaled_capacities,
                self.bounds,
                checked=self.checked,
            )
            self.last_dispersion_handle = None
        all_weekly_singles = [v for row in weekly_singles for v in row]
        if ac_priority:
            deviation, squares = self.deviations(ac_vars, ac_targets)
            # 2 max(0, d) = |d| + d. Reuse the deviation sum instead
            # of adding a max constraint for each person-week.
            signed = [actual - target
                      for row, goals in zip(ac_vars, ac_targets, strict=True)
                      for actual, target in zip(row, goals, strict=True)]
            excess = self.variable(0, self.bounds[deviation.index][1], "ac_excess_sum")
            self.model.add(2 * excess == deviation + sum(signed))
            ac_objectives = [deviation, excess, squares]
        else:
            ac_ranges = [self.spread(row) for row in ac_vars]
            # Preserve variable construction order for reproducible v1 searches.
            def legacy_ac_objectives():
                return [
                    *self.deviations(ac_vars, ac_targets),
                    self.maximum(ac_ranges, "maximum_ac_spread"),
                    self.add_sum(ac_ranges, "ac_spreads"),
                    self.add_sum((self.dispersion(row) for row in ac_vars), "ac_dispersions"),
                ]
        other_ranges = [self.spread(row) for row in other_rows]
        raw_objectives: list[cp_model.IntVar | list[cp_model.IntVar]] = [
            self.spread(monthly_singles),
            self.dispersion(monthly_singles),
            ratio_range,
            ratio_q,
            self.maximum(all_weekly_singles, "maximum_singles"),
            self.add_sum((self.squared(v) for v in all_weekly_singles), "weekly_single_squares"),
            *self.deficits(late_vars, late_targets),
            *(ac_objectives if ac_priority else legacy_ac_objectives()),
            *self.deficits(early_vars, early_targets),
            self.maximum(other_ranges, "maximum_other_spread"),
            self.add_sum(other_ranges, "other_spreads"),
            self.add_sum((self.dispersion(row) for row in other_rows), "other_dispersions"),
            self.add_sum(monthly_singles, "total_singles"),
        ]
        groups = tuple(v if isinstance(v, list) else [v] for v in raw_objectives)
        return groups, denominator


def _extract_assignments(
    solver: cp_model.CpSolver,
    actual_vars: Mapping[Assignment, cp_model.IntVar],
    virtual_vars: Mapping[Assignment, cp_model.IntVar],
) -> tuple[tuple[Assignment, ...], tuple[Assignment, ...]]:
    actual = tuple(
        sorted(
            (row for row, var in actual_vars.items() if solver.value(var)),
            key=lambda r: (r.date, str(r.shift_id), str(r.role_id), str(r.staff_id)),
        )
    )
    virtual = tuple(
        sorted(
            (row for row, var in virtual_vars.items() if solver.value(var)),
            key=lambda r: (r.date, str(r.shift_id), str(r.role_id), str(r.staff_id)),
        )
    )
    return actual, virtual


def _apply_incumbent_hints(built: BuiltNormalMonth, incumbent: _Incumbent) -> None:
    built.model.clear_hints()
    actual_set = set(incumbent.actual)
    virtual_set = set(incumbent.virtual)
    for row, var in built.actual_variables.items():
        built.model.add_hint(var, 1 if row in actual_set else 0)
    for row, var in built.virtual_variables.items():
        built.model.add_hint(var, 1 if row in virtual_set else 0)


def _variable_targets(mi, wt, rests, builder):
    # Fixed days cannot be pre-rest days, so each opportunity depends only on
    # this employee's rest bit. Use the same eligibility rules as the scorer.
    flags = {}
    compute_weekly_targets(mi, opportunities=flags)
    terms = defaultdict(list)
    for (week, sid, d), kinds in flags.items():
        for k, possible in enumerate(kinds):
            if possible:
                terms[week, sid, k].append(1 - rests.get((sid, d), 0))
    cp = mi.config.comfort_policy

    def minimum(*values):
        var = builder.variable(0, 7, "weekly_target")
        builder.model.add_min_equality(var, values)
        return var

    targets = [[], [], []]
    for week in wt.weeks:
        for rows in targets:
            rows.append([])
        for sid in wt.staff_ids:
            late, ac, early, combined = (sum(terms[week, sid, k]) for k in range(4))
            late_goal = minimum(cp.ac_target + cp.other_late_target, late)
            targets[0][-1].append(late_goal)
            targets[1][-1].append(minimum(cp.ac_target, ac))
            targets[2][-1].append(minimum(cp.early_target, early, combined - late_goal))
    return targets


def _encode_month_objectives(
    month_input: MonthInput,
    wt: WeeklyTargets,
    incumbent: _Incumbent,
    joint=False,
    ac_priority=False,
) -> _EncodedMonthObjectives:
    rests = {} if joint else None
    built = build_normal_month(
        month_input, include_virtual_weekly=True, rest_vars=rests
    )
    model = built.model
    builder = _ObjectiveBuilder(model)
    cfg = month_input.config
    max_shifts = month_input.policy["dailyRules"]["maxShifts"]
    staff_ids = wt.staff_ids
    staff_idx = {sid: i for i, sid in enumerate(staff_ids)}
    n_staff = len(staff_ids)
    week_idx_map = {w: i for i, w in enumerate(wt.weeks)}
    n_weeks = len(wt.weeks)

    for var in built.actual_variables.values():
        builder.register_bool(var)
    for var in built.virtual_variables.values():
        builder.register_bool(var)
    _apply_incumbent_hints(built, incumbent)

    actual_by_sds: dict[tuple[UUID, date, UUID], list[cp_model.IntVar]] = defaultdict(list)
    actual_shifts_by_sd: dict[tuple[UUID, date], set[UUID]] = defaultdict(set)
    for row, var in built.actual_variables.items():
        actual_by_sds[row.staff_id, row.date, row.shift_id].append(var)
        actual_shifts_by_sd[row.staff_id, row.date].add(row.shift_id)

    virtual_by_sds: dict[tuple[UUID, date, UUID], list[cp_model.IntVar]] = defaultdict(list)
    virtual_shifts_by_sd: dict[tuple[UUID, date], set[UUID]] = defaultdict(set)
    for row, var in built.virtual_variables.items():
        virtual_by_sds[row.staff_id, row.date, row.shift_id].append(var)
        virtual_shifts_by_sd[row.staff_id, row.date].add(row.shift_id)

    shift_minutes = {s.shift_id: s.paid_minutes for s in cfg.shifts}
    capacities = tuple(month_input.rest_plans[sid].capacity_minutes for sid in staff_ids)
    quantum = 0
    for cap in capacities:
        quantum = gcd(quantum, cap)
    for row in built.actual_variables:
        quantum = gcd(quantum, shift_minutes[row.shift_id])
    quantum = quantum or 1

    applicable = frozenset(cfg.comfort_policy.applicable_weekdays)
    late_sets, early_sets, comb_set, other_sets = _pattern_sets(cfg)
    unique_patterns = tuple(
        sorted(
            late_sets | early_sets | ({comb_set} if comb_set is not None else set()) | set(other_sets),
            key=lambda p: tuple(sorted(str(s) for s in p)),
        )
    )

    special_policy = month_input.policy.get("specialDayPolicy", {})
    special_weekday = special_policy.get("weekday", 6)
    special_role_raw = special_policy.get("roleId")
    special_role_id = UUID(str(special_role_raw)) if special_role_raw is not None else None

    def shift_worked_var(var_list: Sequence[cp_model.IntVar]) -> cp_model.IntVar:
        if len(var_list) == 1:
            return var_list[0]
        ws = builder.make_bool_var("worked_shift")
        model.add(ws == sum(var_list))
        return ws

    def encode_pattern_matches(
        ws_by_shift: Mapping[UUID, cp_model.IntVar],
    ) -> dict[frozenset[UUID], cp_model.IntVar]:
        available_shift_set = set(ws_by_shift)
        matches: dict[frozenset[UUID], cp_model.IntVar] = {}
        for pat in unique_patterns:
            if not pat <= available_shift_set:
                continue
            ind = builder.make_bool_var("pattern")
            in_vars = [ws_by_shift[s] for s in sorted(pat, key=str)]
            out_vars = [ws_by_shift[s] for s in sorted(available_shift_set - pat, key=str)]
            for v in in_vars:
                model.add(v == 1).only_enforce_if(ind)
            for v in out_vars:
                model.add(v == 0).only_enforce_if(ind)
            model.add_bool_or([ind, *(~v for v in in_vars), *out_vars])
            matches[pat] = ind
        return matches

    monthly_single_terms: list[list[cp_model.IntVar]] = [[] for _ in range(n_staff)]
    weekly_single_terms: list[list[list[cp_model.IntVar]]] = [[[] for _ in range(n_staff)] for _ in range(n_weeks)]
    hours_terms: list[list[tuple[int, cp_model.IntVar]]] = [[] for _ in range(n_staff)]
    hours_upper: list[int] = [0] * n_staff
    late_terms: list[list[list[cp_model.IntVar]]] = [[[] for _ in range(n_staff)] for _ in range(n_weeks)]
    ac_terms: list[list[list[cp_model.IntVar]]] = [[[] for _ in range(n_staff)] for _ in range(n_weeks)]
    early_terms: list[list[list[cp_model.IntVar]]] = [[[] for _ in range(n_staff)] for _ in range(n_weeks)]
    other_terms: list[list[list[list[cp_model.IntVar]]]] = [
        [[[] for _ in range(n_staff)] for _ in range(n_weeks)] for _ in other_sets
    ]
    sat_pair_vars: list[cp_model.IntVar] = []

    def append_pattern_terms(wi: int, pi: int, ws_map: Mapping[UUID, cp_model.IntVar]) -> None:
        for pat, ind in encode_pattern_matches(ws_map).items():
            if pat in late_sets:
                late_terms[wi][pi].append(ind)
            if comb_set is not None and pat == comb_set:
                ac_terms[wi][pi].append(ind)
            if pat in early_sets:
                early_terms[wi][pi].append(ind)
            for oi, oset in enumerate(other_sets):
                if pat == oset:
                    other_terms[oi][wi][pi].append(ind)

    for day in month_input.days:
        wi = week_idx_map[day.week_index]
        if day.counts_for_month_metrics:
            for sid in staff_ids:
                pi = staff_idx[sid]
                shifts_here = sorted(actual_shifts_by_sd.get((sid, day.date), ()), key=str)
                if not shifts_here:
                    continue
                ws_map = {sh: shift_worked_var(actual_by_sds[sid, day.date, sh]) for sh in shifts_here}
                day_mins = sorted((shift_minutes[sh] // quantum for sh in shifts_here), reverse=True)
                hours_upper[pi] = builder.checked(hours_upper[pi] + sum(day_mins[:max_shifts]))
                for sh, ws in ws_map.items():
                    hours_terms[pi].append((shift_minutes[sh] // quantum, ws))

                raw_req = day.raw_requests.get(sid)
                is_voluntary_day = (
                    raw_req is not None
                    and raw_req.kind == "PARTIAL_OFF"
                    and len(day.required.get(sid, ())) == 1
                )
                if not is_voluntary_day:
                    inv = builder.make_bool_var("inv_single")
                    total_today = sum(ws_map.values())
                    if max_shifts == 2:
                        model.add(total_today + inv == 2 * (1 - (rests or {}).get((sid, day.date), 0)))
                    else:
                        model.add(total_today == 1).only_enforce_if(inv)
                        model.add(total_today >= 2).only_enforce_if(~inv)
                    monthly_single_terms[pi].append(inv)
                    weekly_single_terms[wi][pi].append(inv)

                if special_role_id is not None and day.weekday == special_weekday:
                    role_vars = [
                        built.actual_variables[Assignment(sid, day.date, sh, special_role_id)]
                        for sh in shifts_here
                        if Assignment(sid, day.date, sh, special_role_id) in built.actual_variables
                    ]
                    if len(role_vars) >= 2:
                        paired = builder.make_bool_var("sat_pair")
                        model.add(sum(role_vars) >= 2).only_enforce_if(paired)
                        model.add(sum(role_vars) <= 1).only_enforce_if(~paired)
                        sat_pair_vars.append(paired)

                if day.weekday in applicable:
                    append_pattern_terms(wi, pi, ws_map)

        elif day.virtual_weekly is not None and day.weekday in applicable:
            for sid in staff_ids:
                pi = staff_idx[sid]
                shifts_here = sorted(virtual_shifts_by_sd.get((sid, day.date), ()), key=str)
                if not shifts_here:
                    continue
                ws_map = {sh: shift_worked_var(virtual_by_sds[sid, day.date, sh]) for sh in shifts_here}
                append_pattern_terms(wi, pi, ws_map)

    monthly_singles = [builder.add_sum(monthly_single_terms[pi], "monthly_singles") for pi in range(n_staff)]
    hours_vars = []
    for pi in range(n_staff):
        hvar = builder.variable(0, hours_upper[pi], "hours")
        model.add(hvar == sum(coef * v for coef, v in hours_terms[pi]))
        hours_vars.append(hvar)

    weekly_singles_vars = [
        [builder.add_sum(weekly_single_terms[wi][pi], "weekly_singles") for pi in range(n_staff)]
        for wi in range(n_weeks)
    ]
    late_vars = [
        [builder.add_sum(late_terms[wi][pi], "late_count") for pi in range(n_staff)]
        for wi in range(n_weeks)
    ]
    ac_vars = [
        [builder.add_sum(ac_terms[wi][pi], "ac_count") for pi in range(n_staff)]
        for wi in range(n_weeks)
    ]
    early_vars = [
        [builder.add_sum(early_terms[wi][pi], "early_count") for pi in range(n_staff)]
        for wi in range(n_weeks)
    ]
    other_rows = [
        [builder.add_sum(other_terms[oi][wi][pi], "other_count") for pi in range(n_staff)]
        for oi in range(len(other_sets))
        for wi in range(n_weeks)
    ]

    goals = (
        _variable_targets(month_input, wt, rests, builder)
        if rests
        else (wt.late_targets, wt.ac_targets, wt.early_targets)
    )
    groups, denominator = builder.build_objectives(
        monthly_singles=monthly_singles,
        hours_vars=hours_vars,
        scaled_capacities=[c // quantum for c in capacities],
        weekly_singles=weekly_singles_vars,
        late_vars=late_vars,
        late_targets=goals[0],
        ac_vars=ac_vars,
        ac_targets=goals[1],
        early_vars=early_vars,
        early_targets=goals[2],
        other_rows=other_rows,
        lazy_dispersion=True,
        ac_priority=ac_priority,
    )
    sat_pair_total = builder.add_sum(sat_pair_vars, "sat_pair_total") if sat_pair_vars else None

    validation_error = model.validate()
    if validation_error:
        raise NumericLimitError(f"MODEL_NUMERIC_LIMIT: model validation: {validation_error}")
    return _EncodedMonthObjectives(
        built=built,
        groups=groups,
        ac_priority=ac_priority,
        denominator=denominator,
        sat_pair_total=sat_pair_total,
        builder=builder,
        dispersion_handle=builder.last_dispersion_handle,
        rests=rests, counts=(hours_vars, quantum, monthly_singles, late_vars, ac_vars, early_vars),
    )


def _validate_and_score(
    month_input: MonthInput,
    rests_map: Mapping[UUID, Sequence[date]],
    max_shifts: int,
    wt: WeeklyTargets,
    cand_actual: tuple[Assignment, ...],
    cand_virtual: tuple[Assignment, ...],
    stage: str,
    ac_priority: bool = False,
) -> tuple[Metrics, tuple[int | Fraction, ...], int]:
    v_errors = violations(
        month_input.config,
        month_input.in_month_days,
        rests_map,
        cand_actual,
        virtual_assignments=cand_virtual,
        max_shifts=max_shifts,
    )
    if v_errors:
        raise RuntimeError(f"Independent validation failed at {stage}: {v_errors}")
    cand_metrics, cand_sat = extract_month_metrics(
        month_input, cand_actual, cand_virtual, weekly_targets=wt
    )
    return cand_metrics, independent_score(cand_metrics, ac_priority=ac_priority), cand_sat


def _run_lexicographic_layers(
    solver: cp_model.CpSolver,
    encoded: _EncodedMonthObjectives,
    month_input: MonthInput,
    rests_map: Mapping[UUID, Sequence[date]],
    max_shifts: int,
    wt: WeeklyTargets,
    incumbent: _Incumbent,
    *,
    deadline: float,
    stop_after_layer: int | None,
    clock: Callable[[], float],
    use_bounds: bool,
    on_layer_progress: Callable[[int, str, int], None] | None = None,
) -> tuple[int, list[LayerOutcome], bool]:
    model = encoded.built.model
    groups = list(encoded.groups)
    names = objective_names(encoded.ac_priority)
    proven_prefix = 0
    layer_outcomes: list[LayerOutcome] = []
    stopped_by_budget = False

    for layer_idx in range(1, len(groups) + 1):
        group = groups[layer_idx - 1]
        if (stop_after_layer is not None and proven_prefix >= stop_after_layer) or (deadline - clock() <= 0):
            stopped_by_budget = True
            layer_outcomes.append(
                LayerOutcome(
                    layer=layer_idx,
                    name=names[layer_idx - 1],
                    status="NOT_PROVEN",
                    value=incumbent.score[layer_idx - 1],
                    elapsed_seconds=0.0,
                )
            )
            for skipped_idx in range(layer_idx + 1, len(groups) + 1):
                layer_outcomes.append(
                    LayerOutcome(
                        layer=skipped_idx,
                        name=names[skipped_idx - 1],
                        status="SKIPPED",
                        value=incumbent.score[skipped_idx - 1],
                        elapsed_seconds=0.0,
                    )
                )
            break

        layer_start = clock()
        layer_optimal = True
        layer_feasible = False
        locked_digits: list[int] = []
        bound = (
            normal_lower_bound(incumbent.score[:proven_prefix], incumbent.metrics, ac_priority=encoded.ac_priority)
            if use_bounds else None
        )
        if bound is not None and incumbent.score[layer_idx - 1] < bound:
            raise RuntimeError(f"Verified schedule contradicts layer {layer_idx} lower bound")
        by_bound = incumbent.score[layer_idx - 1] == bound
        if by_bound:
            # Lock every digit, including leading zeros, before continuing.
            scale = encoded.denominator ** (layer_idx - 2) if layer_idx in (3, 4) else 1
            raw = int(incumbent.score[layer_idx - 1] * scale)
            for i, objective in enumerate(group):
                digit = (raw // BASE ** (len(group) - i - 1)) % BASE if layer_idx in (3, 4) else raw
                model.add(objective == digit)
                locked_digits.append(digit)
        elif layer_idx not in (3, 4) and bound:
            model.add(group[0] >= bound)
        pending = () if by_bound else group
        for objective in pending:
            remaining = deadline - clock()
            if remaining <= 0:
                layer_optimal = False
                stopped_by_budget = True
                break
            solver.parameters.max_time_in_seconds = max(0.001, remaining)
            model.minimize(objective)
            status = solver.solve(model)
            if status in (cp_model.INFEASIBLE, cp_model.MODEL_INVALID):
                raise RuntimeError(
                    f"Unexpected solver status {solver.status_name(status)} at layer {layer_idx}"
                )
            if status in (cp_model.OPTIMAL, cp_model.FEASIBLE):
                cand_actual, cand_virtual = _extract_assignments(
                    solver, encoded.built.actual_variables, encoded.built.virtual_variables
                )
                selected = selected_input(month_input, encoded.rests, solver)
                cand_metrics, cand_score, cand_sat = _validate_and_score(
                    selected,
                    {s: p.rest_dates for s, p in selected.rest_plans.items()},
                    max_shifts,
                    compute_weekly_targets(selected) if encoded.rests else wt,
                    cand_actual,
                    cand_virtual,
                    f"layer {layer_idx}", ac_priority=encoded.ac_priority,
                )
                if cand_score[:proven_prefix] != incumbent.score[:proven_prefix]:
                    raise RuntimeError(f"Layer {layer_idx} altered already-proven prefix {proven_prefix}")
                if cand_score < incumbent.score:
                    incumbent.selected = selected
                    incumbent.actual = cand_actual
                    incumbent.virtual = cand_virtual
                    incumbent.metrics = cand_metrics
                    incumbent.score = cand_score
                    incumbent.sat_pairs = cand_sat
                    _apply_incumbent_hints(encoded.built, incumbent)
                layer_feasible = True
            if status != cp_model.OPTIMAL:
                layer_optimal = False
                stopped_by_budget = True
                break
            opt_digit = int(solver.value(objective))
            locked_digits.append(opt_digit)
            model.add(objective == opt_digit)

        layer_elapsed = max(0.0, clock() - layer_start)
        if layer_optimal:
            encoded_raw = sum(d * (BASE ** k) for k, d in enumerate(reversed(locked_digits)))
            if layer_idx == 3:
                encoded_value: int | Fraction = Fraction(encoded_raw, encoded.denominator)
                if (
                    encoded.dispersion_handle is not None
                    and encoded.builder is not None
                    and not groups[3]
                ):
                    groups[3] = encoded.dispersion_handle.build_dispersion_objective(
                        model,
                        encoded.builder.variable,
                        spread_raw=encoded_raw,
                        checked=encoded.builder.checked,
                    )
                    val_err = model.validate()
                    if val_err:
                        raise NumericLimitError(f"MODEL_NUMERIC_LIMIT: L04 model validation: {val_err}")
            elif layer_idx == 4:
                encoded_value = Fraction(encoded_raw, encoded.denominator ** 2)
            else:
                encoded_value = encoded_raw
            if incumbent.score[layer_idx - 1] != encoded_value:
                raise RuntimeError(
                    f"Encoded layer {layer_idx} value {encoded_value} != independent score "
                    f"{incumbent.score[layer_idx - 1]}"
                )
            proven_prefix += 1
            if on_layer_progress is not None:
                on_layer_progress(layer_idx, names[layer_idx - 1], proven_prefix)
            layer_outcomes.append(
                LayerOutcome(
                    layer=layer_idx,
                    name=names[layer_idx - 1],
                    status="PROVEN_OPTIMAL",
                    by_bound=by_bound,
                    value=incumbent.score[layer_idx - 1],
                    elapsed_seconds=layer_elapsed,
                )
            )
        else:
            layer_outcomes.append(
                LayerOutcome(
                    layer=layer_idx,
                    name=names[layer_idx - 1],
                    status="FEASIBLE" if layer_feasible else "NOT_PROVEN",
                    value=incumbent.score[layer_idx - 1],
                    elapsed_seconds=layer_elapsed,
                )
            )
            for skipped_idx in range(layer_idx + 1, len(groups) + 1):
                layer_outcomes.append(
                    LayerOutcome(
                        layer=skipped_idx,
                        name=names[skipped_idx - 1],
                        status="SKIPPED",
                        value=incumbent.score[skipped_idx - 1],
                        elapsed_seconds=0.0,
                    )
                )
            break

    return proven_prefix, layer_outcomes, stopped_by_budget


def _run_saturday_pairing(
    solver: cp_model.CpSolver,
    encoded: _EncodedMonthObjectives,
    month_input: MonthInput,
    rests_map: Mapping[UUID, Sequence[date]],
    max_shifts: int,
    wt: WeeklyTargets,
    incumbent: _Incumbent,
    *,
    deadline: float,
    stop_after_layer: int | None,
    clock: Callable[[], float],
) -> tuple[bool, bool]:
    """Run CPF-REQ-027 Saturday same-day pairing tie-breaker after all components are proven optimal."""
    if encoded.sat_pair_total is None:
        return True, False
    remaining = deadline - clock()
    if remaining <= 0 or (stop_after_layer is not None and stop_after_layer < len(encoded.groups)):
        return False, True

    model = encoded.built.model
    _apply_incumbent_hints(encoded.built, incumbent)
    solver.parameters.max_time_in_seconds = max(0.001, remaining)
    model.maximize(encoded.sat_pair_total)
    sat_status = solver.solve(model)
    if sat_status in (cp_model.INFEASIBLE, cp_model.MODEL_INVALID):
        raise RuntimeError(f"Unexpected solver status {solver.status_name(sat_status)} at Saturday pairing")

    saturday_pair_proven = False
    if sat_status in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        cand_actual, cand_virtual = _extract_assignments(
            solver, encoded.built.actual_variables, encoded.built.virtual_variables
        )
        selected = selected_input(month_input, encoded.rests, solver)
        cand_metrics, cand_score, cand_sat = _validate_and_score(
            selected,
            {s: p.rest_dates for s, p in selected.rest_plans.items()},
            max_shifts,
            compute_weekly_targets(selected) if encoded.rests else wt,
            cand_actual,
            cand_virtual,
            "Saturday pairing", ac_priority=encoded.ac_priority,
        )
        if cand_score != incumbent.score:
            raise RuntimeError("Saturday pairing altered proven multi-component score")
        encoded_sat = int(solver.value(encoded.sat_pair_total))
        if cand_sat != encoded_sat:
            raise RuntimeError(
                f"Encoded Saturday pairing count {encoded_sat} != independent count {cand_sat}"
            )
        if sat_status == cp_model.OPTIMAL and cand_sat < incumbent.sat_pairs:
            raise RuntimeError(
                f"Optimal Saturday pairing count {cand_sat} < existing incumbent {incumbent.sat_pairs}"
            )
        if cand_sat > incumbent.sat_pairs:
            incumbent.selected = selected
            incumbent.actual = cand_actual
            incumbent.virtual = cand_virtual
            incumbent.metrics = cand_metrics
            incumbent.sat_pairs = cand_sat
        saturday_pair_proven = sat_status == cp_model.OPTIMAL

    return saturday_pair_proven, not saturday_pair_proven


def optimize_normal_month(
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
    clock: Callable[[], float] = monotonic,
    on_progress: Callable[[dict[str, Any]], None] | None = None,
    joint: bool = False,
    ac_priority: bool = False,
) -> NormalMonthOptimizationResult:
    """Solve full-month normal schedule optimizing exact multi-component lexicographic fairness and Saturday pairing."""
    if (
        not isfinite(total_budget_seconds)
        or not isfinite(per_attempt_seconds)
        or total_budget_seconds <= 0
        or per_attempt_seconds <= 0
    ):
        raise ValueError("Time budgets must be finite and positive")
    total_layers = len(objective_names(ac_priority))
    if stop_after_layer is not None and not (0 <= stop_after_layer <= total_layers):
        raise ValueError(f"stop_after_layer must be between 0 and {total_layers}")

    start_time = clock()
    deadline = start_time + total_budget_seconds

    def _emit_attempt(attempt_num: int) -> None:
        if on_progress is not None:
            on_progress(
                {
                    "phase": "NORMAL",
                    "elapsedMs": int(max(0.0, clock() - start_time) * 1000),
                    "attemptNumber": attempt_num,
                    "objectiveStage": "FEASIBILITY",
                    "provenPrefix": 0,
                }
            )

    if joint and candidate_rest_combinations is not None:
        raise ValueError("Joint search requires unrestricted pre-rest choices")
    legal = solve_legal_normal_month(
        config,
        policy=policy,
        seed=seed,
        occupied=occupied,
        max_attempts=max_attempts,
        total_budget_seconds=total_budget_seconds,
        per_attempt_seconds=per_attempt_seconds,
        candidate_rest_combinations=candidate_rest_combinations,
        clock=clock,
        deadline=deadline,
        joint=joint,
        on_attempt=_emit_attempt if on_progress is not None else None,
    )
    if legal.status != "FEASIBLE":
        scope = (
            "ALL_COMBINATIONS_INFEASIBLE"
            if legal.all_combinations_exhausted
            else "PARTIAL_PRE_REST_SEARCH"
        )
        return NormalMonthOptimizationResult(
            status=legal.status,
            stop_reason=legal.stop_reason,
            month_input=legal.month_input,
            actual_assignments=(),
            virtual_assignments=(),
            role_closures=legal.role_closures,
            substitution_needs=legal.substitution_needs,
            pre_rest_attempts=legal.attempts,
            weekly_targets=None,
            metrics=None,
            score=None,
            proven_prefix=0,
            saturday_pair_count=None,
            saturday_pair_proven=False,
            layers=(),
            diagnostics=legal.diagnostics,
            proof_scope=scope,
            remaining_budget_seconds=max(0.0, deadline - clock()),
        )

    month_input = legal.month_input
    max_shifts = month_input.policy["dailyRules"]["maxShifts"]
    rests_map = {sid: plan.rest_dates for sid, plan in month_input.rest_plans.items()}
    wt = compute_weekly_targets(month_input)

    init_metrics, init_sat_pairs = extract_month_metrics(
        month_input, legal.actual_assignments, legal.virtual_assignments, weekly_targets=wt
    )
    incumbent = _Incumbent(
        actual=legal.actual_assignments,
        virtual=legal.virtual_assignments,
        metrics=init_metrics,
        score=independent_score(init_metrics, ac_priority=ac_priority),
        sat_pairs=init_sat_pairs,
    )

    try:
        encoded = _encode_month_objectives(month_input, wt, incumbent, joint=joint, ac_priority=ac_priority)
    except NumericLimitError as exc:
        diag = InfeasibilityDiagnostic(code="MODEL_NUMERIC_LIMIT", rule_id="CPF-REQ-018", message=str(exc))
        return NormalMonthOptimizationResult(
            status="MODEL_NUMERIC_LIMIT",
            stop_reason="MODEL_NUMERIC_LIMIT",
            month_input=month_input,
            actual_assignments=(),
            virtual_assignments=(),
            role_closures=legal.role_closures,
            substitution_needs=legal.substitution_needs,
            pre_rest_attempts=legal.attempts,
            weekly_targets=wt,
            metrics=None,
            score=None,
            proven_prefix=0,
            saturday_pair_count=None,
            saturday_pair_proven=False,
            layers=(),
            diagnostics=(diag,),
            proof_scope="MODEL_NUMERIC_LIMIT",
            remaining_budget_seconds=max(0.0, deadline - clock()),
        )

    solver = cp_model.CpSolver()
    solver.parameters.num_search_workers = 1
    solver.parameters.random_seed = 20261118 ^ seed
    attempt_count = len(legal.attempts)

    def _emit_layer(layer_idx: int, layer_name: str, proven: int) -> None:
        if on_progress is not None:
            on_progress(
                {
                    "phase": "NORMAL",
                    "elapsedMs": int(max(0.0, clock() - start_time) * 1000),
                    "attemptNumber": attempt_count,
                    "objectiveStage": f"LAYER_{layer_idx}_{layer_name}",
                    "provenPrefix": proven,
                }
            )

    try:
        proven_prefix, layer_outcomes, stopped_by_budget = _run_lexicographic_layers(
            solver,
            encoded,
            month_input,
            rests_map,
            max_shifts,
            wt,
            incumbent,
            deadline=deadline,
            stop_after_layer=stop_after_layer,
            clock=clock,
            use_bounds=joint,
            on_layer_progress=_emit_layer if on_progress is not None else None,
        )
    except NumericLimitError as exc:
        diag = InfeasibilityDiagnostic(code="MODEL_NUMERIC_LIMIT", rule_id="CPF-REQ-018", message=str(exc))
        return NormalMonthOptimizationResult(
            status="MODEL_NUMERIC_LIMIT",
            stop_reason="MODEL_NUMERIC_LIMIT",
            month_input=month_input,
            actual_assignments=(),
            virtual_assignments=(),
            role_closures=legal.role_closures,
            substitution_needs=legal.substitution_needs,
            pre_rest_attempts=legal.attempts,
            weekly_targets=wt,
            metrics=None,
            score=None,
            proven_prefix=0,
            saturday_pair_count=None,
            saturday_pair_proven=False,
            layers=(),
            diagnostics=(diag,),
            proof_scope="MODEL_NUMERIC_LIMIT",
            remaining_budget_seconds=max(0.0, deadline - clock()),
        )

    saturday_pair_proven = False
    if proven_prefix == total_layers:
        if on_progress is not None:
            on_progress(
                {
                    "phase": "NORMAL",
                    "elapsedMs": int(max(0.0, clock() - start_time) * 1000),
                    "attemptNumber": attempt_count,
                    "objectiveStage": "SATURDAY_PAIRING",
                    "provenPrefix": proven_prefix,
                }
            )
        saturday_pair_proven, sat_stopped = _run_saturday_pairing(
            solver,
            encoded,
            month_input,
            rests_map,
            max_shifts,
            wt,
            incumbent,
            deadline=deadline,
            stop_after_layer=stop_after_layer,
            clock=clock,
        )
        if sat_stopped:
            stopped_by_budget = True

    if proven_prefix == total_layers and saturday_pair_proven:
        final_status: OptimizationStatus = "OPTIMAL"
        stop_reason = "ALL_LAYERS_PROVEN_OPTIMAL"
        proof_scope = "FIXED_PRE_REST_OPTIMAL"
    else:
        final_status = "FEASIBLE"
        stop_reason = "TIME_LIMIT_REACHED" if stopped_by_budget else "PARTIAL_PREFIX_STOPPED"
        proof_scope = "FIXED_PRE_REST_PARTIAL_PREFIX"

    extra_plan = extra_info = None
    if joint:
        proof_scope = proof_scope.replace("FIXED_PRE_REST", "JOINT_PRE_REST")
        extra_info = {"status": "SKIPPED", "layers": []}
        if not encoded.rests:
            extra_info["status"] = "NOT_APPLICABLE"
        elif saturday_pair_proven and clock() < deadline:
            if on_progress:
                on_progress(
                    dict(
                        phase="EXTRA",
                        objectiveStage="JOINT_BACKFILL",
                        provenPrefix=total_layers,
                        attemptNumber=attempt_count,
                        elapsedMs=int((clock() - start_time) * 1000),
                    )
                )
            from .joint import optimize_extra

            extra_plan = optimize_extra(
                encoded, incumbent, month_input, solver, deadline, clock, extra_info
            )
        month_input = incumbent.selected or month_input
        wt = compute_weekly_targets(month_input)
    return NormalMonthOptimizationResult(
        ac_priority=ac_priority,
        extra_plan=extra_plan,
        extra_info=extra_info,
        status=final_status,
        stop_reason=stop_reason,
        month_input=month_input,
        actual_assignments=incumbent.actual,
        virtual_assignments=incumbent.virtual,
        role_closures=legal.role_closures,
        substitution_needs=build_normal_month(month_input).substitution_needs
        if joint
        else legal.substitution_needs,
        pre_rest_attempts=legal.attempts,
        weekly_targets=wt,
        metrics=incumbent.metrics,
        score=incumbent.score,
        proven_prefix=proven_prefix,
        saturday_pair_count=incumbent.sat_pairs,
        saturday_pair_proven=saturday_pair_proven,
        layers=tuple(layer_outcomes),
        diagnostics=(),
        proof_scope=proof_scope,
        remaining_budget_seconds=max(0.0, deadline - clock()),
    )


def solve_candidates(candidates, *, ac_priority=False):
    """Select a candidate by independently encoded CP-SAT objectives.

    The table contains only raw per-person metrics, never oracle scores.
    This proves the objective encoding on finite sets; it does not construct
    legal real-month schedules, targets, capacities or pre-rest selections.
    """
    if not candidates:
        raise ValueError("No candidates")
    reference = candidates[0]
    for candidate in candidates:
        for hours, capacity in zip(candidate.hours, candidate.capacities, strict=True):
            if capacity < 0 or hours < 0 or (capacity == 0 and hours != 0):
                raise ValueError("Invalid capacity or normal hours")
        for field in ("capacities", "late_targets", "ac_targets", "early_targets"):
            if getattr(candidate, field) != getattr(reference, field):
                raise ValueError("Capacities and targets must be fixed before optimization")

    model = cp_model.CpModel()
    builder = _ObjectiveBuilder(model)

    # Exact unit reduction cancels a shared time quantum before LCM scaling.
    quantum = 0
    for capacity in reference.capacities:
        quantum = gcd(quantum, capacity)
    for candidate in candidates:
        for hours in candidate.hours:
            quantum = gcd(quantum, hours)
    quantum = quantum or 1
    columns = []

    def raw_vector_from(raw_rows, label, transform=lambda v: v):
        if len({len(values) for values in raw_rows}) != 1:
            raise ValueError("Metric dimensions differ")
        result = []
        for index in range(len(raw_rows[0])):
            values = [transform(values[index]) for values in raw_rows]
            if any(not isinstance(v, int) or v < 0 for v in values):
                raise ValueError("Metrics must be nonnegative integers")
            var = builder.variable(min(values), max(values), label)
            columns.append((var, values))
            result.append(var)
        return result

    def raw_vector(field, row=None, transform=lambda v: v):
        raw = [getattr(c, field) if row is None else getattr(c, field)[row] for c in candidates]
        return raw_vector_from(raw, field, transform=transform)

    def raw_matrix(field):
        if any(len(getattr(c, field)) != len(getattr(reference, field)) for c in candidates):
            raise ValueError("Week dimensions differ")
        return [raw_vector(field, row) for row in range(len(getattr(reference, field)))]

    monthly = raw_vector("singles")
    hours = raw_vector("hours", transform=lambda value: value // quantum)
    weekly_singles = raw_matrix("weekly_singles")
    late, ac, early = (raw_matrix(field) for field in ("late", "ac", "early"))

    if all(c.other_patterns is not None for c in candidates):
        other_rows_per_cand = [
            tuple(row for matrix in c.other_patterns for row in matrix) for c in candidates
        ]
        if len({len(rows) for rows in other_rows_per_cand}) != 1:
            raise ValueError("Other pattern dimensions differ")
        other_rows = [
            raw_vector_from([rows[i] for rows in other_rows_per_cand], "other")
            for i in range(len(other_rows_per_cand[0]))
        ]
    else:
        bc = raw_matrix("bc")
        ab = raw_matrix("ab")
        other_rows = [*bc, *ab]

    selected = builder.variable(0, len(candidates) - 1, "selected")
    model.add_allowed_assignments(
        [selected, *(v for v, _ in columns)],
        [[i, *(values[i] for _, values in columns)] for i in range(len(candidates))],
    )

    groups, denominator = builder.build_objectives(
        monthly_singles=monthly,
        ac_priority=ac_priority,
        hours_vars=hours,
        scaled_capacities=[c // quantum for c in reference.capacities],
        weekly_singles=weekly_singles,
        late_vars=late,
        late_targets=reference.late_targets,
        ac_vars=ac,
        ac_targets=reference.ac_targets,
        early_vars=early,
        early_targets=reference.early_targets,
        other_rows=other_rows,
    )
    validation_error = model.validate()
    if validation_error:
        raise NumericLimitError(f"MODEL_NUMERIC_LIMIT: model validation: {validation_error}")

    solver = cp_model.CpSolver()
    solver.parameters.num_search_workers = 1
    solver.parameters.random_seed = 20261118
    deadline = monotonic() + 10
    prefix = 0
    status = cp_model.UNKNOWN
    incumbent = None
    for group in groups:
        for objective in group:
            remaining = deadline - monotonic()
            if remaining <= 0:
                break
            solver.parameters.max_time_in_seconds = remaining
            model.minimize(objective)
            status = solver.solve(model)
            if status in (cp_model.FEASIBLE, cp_model.OPTIMAL):
                encoded = [
                    sum(solver.value(digit) * BASE ** k for k, digit in enumerate(reversed(parts)))
                    for parts in groups
                ]
                encoded[2] = Fraction(encoded[2], denominator)
                encoded[3] = Fraction(encoded[3], denominator ** 2)
                incumbent = (solver.value(selected), tuple(encoded))
            if status != cp_model.OPTIMAL:
                break
            model.add(objective == solver.value(objective))
        else:
            prefix += 1
            continue
        break
    selected_index, vector = incumbent or (None, None)
    return {
        "status": "OPTIMAL" if prefix == len(groups) else "FEASIBLE" if incumbent else solver.status_name(status),
        "proven_prefix": prefix,
        "selected": selected_index,
        "score": vector,
    }

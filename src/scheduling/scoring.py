"""Pure-Python weekly target derivation, month metric extraction, and versioned exact scoring."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from fractions import Fraction
from itertools import combinations
from typing import Any
from uuid import UUID

from .contracts import Configuration, IndependentSlot
from .domain import Assignment, Metrics, WeeklyTargets
from .rest import MonthInput

OBJECTIVE_NAMES: tuple[str, ...] = (
    "monthly_singles_spread",
    "monthly_singles_dispersion",
    "normal_ratio_spread",
    "normal_ratio_dispersion",
    "weekly_singles_max",
    "weekly_singles_squares",
    "late_deficit_sum",
    "late_deficit_squares",
    # L09-L10 retain historical snapshot keys while scoring two-sided |ac - ac_target| deviation (CPF-REQ-018).
    "ac_deficit_sum",
    "ac_deficit_squares",
    "ac_weekly_spread_max",
    "ac_weekly_spread_sum",
    "ac_weekly_dispersion_sum",
    "early_deficit_sum",
    "early_deficit_squares",
    "other_weekly_spread_max",
    "other_weekly_spread_sum",
    "other_weekly_dispersion_sum",
    "monthly_singles_total",
)


def objective_names(ac_priority=False):
    if ac_priority:
        return (*OBJECTIVE_NAMES[:8], "ac_deviation_sum", "ac_excess_sum",
                "ac_deviation_squares", *OBJECTIVE_NAMES[13:])
    return OBJECTIVE_NAMES


def _shifts_overlap(shifts: Mapping[UUID, Any], a: UUID, b: UUID) -> bool:
    sa, sb = shifts[a], shifts[b]
    return sa.start_time < sb.end_time and sb.start_time < sa.end_time


def pattern_sets(config: Configuration) -> tuple[
    frozenset[frozenset[UUID]],
    frozenset[frozenset[UUID]],
    frozenset[UUID] | None,
    tuple[frozenset[UUID], ...],
]:
    mapping = config.comfort_policy.pattern_mapping
    late_sets = frozenset(frozenset(p) for p in mapping.late if p)
    early_sets = frozenset(frozenset(p) for p in mapping.early if p)
    comb_set = frozenset(mapping.combination) if mapping.combination else None
    other_sets = tuple(dict.fromkeys(frozenset(p) for p in mapping.other if p))
    return late_sets, early_sets, comb_set, other_sets


def _effective_day_for_weekly(month_input: MonthInput, day):
    if day.counts_for_month_metrics:
        rests_today = frozenset(
            sid for sid, plan in month_input.rest_plans.items() if day.date in plan.rest_dates
        )
        return day.open_shifts, day.available, day.off, day.required, day.fixed, rests_today
    if day.virtual_weekly is not None:
        return (
            day.weekly_pattern_open_shifts,
            day.weekly_pattern_available,
            {},
            {},
            day.weekly_pattern_fixed,
            frozenset(),
        )
    return None


def _enumerate_legal_shift_subsets(
    legal_shifts: Sequence[UUID],
    mandatory: frozenset[UUID],
    shifts: Mapping[UUID, Any],
    max_shifts: int,
) -> list[frozenset[UUID]]:
    if not mandatory <= set(legal_shifts) or len(mandatory) > max_shifts:
        return []
    possible: list[frozenset[UUID]] = []
    for size in range(max(1, len(mandatory)), min(max_shifts, len(legal_shifts)) + 1):
        for combo in combinations(legal_shifts, size):
            cset = frozenset(combo)
            if not mandatory <= cset:
                continue
            if any(_shifts_overlap(shifts, a, b) for a, b in combinations(combo, 2)):
                continue
            possible.append(cset)
    return possible


def compute_weekly_targets(month_input: MonthInput, *, opportunities=None) -> WeeklyTargets:
    """Compute frozen per-person weekly pattern opportunities, targets, and forced-fixed counts (CPF-REQ-013..017)."""
    config = month_input.config
    cp = config.comfort_policy
    applicable = frozenset(cp.applicable_weekdays)
    max_shifts = month_input.policy["dailyRules"]["maxShifts"]
    late_sets, early_sets, comb_set, _ = pattern_sets(config)
    total_late_setting = cp.ac_target + cp.other_late_target

    shifts = {s.shift_id: s for s in config.shifts}
    ft_staff = sorted((s for s in config.staff if s.employment_type == "FT"), key=lambda row: row.staff_id)
    staff_ids = tuple(s.staff_id for s in ft_staff)
    staff_by_id = {s.staff_id: s for s in ft_staff}

    weeks = tuple(sorted({d.week_index for d in month_input.days}))
    days_by_week: dict[int, list] = defaultdict(list)
    for d in month_input.days:
        days_by_week[d.week_index].append(d)

    late_targets_rows: list[tuple[int, ...]] = []
    ac_targets_rows: list[tuple[int, ...]] = []
    early_targets_rows: list[tuple[int, ...]] = []
    late_opps_rows: list[tuple[int, ...]] = []
    ac_opps_rows: list[tuple[int, ...]] = []
    early_opps_rows: list[tuple[int, ...]] = []
    forced_late_rows: list[tuple[int, ...]] = []
    forced_ac_rows: list[tuple[int, ...]] = []
    forced_early_rows: list[tuple[int, ...]] = []

    for w in weeks:
        w_late_t, w_ac_t, w_early_t = [], [], []
        w_late_o, w_ac_o, w_early_o = [], [], []
        w_forced_l, w_forced_a, w_forced_e = [], [], []

        participating = []
        for day in days_by_week[w]:
            if day.weekday not in applicable:
                continue
            eff = _effective_day_for_weekly(month_input, day)
            if eff is None:
                continue
            open_shifts, available, off, required, fixed, rests_today = eff
            if opportunities is not None:
                rests_today = frozenset()
            if not open_shifts:
                continue

            closed_cells: set[tuple[UUID, UUID]] = set()
            immovable_fixed_list = []
            for f in fixed:
                is_avail = (
                    f.shift_id in available.get(f.staff_id, frozenset()) - off.get(f.staff_id, frozenset())
                    and f.staff_id not in rests_today
                )
                if not is_avail:
                    if not f.allow_substitution:
                        closed_cells.add((f.shift_id, f.role_id))
                else:
                    immovable_fixed_list.append(f)

            # Tally immovable available fixed assignments per (shift, role) and per shift (CPF-REQ-015).
            fixed_cell_counts: dict[tuple[UUID, UUID], int] = defaultdict(int)
            fixed_shift_counts: dict[UUID, int] = defaultdict(int)
            staff_fixed_cell_counts: dict[tuple[UUID, UUID, UUID], int] = defaultdict(int)
            staff_fixed_shift_counts: dict[tuple[UUID, UUID], int] = defaultdict(int)
            for f in immovable_fixed_list:
                if (f.shift_id, f.role_id) in closed_cells:
                    continue
                fixed_cell_counts[f.shift_id, f.role_id] += 1
                fixed_shift_counts[f.shift_id] += 1
                staff_fixed_cell_counts[f.staff_id, f.shift_id, f.role_id] += 1
                staff_fixed_shift_counts[f.staff_id, f.shift_id] += 1

            cell_caps: dict[tuple[UUID, UUID], tuple[int, int | None]] = {}
            for slot in config.coverage.slots:
                if slot.weekday != day.weekday or slot.shift_id not in open_shifts or not slot.maximum_count:
                    continue
                if isinstance(slot, IndependentSlot):
                    if (slot.shift_id, slot.role_id) not in closed_cells:
                        cell_caps[slot.shift_id, slot.role_id] = (slot.maximum_count, None)
                else:
                    for req in slot.role_requirements:
                        if req.maximum_count and (slot.shift_id, req.role_id) not in closed_cells:
                            cell_caps[slot.shift_id, req.role_id] = (req.maximum_count, slot.maximum_count)

            participating.append(
                (
                    day.date,
                    available,
                    off,
                    required,
                    immovable_fixed_list,
                    rests_today,
                    closed_cells,
                    cell_caps,
                    fixed_cell_counts,
                    fixed_shift_counts,
                    staff_fixed_cell_counts,
                    staff_fixed_shift_counts,
                )
            )

        for sid in staff_ids:
            person = staff_by_id[sid]
            person_roles = frozenset(person.role_ids)
            late_opp = ac_opp = early_opp = combined_opp = 0
            forced_l = forced_a = forced_e = 0

            for (
                day_date,
                available,
                off,
                required,
                immovable_fixed_list,
                rests_today,
                closed_cells,
                cell_caps,
                fixed_cell_counts,
                fixed_shift_counts,
                staff_fixed_cell_counts,
                staff_fixed_shift_counts,
            ) in participating:
                if sid in rests_today:
                    continue
                reg_avail = available.get(sid, frozenset())
                avail_here = reg_avail - off.get(sid, frozenset())

                def _open_shifts_for(shift_pool: frozenset[UUID]) -> list[UUID]:
                    allowed: set[UUID] = set()
                    for (sh, role), (role_max, shared_max) in cell_caps.items():
                        if sh not in shift_pool or role not in person_roles:
                            continue
                        other_role_fixed = fixed_cell_counts[sh, role] - staff_fixed_cell_counts[sid, sh, role]
                        if other_role_fixed >= role_max:
                            continue
                        if shared_max is not None:
                            other_shared_fixed = fixed_shift_counts[sh] - staff_fixed_shift_counts[sid, sh]
                            if other_shared_fixed >= shared_max:
                                continue
                        allowed.add(sh)
                    return sorted(allowed, key=str)

                legal_shifts = _open_shifts_for(avail_here)
                if not legal_shifts:
                    continue
                immovable_fixed = frozenset(
                    f.shift_id
                    for f in immovable_fixed_list
                    if f.staff_id == sid and (f.shift_id, f.role_id) not in closed_cells
                )
                mandatory = required.get(sid, frozenset()) | immovable_fixed
                possible_sets = _enumerate_legal_shift_subsets(legal_shifts, mandatory, shifts, max_shifts)
                if not possible_sets:
                    continue

                can_late = any(s in late_sets for s in possible_sets)
                can_ac = comb_set is not None and comb_set in possible_sets
                can_early = any(s in early_sets for s in possible_sets)
                if opportunities is not None:
                    opportunities[w, sid, day_date] = (can_late, can_ac, can_early, can_late or can_early)
                if can_late:
                    late_opp += 1
                if can_ac:
                    ac_opp += 1
                if can_early:
                    early_opp += 1
                if can_late or can_early:
                    combined_opp += 1

                if immovable_fixed:
                    reg_legal_shifts = _open_shifts_for(reg_avail)
                    fixed_only_sets = _enumerate_legal_shift_subsets(
                        reg_legal_shifts, immovable_fixed, shifts, max_shifts
                    )
                    if fixed_only_sets:
                        if all(s in late_sets for s in fixed_only_sets):
                            forced_l += 1
                        if comb_set is not None and all(s == comb_set for s in fixed_only_sets):
                            forced_a += 1
                        if all(s in early_sets for s in fixed_only_sets):
                            forced_e += 1

            p_late = min(total_late_setting, late_opp)
            p_ac = min(cp.ac_target, ac_opp) if comb_set is not None else 0
            p_early = max(0, min(cp.early_target, early_opp, combined_opp - p_late))
            w_late_t.append(p_late)
            w_ac_t.append(p_ac)
            w_early_t.append(p_early)
            w_late_o.append(late_opp)
            w_ac_o.append(ac_opp)
            w_early_o.append(early_opp)
            w_forced_l.append(forced_l)
            w_forced_a.append(forced_a)
            w_forced_e.append(forced_e)

        late_targets_rows.append(tuple(w_late_t))
        ac_targets_rows.append(tuple(w_ac_t))
        early_targets_rows.append(tuple(w_early_t))
        late_opps_rows.append(tuple(w_late_o))
        ac_opps_rows.append(tuple(w_ac_o))
        early_opps_rows.append(tuple(w_early_o))
        forced_late_rows.append(tuple(w_forced_l))
        forced_ac_rows.append(tuple(w_forced_a))
        forced_early_rows.append(tuple(w_forced_e))

    return WeeklyTargets(
        weeks=weeks,
        staff_ids=staff_ids,
        late_targets=tuple(late_targets_rows),
        ac_targets=tuple(ac_targets_rows),
        early_targets=tuple(early_targets_rows),
        late_opportunities=tuple(late_opps_rows),
        ac_opportunities=tuple(ac_opps_rows),
        early_opportunities=tuple(early_opps_rows),
        forced_fixed_late=tuple(forced_late_rows),
        forced_fixed_ac=tuple(forced_ac_rows),
        forced_fixed_early=tuple(forced_early_rows),
    )


def _is_voluntary_single(day, staff_id: UUID, worked_shifts: frozenset[UUID]) -> bool:
    raw = day.raw_requests.get(staff_id)
    if raw is None or raw.kind != "PARTIAL_OFF":
        return False
    req = day.required.get(staff_id, frozenset())
    return len(req) == 1 and worked_shifts == req


def extract_month_metrics(
    month_input: MonthInput,
    actual_assignments: Sequence[Assignment],
    virtual_assignments: Sequence[Assignment] = (),
    *,
    weekly_targets: WeeklyTargets | None = None,
) -> tuple[Metrics, int]:
    """Independently compute Metrics and Saturday same-day pair count from raw assignments."""
    config = month_input.config
    wt = weekly_targets if weekly_targets is not None else compute_weekly_targets(month_input)
    staff_ids = wt.staff_ids
    staff_idx = {sid: i for i, sid in enumerate(staff_ids)}
    n_staff = len(staff_ids)
    week_idx_map = {w: i for i, w in enumerate(wt.weeks)}
    n_weeks = len(wt.weeks)

    shift_minutes = {s.shift_id: s.paid_minutes for s in config.shifts}
    applicable = frozenset(config.comfort_policy.applicable_weekdays)
    late_sets, early_sets, comb_set, other_sets = pattern_sets(config)

    special_policy = month_input.policy.get("specialDayPolicy", {})
    special_weekday = special_policy.get("weekday", 6)
    special_role_raw = special_policy.get("roleId")
    special_role_id = UUID(str(special_role_raw)) if special_role_raw is not None else None

    counting_dates = frozenset(d.date for d in month_input.days if d.counts_for_month_metrics)
    actual_by_staff_day: dict[tuple[UUID, date], set[UUID]] = defaultdict(set)
    actual_special_role_count: dict[tuple[UUID, date], int] = defaultdict(int)
    hours = [0] * n_staff
    for row in actual_assignments:
        if row.staff_id not in staff_idx or row.date not in counting_dates:
            continue
        actual_by_staff_day[row.staff_id, row.date].add(row.shift_id)
        hours[staff_idx[row.staff_id]] += shift_minutes[row.shift_id]
        if special_role_id is not None and row.role_id == special_role_id:
            actual_special_role_count[row.staff_id, row.date] += 1

    virtual_by_staff_day: dict[tuple[UUID, date], set[UUID]] = defaultdict(set)
    for row in virtual_assignments:
        if row.staff_id in staff_idx:
            virtual_by_staff_day[row.staff_id, row.date].add(row.shift_id)

    singles = [0] * n_staff
    weekly_singles = [[0] * n_staff for _ in range(n_weeks)]
    late = [[0] * n_staff for _ in range(n_weeks)]
    ac = [[0] * n_staff for _ in range(n_weeks)]
    early = [[0] * n_staff for _ in range(n_weeks)]
    other_counts = [[[0] * n_staff for _ in range(n_weeks)] for _ in other_sets]
    saturday_pairs = 0

    def _tally_patterns(wi: int, pi: int, worked: frozenset[UUID]) -> None:
        if worked in late_sets:
            late[wi][pi] += 1
        if comb_set is not None and worked == comb_set:
            ac[wi][pi] += 1
        if worked in early_sets:
            early[wi][pi] += 1
        for oi, oset in enumerate(other_sets):
            if worked == oset:
                other_counts[oi][wi][pi] += 1

    for day in month_input.days:
        wi = week_idx_map[day.week_index]
        if day.counts_for_month_metrics:
            for sid in staff_ids:
                pi = staff_idx[sid]
                worked = frozenset(actual_by_staff_day.get((sid, day.date), ()))
                if len(worked) == 1 and not _is_voluntary_single(day, sid, worked):
                    singles[pi] += 1
                    weekly_singles[wi][pi] += 1
                if (
                    special_role_id is not None
                    and day.weekday == special_weekday
                    and actual_special_role_count.get((sid, day.date), 0) >= 2
                ):
                    saturday_pairs += 1
                if day.weekday in applicable and worked:
                    _tally_patterns(wi, pi, worked)
        elif day.virtual_weekly is not None and day.weekday in applicable:
            for sid in staff_ids:
                pi = staff_idx[sid]
                worked = frozenset(virtual_by_staff_day.get((sid, day.date), ()))
                if worked:
                    _tally_patterns(wi, pi, worked)

    capacities = tuple(month_input.rest_plans[sid].capacity_minutes for sid in staff_ids)
    other_tuples = tuple(tuple(tuple(row) for row in mat) for mat in other_counts)
    zero_matrix = tuple((0,) * n_staff for _ in range(n_weeks))
    bc_matrix = other_tuples[0] if len(other_tuples) >= 1 else zero_matrix
    ab_matrix = other_tuples[1] if len(other_tuples) >= 2 else zero_matrix

    metrics = Metrics(
        singles=tuple(singles),
        hours=tuple(hours),
        capacities=capacities,
        weekly_singles=tuple(tuple(row) for row in weekly_singles),
        late=tuple(tuple(row) for row in late),
        ac=tuple(tuple(row) for row in ac),
        early=tuple(tuple(row) for row in early),
        bc=bc_matrix,
        ab=ab_matrix,
        late_targets=wt.late_targets,
        ac_targets=wt.ac_targets,
        early_targets=wt.early_targets,
        other_patterns=other_tuples,
    )
    return metrics, saturday_pairs


def score(metrics, *, ac_priority=False):
    """Pure Python oracle: no calls to the CP-SAT objective builder."""
    def spread(values):
        return max(values, default=0) - min(values, default=0)

    def dispersion(values):
        return len(values) * sum(v * v for v in values) - sum(values) ** 2

    def deficit_summary(actual, targets):
        deficits = [
            max(0, target - value)
            for row, goals in zip(actual, targets, strict=True)
            for value, target in zip(row, goals, strict=True)
        ]
        return sum(deficits), sum(v * v for v in deficits)

    def deviation_summary(actual, targets):
        deviations = [
            abs(value - target)
            for row, goals in zip(actual, targets, strict=True)
            for value, target in zip(row, goals, strict=True)
        ]
        return sum(deviations), sum(v * v for v in deviations)

    ratios = []
    for hours, capacity in zip(metrics.hours, metrics.capacities, strict=True):
        if capacity < 0 or hours < 0 or (capacity == 0 and hours != 0):
            raise ValueError("Invalid capacity or normal hours")
        if capacity:
            ratios.append(Fraction(hours, capacity))
    singles = [v for row in metrics.weekly_singles for v in row]
    deviation, squares = deviation_summary(metrics.ac, metrics.ac_targets)
    if ac_priority:
        excess = sum(max(0, actual - target)
                     for row, goals in zip(metrics.ac, metrics.ac_targets, strict=True)
                     for actual, target in zip(row, goals, strict=True))
        ac_scores = (deviation, excess, squares)
    else:
        ac_spreads = [spread(row) for row in metrics.ac]
        ac_scores = (deviation, squares, max(ac_spreads, default=0), sum(ac_spreads),
                     sum(dispersion(row) for row in metrics.ac))
    other_rows = (
        tuple(row for matrix in metrics.other_patterns for row in matrix)
        if metrics.other_patterns is not None
        else (*metrics.bc, *metrics.ab)
    )
    other_spreads = [spread(row) for row in other_rows]
    return (
        spread(metrics.singles), dispersion(metrics.singles),
        spread(ratios), dispersion(ratios), max(singles, default=0),
        sum(v * v for v in singles),
        *deficit_summary(metrics.late, metrics.late_targets),
        *ac_scores,
        *deficit_summary(metrics.early, metrics.early_targets),
        max(other_spreads, default=0), sum(other_spreads),
        sum(dispersion(row) for row in other_rows),
        sum(metrics.singles),
    )

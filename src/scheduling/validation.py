"""Check decoded assignments against source configuration; no CP model imports."""

from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from datetime import date
from itertools import combinations
from uuid import UUID

from .calendar import Day, expand
from .contracts import Configuration, Fixed, IndependentSlot
from .domain import Assignment


def _validate_single_day(
    config: Configuration,
    day_date: date,
    weekday: int,
    open_shifts: frozenset[UUID],
    available: Mapping[UUID, frozenset[UUID]],
    off: Mapping[UUID, frozenset[UUID]],
    required: Mapping[UUID, frozenset[UUID]],
    fixed: Sequence[Fixed],
    rests_today: frozenset[UUID],
    rows: list[Assignment],
    people: Mapping[UUID, object],
    shifts: Mapping[UUID, object],
    max_shifts: int,
) -> list[str]:
    checks: list[str] = []
    if len(set(rows)) != len(rows):
        checks.append("DUPLICATE_ASSIGNMENT")

    counts = Counter((r.shift_id, r.role_id) for r in rows)
    blocked: set[tuple[UUID, UUID]] = set()
    for f in fixed:
        staff_avail = available.get(f.staff_id, frozenset()) - off.get(f.staff_id, frozenset())
        if not (f.shift_id in staff_avail and f.staff_id not in rests_today) and not f.allow_substitution:
            blocked.add((f.shift_id, f.role_id))

    obligatory: Counter[tuple[UUID, UUID]] = Counter()
    for f in fixed:
        cell = (f.shift_id, f.role_id)
        if cell in blocked:
            continue
        staff_avail = available.get(f.staff_id, frozenset()) - off.get(f.staff_id, frozenset())
        if f.shift_id in staff_avail and f.staff_id not in rests_today:
            if not any(r.staff_id == f.staff_id and (r.shift_id, r.role_id) == cell for r in rows):
                checks.append("MISSING_FIXED")
            obligatory[cell] += 1
        elif f.allow_substitution:
            obligatory[cell] += 1

    if any(counts[cell] < n for cell, n in obligatory.items()):
        checks.append("MISSING_SUBSTITUTE")

    allowed: set[tuple[UUID, UUID]] = set()
    for slot in config.coverage.slots:
        if slot.weekday != weekday or slot.shift_id not in open_shifts:
            continue
        shift = slot.shift_id
        if isinstance(slot, IndependentSlot):
            cell = (shift, slot.role_id)
            if cell in blocked:
                continue
            n = counts[cell]
            if slot.maximum_count:
                allowed.add(cell)
        else:
            n = sum(r.shift_id == shift for r in rows)
            for req in slot.role_requirements:
                cell = (shift, req.role_id)
                if cell not in blocked:
                    if req.maximum_count and slot.maximum_count:
                        allowed.add(cell)
                    if not req.minimum_count <= counts[cell] <= req.maximum_count:
                        checks.append("ROLE_COUNT")
        if not slot.minimum_full_time <= n <= slot.maximum_count:
            checks.append("SHIFT_COUNT")

    for row in rows:
        staff = people.get(row.staff_id)
        if (
            staff is None
            or staff.employment_type != "FT"
            or row.role_id not in staff.role_ids
            or (row.shift_id, row.role_id) not in allowed
            or row.shift_id not in available.get(row.staff_id, frozenset())
            or row.shift_id in off.get(row.staff_id, frozenset())
            or row.staff_id in rests_today
        ):
            checks.append("ILLEGAL_ASSIGNMENT")

    for person, s in people.items():
        if s.employment_type != "FT":
            continue
        person_rows = [r for r in rows if r.staff_id == person and r.shift_id in shifts]
        assigned = [shifts[r.shift_id] for r in person_rows]
        if len(person_rows) != len({r.shift_id for r in person_rows}):
            checks.append("SAME_SHIFT_MULTI_ROLE")
        if len(assigned) > max_shifts or any(
            a.start_time < b.end_time and b.start_time < a.end_time
            for a, b in combinations(assigned, 2)
        ):
            checks.append("DAILY_LIMIT_OR_OVERLAP")
        if not required.get(person, frozenset()) <= {a.shift_id for a in assigned}:
            checks.append("MISSING_REQUESTED_SHIFT")
        if (
            not assigned
            and person not in rests_today
            and any(
                r in s.role_ids and shift in available.get(person, frozenset()) - off.get(person, frozenset())
                for shift, r in allowed
            )
        ):
            checks.append("UNREQUESTED_OFF")

    for req in config.coverage.daily_distinct_minimums:
        if req.weekday != weekday or not open_shifts:
            continue
        role = next(r for r in config.roles if r.role_id == req.role_id)
        if any(
            (shift, req.role_id) not in blocked
            for w in role.weekly_open
            if w.weekday == weekday
            for shift in w.shift_ids
            if shift in open_shifts
        ):
            if len({r.staff_id for r in rows if r.role_id == req.role_id}) < req.minimum_count:
                checks.append("DAILY_ROLE_MINIMUM")

    return checks


def violations(
    config: Configuration,
    days: Sequence[Day],
    rests: Mapping[UUID, Sequence[date]],
    assignments: Sequence[Assignment],
    *,
    virtual_assignments: Sequence[Assignment] | None = None,
    max_shifts: int = 2,
) -> list[str]:
    """Independently verify actual (and optional virtual weekly-pattern) assignments against raw config."""
    checks: list[str] = []
    dates = {d.date for d in days}
    if any(a.date not in dates for a in assignments):
        checks.append("DATE_OUTSIDE_RUN")

    people = {s.staff_id: s for s in config.staff}
    shifts = {s.shift_id: s for s in config.shifts}
    rebuilt = expand(config)
    by_date = {d.date: d for d in rebuilt}

    # Verify pre-rest dates: FT-only, no duplicates, in-month, open, available, not personal off/fixed.
    for person, rest_dates in rests.items():
        staff = people.get(person)
        if staff is None or staff.employment_type != "FT":
            if rest_dates:
                checks.append("PRE_REST_CONFLICT")
            continue
        if len(set(rest_dates)) != len(rest_dates):
            checks.append("PRE_REST_CONFLICT")
        for rest_day in rest_dates:
            d = by_date.get(rest_day)
            if d is None or not d.in_month:
                checks.append("PRE_REST_CONFLICT")
                continue
            if rest_day not in dates:
                continue
            if (
                not d.counts_for_month_metrics
                or not d.available.get(person)
                or person in d.off
                or any(f.staff_id == person for f in d.fixed)
            ):
                checks.append("PRE_REST_CONFLICT")

    rows_by_date: dict[date, list[Assignment]] = defaultdict(list)
    for row in assignments:
        rows_by_date[row.date].append(row)

    for day in rebuilt:
        if day.date not in dates:
            continue
        rows = rows_by_date[day.date]
        if not day.in_month:
            if rows:
                checks.append("ASSIGNMENT_OUT_OF_MONTH")
            continue
        if day.special_closed:
            if rows:
                checks.append("ASSIGNMENT_ON_SPECIAL_CLOSED")
            continue
        rests_today = frozenset(p for p, rdates in rests.items() if day.date in rdates)
        checks.extend(
            _validate_single_day(
                config=config,
                day_date=day.date,
                weekday=day.weekday,
                open_shifts=day.open_shifts,
                available=day.available,
                off=day.off,
                required=day.required,
                fixed=day.fixed,
                rests_today=rests_today,
                rows=rows,
                people=people,
                shifts=shifts,
                max_shifts=max_shifts,
            )
        )

    if virtual_assignments is not None:
        virtual_days = {d.date: d for d in rebuilt if d.virtual_weekly is not None}
        if any(a.date not in virtual_days for a in virtual_assignments):
            checks.append("VIRTUAL_ASSIGNMENT_ON_NON_VIRTUAL_DAY")
        v_rows_by_date: dict[date, list[Assignment]] = defaultdict(list)
        for row in virtual_assignments:
            v_rows_by_date[row.date].append(row)
        for day_date, day in virtual_days.items():
            checks.extend(
                _validate_single_day(
                    config=config,
                    day_date=day_date,
                    weekday=day.weekday,
                    open_shifts=day.weekly_pattern_open_shifts,
                    available=day.weekly_pattern_available,
                    off={},
                    required={},
                    fixed=day.weekly_pattern_fixed,
                    rests_today=frozenset(),
                    rows=v_rows_by_date[day_date],
                    people=people,
                    shifts=shifts,
                    max_shifts=max_shifts,
                )
            )

    return checks


def final_violations(
    month_input,
    normal_snapshot,
    final_snapshot,
) -> list[str]:
    """Independently verify frozen normal snapshot, final backfill assignments, hours, metrics, and traceability (zero CP-SAT)."""
    from fractions import Fraction

    from .scoring import compute_weekly_targets, extract_month_metrics, score as independent_score

    config = month_input.config
    max_shifts = month_input.policy["dailyRules"]["maxShifts"]
    rests_map = {sid: plan.rest_dates for sid, plan in month_input.rest_plans.items()}
    extra_role_ids = frozenset(UUID(str(r)) for r in month_input.policy["extraPolicy"]["roleIds"])
    people = {s.staff_id: s for s in config.staff}
    shifts = {s.shift_id: s for s in config.shifts}
    shift_minutes = {s.shift_id: s.paid_minutes for s in config.shifts}

    checks: list[str] = []

    # 1. Verify normal snapshot itself passes independent hard constraints & metrics/score recomputation.
    checks.extend(
        violations(
            config,
            month_input.in_month_days,
            rests_map,
            normal_snapshot.actual_assignments,
            virtual_assignments=normal_snapshot.virtual_assignments,
            max_shifts=max_shifts,
        )
    )
    rebuilt_wt = compute_weekly_targets(month_input)
    if normal_snapshot.weekly_targets != rebuilt_wt:
        checks.append("NORMAL_WEEKLY_TARGETS_MISMATCH")
    rebuilt_metrics, rebuilt_sat = extract_month_metrics(
        month_input,
        normal_snapshot.actual_assignments,
        normal_snapshot.virtual_assignments,
        weekly_targets=rebuilt_wt,
    )
    rebuilt_score = independent_score(rebuilt_metrics)
    if normal_snapshot.metrics != rebuilt_metrics:
        checks.append("NORMAL_METRICS_MISMATCH")
    if normal_snapshot.score != rebuilt_score:
        checks.append("NORMAL_SCORE_MISMATCH")
    if normal_snapshot.saturday_pair_count != rebuilt_sat:
        checks.append("NORMAL_SATURDAY_PAIR_MISMATCH")

    # 2. Verify normal snapshot is strictly preserved inside final_snapshot without mutation or duplicates.
    normal_list = list(normal_snapshot.actual_assignments)
    final_list = list(final_snapshot.assignments)
    backfill_list = list(final_snapshot.backfill_assignments)
    if len(set(final_list)) != len(final_list):
        checks.append("DUPLICATE_ASSIGNMENT")
    if len(set(backfill_list)) != len(backfill_list):
        checks.append("DUPLICATE_BACKFILL_ASSIGNMENT")
    normal_set = set(normal_list)
    final_set = set(final_list)
    backfill_set = set(backfill_list)
    if not normal_set <= final_set:
        checks.append("NORMAL_SNAPSHOT_MUTATED")
    if normal_set & backfill_set:
        checks.append("BACKFILL_OVERLAPS_NORMAL")
    if final_set - normal_set != backfill_set:
        checks.append("BACKFILL_DIFF_MISMATCH")

    # 3. Independently rebuild calendar & check every backfill assignment + final day/slot hard constraints.
    rebuilt_days = {d.date: d for d in expand(config) if d.in_month}
    normal_by_date: dict[date, list[Assignment]] = defaultdict(list)
    final_by_date: dict[date, list[Assignment]] = defaultdict(list)
    backfill_by_date: dict[date, list[Assignment]] = defaultdict(list)
    for row in normal_list:
        normal_by_date[row.date].append(row)
    for row in final_list:
        final_by_date[row.date].append(row)
    for row in backfill_list:
        backfill_by_date[row.date].append(row)

    has_unknown_shift = False
    for row in backfill_list:
        day = rebuilt_days.get(row.date)
        staff = people.get(row.staff_id)
        if row.shift_id not in shifts:
            has_unknown_shift = True
            checks.append("BACKFILL_UNKNOWN_SHIFT")
            continue
        if day is None or not day.counts_for_month_metrics:
            checks.append("BACKFILL_ON_CLOSED_OR_OUT_OF_MONTH")
            continue
        if staff is None or staff.employment_type != "FT" or row.role_id not in staff.role_ids:
            checks.append("BACKFILL_ILLEGAL_STAFF_OR_ROLE")
        if row.role_id not in extra_role_ids:
            checks.append("BACKFILL_DISALLOWED_ROLE")
        if row.date not in rests_map.get(row.staff_id, ()):
            checks.append("BACKFILL_NOT_PRE_REST")
        if row.shift_id not in day.available.get(row.staff_id, frozenset()) or row.shift_id in day.off.get(row.staff_id, frozenset()):
            checks.append("BACKFILL_UNAVAILABLE_OR_OFF")

    expected_closures: set[tuple[date, UUID, UUID, UUID]] = set()
    expected_shortfalls: set[tuple[date, int, UUID, UUID | None, str, int, int, int, tuple[UUID, ...]]] = set()
    allowed_by_date: dict[date, set[tuple[UUID, UUID]]] = {}

    for day_date, day in rebuilt_days.items():
        if not day.counts_for_month_metrics:
            if final_by_date[day_date]:
                checks.append("ASSIGNMENT_ON_CLOSED_DAY")
            continue
        rests_today = frozenset(p for p, rdates in rests_map.items() if day_date in rdates)
        blocked: set[tuple[UUID, UUID]] = set()
        for f in day.fixed:
            staff_avail = day.available.get(f.staff_id, frozenset()) - day.off.get(f.staff_id, frozenset())
            if not (f.shift_id in staff_avail and f.staff_id not in rests_today) and not f.allow_substitution:
                blocked.add((f.shift_id, f.role_id))
                expected_closures.add((day_date, f.shift_id, f.role_id, f.staff_id))

        f_rows = final_by_date[day_date]
        n_rows = normal_by_date[day_date]
        f_counts = Counter((r.shift_id, r.role_id) for r in f_rows)
        n_counts = Counter((r.shift_id, r.role_id) for r in n_rows)
        f_shift_counts = Counter(r.shift_id for r in f_rows)
        n_shift_counts = Counter(r.shift_id for r in n_rows)

        allowed: set[tuple[UUID, UUID]] = set()
        for slot in config.coverage.slots:
            if slot.weekday != day.weekday or slot.shift_id not in day.open_shifts:
                continue
            shift = slot.shift_id
            if isinstance(slot, IndependentSlot):
                cell = (shift, slot.role_id)
                if cell in blocked:
                    continue
                if slot.maximum_count:
                    allowed.add(cell)
                n_val = f_counts[cell]
                if not slot.minimum_full_time <= n_val <= slot.maximum_count:
                    checks.append("SHIFT_COUNT")
                if f_counts[cell] > max(n_counts[cell], slot.target_count):
                    checks.append("BACKFILL_EXCEEDS_TARGET")
                gap = max(0, slot.target_count - n_val)
                if gap > 0:
                    expected_shortfalls.add(
                        (day_date, day.weekday, shift, slot.role_id, "INDEPENDENT", slot.target_count, n_val, gap, ())
                    )
            else:
                n_val = f_shift_counts[shift]
                if not slot.minimum_full_time <= n_val <= slot.maximum_count:
                    checks.append("SHIFT_COUNT")
                if f_shift_counts[shift] > max(n_shift_counts[shift], slot.target_count):
                    checks.append("BACKFILL_EXCEEDS_TARGET")
                for req in slot.role_requirements:
                    cell = (shift, req.role_id)
                    if cell not in blocked:
                        if req.maximum_count and slot.maximum_count:
                            allowed.add(cell)
                        if not req.minimum_count <= f_counts[cell] <= req.maximum_count:
                            checks.append("ROLE_COUNT")
                gap = max(0, slot.target_count - n_val)
                if gap > 0:
                    closed_here = tuple(
                        sorted(
                            (r.role_id for r in slot.role_requirements if (shift, r.role_id) in blocked),
                            key=str,
                        )
                    )
                    expected_shortfalls.add(
                        (day_date, day.weekday, shift, None, "SHARED", slot.target_count, n_val, gap, closed_here)
                    )

        allowed_by_date[day_date] = allowed
        for row in backfill_by_date[day_date]:
            if row.shift_id not in shifts:
                continue
            if (row.shift_id, row.role_id) in blocked:
                checks.append("BACKFILL_CLOSED_ROLE")
            elif (row.shift_id, row.role_id) not in allowed:
                checks.append("BACKFILL_UNOPENED_CELL")

        for person, s in people.items():
            if s.employment_type != "FT":
                continue
            person_rows = [r for r in f_rows if r.staff_id == person and r.shift_id in shifts]
            assigned = [shifts[r.shift_id] for r in person_rows]
            if len(person_rows) != len({r.shift_id for r in person_rows}):
                checks.append("SAME_SHIFT_MULTI_ROLE")
            if len(assigned) > max_shifts or any(
                a.start_time < b.end_time and b.start_time < a.end_time
                for a, b in combinations(assigned, 2)
            ):
                checks.append("DAILY_LIMIT_OR_OVERLAP")

    # 4. Verify role closures and remaining shortfalls independently.
    actual_closures = {
        (c.date, c.shift_id, c.role_id, c.original_staff_id) for c in normal_snapshot.role_closures
    }
    if actual_closures != expected_closures:
        checks.append("ROLE_CLOSURES_MISMATCH")

    actual_shortfalls = {
        (
            s.date,
            s.weekday,
            s.shift_id,
            s.role_id,
            s.counting_mode,
            s.target_count,
            s.assigned_count,
            s.shortfall,
            tuple(s.closed_roles),
        )
        for s in final_snapshot.remaining_shortfalls
    }
    if actual_shortfalls != expected_shortfalls:
        checks.append("REMAINING_SHORTFALLS_MISMATCH")

    # 5. Verify staff hours arithmetic, formal normal ratio, final singles & Saturday stats.
    ft_ids = sorted(month_input.rest_plans)
    special_policy = month_input.policy.get("specialDayPolicy", {})
    special_weekday = special_policy.get("weekday", 6)
    special_role_raw = special_policy.get("roleId")
    special_role_id = UUID(str(special_role_raw)) if special_role_raw is not None else None

    if not has_unknown_shift:
        rebuilt_final_metrics, rebuilt_final_sat = extract_month_metrics(
            month_input,
            final_list,
            normal_snapshot.virtual_assignments,
            weekly_targets=rebuilt_wt,
        )
        if final_snapshot.final_saturday_pair_count != rebuilt_final_sat:
            checks.append("FINAL_SATURDAY_PAIR_MISMATCH")
        if backfill_list:
            cp = config.comfort_policy
            cap_late = cp.ac_target + cp.other_late_target
            cap_ac = cp.ac_target
            cap_early = cp.early_target
            for wi in range(len(rebuilt_wt.weeks)):
                if any(
                    rebuilt_final_metrics.late[wi][pi] > max(cap_late, rebuilt_metrics.late[wi][pi])
                    or rebuilt_final_metrics.ac[wi][pi] > max(cap_ac, rebuilt_metrics.ac[wi][pi])
                    or rebuilt_final_metrics.early[wi][pi] > max(cap_early, rebuilt_metrics.early[wi][pi])
                    for pi in range(len(ft_ids))
                ):
                    checks.append("BACKFILL_EXCEEDS_WEEKLY_TARGET")
                    break
    else:
        rebuilt_final_metrics = None

    def _sat_by_staff(rows: Sequence[Assignment]) -> tuple[Counter[UUID], Counter[UUID]]:
        s_cnt: Counter[UUID] = Counter()
        r_day: Counter[tuple[UUID, date]] = Counter()
        for r in rows:
            d = rebuilt_days.get(r.date)
            if d is None or not d.counts_for_month_metrics or d.weekday != special_weekday:
                continue
            s_cnt[r.staff_id] += 1
            if special_role_id is not None and r.role_id == special_role_id:
                r_day[r.staff_id, r.date] += 1
        p_cnt: Counter[UUID] = Counter()
        for (sid, _d), cnt in r_day.items():
            if cnt >= 2:
                p_cnt[sid] += 1
        return s_cnt, p_cnt

    exp_norm_sat_s, exp_norm_sat_p = _sat_by_staff(normal_list)
    exp_fin_sat_s, exp_fin_sat_p = _sat_by_staff(final_list)

    summary_by_staff = {s.staff_id: s for s in final_snapshot.staff_summaries}
    if set(summary_by_staff) != set(ft_ids):
        checks.append("STAFF_SUMMARY_MISMATCH")
    else:
        for i, sid in enumerate(ft_ids):
            summ = summary_by_staff[sid]
            exp_norm = sum(shift_minutes.get(r.shift_id, 0) for r in normal_list if r.staff_id == sid)
            exp_bf = sum(shift_minutes.get(r.shift_id, 0) for r in backfill_list if r.staff_id == sid)
            exp_cap = month_input.rest_plans[sid].capacity_minutes
            exp_ratio = Fraction(exp_norm, exp_cap) if exp_cap else None
            if (
                summ.capacity_minutes != exp_cap
                or summ.normal_minutes != exp_norm
                or summ.backfill_minutes != exp_bf
                or summ.final_minutes != exp_norm + exp_bf
            ):
                checks.append("FINAL_HOURS_MISMATCH")
            if summ.normal_ratio != exp_ratio:
                checks.append("NORMAL_RATIO_MISMATCH")
            if (
                summ.normal_singles != rebuilt_metrics.singles[i]
                or (rebuilt_final_metrics is not None and summ.final_singles != rebuilt_final_metrics.singles[i])
                or summ.normal_saturday_shifts != exp_norm_sat_s[sid]
                or summ.final_saturday_shifts != exp_fin_sat_s[sid]
                or summ.normal_saturday_pairs != exp_norm_sat_p[sid]
                or summ.final_saturday_pairs != exp_fin_sat_p[sid]
            ):
                checks.append("FINAL_METRICS_MISMATCH")

    # 6. Verify pre_rest_traces, backfill_steps, and exact traced_assignments correspondence.
    expected_rest_traces: dict[tuple[UUID, date], tuple[str, tuple[Assignment, ...]]] = {}
    for sid in ft_ids:
        person = people[sid]
        for rest_day in rests_map[sid]:
            d = rebuilt_days.get(rest_day)
            if d is None or not d.counts_for_month_metrics:
                continue
            filled = tuple(
                sorted(
                    (r for r in backfill_by_date[rest_day] if r.staff_id == sid),
                    key=lambda r: (r.date, str(r.shift_id), str(r.role_id), str(r.staff_id)),
                )
            )
            avail = d.available.get(sid, frozenset()) - d.off.get(sid, frozenset())
            qual_open = sorted(
                {sh for sh, role in allowed_by_date.get(rest_day, ()) if sh in avail and role in person.role_ids},
                key=str,
            )
            max_poss = 0
            for sz in range(min(max_shifts, len(qual_open)), 0, -1):
                if any(
                    not any(
                        shifts[a].start_time < shifts[b].end_time and shifts[b].start_time < shifts[a].end_time
                        for a, b in combinations(combo, 2)
                    )
                    for combo in combinations(qual_open, sz)
                ):
                    max_poss = sz
                    break
            if not filled:
                exp_status = "UNFILLED"
            elif max_poss > 0 and len(filled) >= max_poss:
                exp_status = "FULLY_FILLED"
            else:
                exp_status = "PARTIALLY_FILLED"
            expected_rest_traces[sid, rest_day] = (exp_status, filled)

    actual_rest_traces = {
        (t.staff_id, t.date): (t.status, tuple(t.filled_shifts), t.source)
        for t in final_snapshot.pre_rest_traces
    }
    if len(actual_rest_traces) != len(final_snapshot.pre_rest_traces) or set(actual_rest_traces) != set(expected_rest_traces):
        checks.append("PRE_REST_TRACES_MISMATCH")
    else:
        for key, (exp_st, exp_filled) in expected_rest_traces.items():
            act_st, act_filled, act_src = actual_rest_traces[key]
            if act_st != exp_st or act_filled != exp_filled or act_src != "SYSTEM_PRE_REST":
                checks.append("PRE_REST_TRACES_MISMATCH")
                break

    running_minutes = {
        sid: sum(shift_minutes.get(r.shift_id, 0) for r in normal_list if r.staff_id == sid)
        for sid in ft_ids
    }
    step_rows: list[Assignment] = []
    steps_ok = True
    for expected_round, step in enumerate(final_snapshot.backfill_steps, start=1):
        exp_tier = "DOUBLE" if len(step.assignments) == 2 else "SINGLE" if len(step.assignments) == 1 else None
        exp_added = sum(shift_minutes.get(a.shift_id, 0) for a in step.assignments)
        if (
            step.round_index != expected_round
            or exp_tier is None
            or step.tier != exp_tier
            or step.staff_id not in running_minutes
            or step.current_minutes_before != running_minutes[step.staff_id]
            or step.added_minutes != exp_added
            or step.current_minutes_after != running_minutes[step.staff_id] + exp_added
            or any(a.staff_id != step.staff_id or a.date != step.date for a in step.assignments)
        ):
            steps_ok = False
            break
        running_minutes[step.staff_id] = step.current_minutes_after
        step_rows.extend(step.assignments)
    if not steps_ok or len(step_rows) != len(backfill_list) or set(step_rows) != backfill_set:
        checks.append("BACKFILL_STEPS_MISMATCH")

    norm_traced = [t for t in final_snapshot.traced_assignments if t.stage == "NORMAL"]
    bf_traced = [t for t in final_snapshot.traced_assignments if t.source == "EXTRA_BACKFILL"]
    norm_traced_rows = [Assignment(t.staff_id, t.date, t.shift_id, t.role_id) for t in norm_traced]
    bf_traced_rows = [Assignment(t.staff_id, t.date, t.shift_id, t.role_id) for t in bf_traced]
    if len(norm_traced_rows) != len(normal_list) or set(norm_traced_rows) != normal_set:
        checks.append("INVALID_NORMAL_TRACE")
    if len(bf_traced_rows) != len(backfill_list) or set(bf_traced_rows) != backfill_set:
        checks.append("INVALID_BACKFILL_TRACE")
    for t in bf_traced:
        if t.stage != "FINAL_EXTRA" or t.pre_rest_date != t.date or t.date not in rests_map.get(t.staff_id, ()):
            checks.append("INVALID_BACKFILL_TRACE")

    return checks

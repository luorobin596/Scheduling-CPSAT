"""Joint pre-rest and extra assignments after locking normal objectives."""

from collections import Counter, defaultdict
from itertools import combinations
from uuid import UUID

from ortools.sat.python import cp_model

from .backfill import backfill_normal_snapshot
from .bounds import leximin_upper_bound
from .contracts import IndependentSlot
from .normal import _shifts_overlap, selected_input
from .scoring import compute_weekly_targets, pattern_sets
from .solver import _extract_assignments, _validate_and_score


def _protect(encoded, base, wt, metrics, actual):
    model = encoded.built.model
    hours, quantum, singles, late, ac, early = encoded.counts
    saturdays = {d.date for d in base.in_month_days if d.weekday == 6}
    sat = Counter(a.staff_id for a in actual if a.date in saturdays)
    limits = {}
    for i, sid in enumerate(wt.staff_ids):
        plan = base.rest_plans[sid]
        if plan.personal_minutes < plan.allowance_minutes:
            continue
        model.add(hours[i] * quantum >= metrics.hours[i])
        model.add(singles[i] <= metrics.singles[i])
        model.add(
            sum(
                x
                for a, x in encoded.built.actual_variables.items()
                if a.staff_id == sid and a.date in saturdays
            )
            <= sat[sid]
        )
        weekly = []
        # Protected staff have no pre-rest decisions, hence fixed opportunities.
        for w in range(len(wt.weeks)):
            upper = max(metrics.late[w][i], wt.late_targets[w][i])
            model.add(late[w][i] <= upper)
            row = [upper]
            for counts, values, targets in (
                (ac, metrics.ac, wt.ac_targets),
                (early, metrics.early, wt.early_targets),
            ):
                goal = targets[w][i]
                gap = abs(values[w][i] - goal)
                model.add_linear_constraint(counts[w][i], goal - gap, goal + gap)
                row.append(gap)
            weekly.append(row)
        limits[str(sid)] = {
            "minutes": metrics.hours[i],
            "singles": metrics.singles[i],
            "saturday": sat[sid],
            "weekly": weekly,
        }
    return limits


def _extra_goals(ordered, doubles, *, fairness_first):
    """Use the same priorities for CP expressions and feasible snapshots."""
    goals = []
    if not fairness_first:  # v2 fixes the last amount via the total.
        goals.append(("total", sum(ordered)))
        ordered = ordered[:-1]
    goals.extend((f"leximin_{i + 1}", x) for i, x in enumerate(ordered))
    goals.append(("doubles", doubles))
    return goals


def _extras(encoded, mi, wt):
    model = encoded.built.model
    cfg = mi.config
    cp = cfg.comfort_policy
    late, early, ac, _ = pattern_sets(cfg)
    roles = {UUID(str(r)) for r in mi.policy["extraPolicy"]["roleIds"]}
    shifts = {s.shift_id: s for s in cfg.shifts}
    days = {d.date: d for d in mi.in_month_days}
    by_person = defaultdict(list)
    normal, added = defaultdict(list), defaultdict(list)
    for a, x in encoded.built.actual_variables.items():
        normal[a.date, a.shift_id, a.role_id].append(x)
        if (a.staff_id, a.date) in encoded.rests and a.role_id in roles:
            by_person[a.staff_id, a.date].append(a)

    patterns = {}
    weekly = defaultdict(list)
    minutes = defaultdict(list)
    doubles = []
    person_caps = defaultdict(list)
    for (sid, d), rows in by_person.items():
        day = days[d]
        choices = []
        day_cap = 0
        for size in range(1, mi.policy["dailyRules"]["maxShifts"] + 1):
            for group in combinations(rows, size):
                ids = frozenset(a.shift_id for a in group)
                if len(ids) != size or any(
                    _shifts_overlap(shifts, a, b) for a, b in combinations(ids, 2)
                ):
                    continue
                v = model.new_bool_var("extra_day")
                patterns[group] = v
                choices.append(v)
                if size == 2:
                    doubles.append(v)
                duration = sum(shifts[sh].paid_minutes for sh in ids)
                minutes[sid].append(duration * v)
                day_cap = max(day_cap, duration)
                for a in group:
                    added[d, a.shift_id, a.role_id].append(v)
                if day.weekday in cp.applicable_weekdays:
                    for k, match in enumerate((ids in late, ids == ac, ids in early)):
                        if match:
                            weekly[day.week_index, sid, k].append(v)
        person_caps[sid].append(day_cap)
        model.add(sum(choices) <= encoded.rests[sid, d])

    def cap_extra(xs, ys, target):
        if ys:
            used = model.new_bool_var("extra_used")
            model.add_max_equality(used, ys)
            model.add(sum(xs) + sum(ys) <= target).only_enforce_if(used)

    for d, day in days.items():
        for slot in cfg.coverage.slots:
            if day.weekday != slot.weekday or slot.shift_id not in day.open_shifts:
                continue
            if isinstance(slot, IndependentSlot):
                key = d, slot.shift_id, slot.role_id
                cap_extra(
                    normal[key], added[key], min(slot.target_count, slot.maximum_count)
                )
            else:
                xs, ys = [], []
                for req in slot.role_requirements:
                    key = d, slot.shift_id, req.role_id
                    model.add(sum(normal[key]) + sum(added[key]) <= req.maximum_count)
                    xs.extend(normal[key])
                    ys.extend(added[key])
                cap_extra(xs, ys, min(slot.target_count, slot.maximum_count))
    caps = (cp.ac_target + cp.other_late_target, cp.ac_target, cp.early_target)
    for (week, sid, k), vs in weekly.items():
        count = encoded.counts[3 + k][wt.weeks.index(week)][wt.staff_ids.index(sid)]
        cap_extra([count], vs, caps[k])

    # Insertion sorting network. Equal minima, including forced zeros, cannot
    # block improvement of the next order statistic.
    ordered = []
    ceilings = []
    upper = 31 * sum(s.paid_minutes for s in cfg.shifts)
    for sid in wt.staff_ids:
        if not mi.rest_plans[sid].rest_dates:
            continue
        # Dates may move. Take the largest possible daily amounts across
        # ALL candidate dates, up to the fixed number of pre-rest days.
        days_off = len(mi.rest_plans[sid].rest_dates)
        ceilings.append(sum(sorted(person_caps[sid], reverse=True)[:days_off]))
        carry = sum(minutes[sid])
        for i, old in enumerate(ordered):
            lo = model.new_int_var(0, upper, "lower")
            hi = model.new_int_var(0, upper, "higher")
            model.add_min_equality(lo, [carry, old])
            model.add(hi + lo == carry + old)
            ordered[i], carry = lo, hi
        ordered.append(carry)
    goals = _extra_goals(ordered, sum(doubles), fairness_first=encoded.ac_priority)
    return patterns, goals, sorted(ceilings) if encoded.ac_priority else None


def optimize_extra(encoded, inc, mi, solver, deadline, clock, info):
    model = encoded.built.model
    base = inc.selected or mi
    wt = compute_weekly_targets(base)
    if encoded.sat_pair_total is not None:
        model.add(encoded.sat_pair_total == inc.sat_pairs)
    info["protection"] = _protect(encoded, base, wt, inc.metrics, inc.actual)
    patterns, goals, ceilings = _extras(encoded, base, wt)
    fallback = backfill_normal_snapshot(
        base, inc.actual, inc.virtual, fair=True, ac_priority=encoded.ac_priority
    )
    if fallback.validation_errors:
        raise RuntimeError(f"Invalid fallback: {fallback.validation_errors}")
    best = fallback.final_snapshot.backfill_assignments
    paid = {s.shift_id: s.paid_minutes for s in base.config.shifts}

    def rank(rows):
        totals = {sid: 0 for sid, p in base.rest_plans.items() if p.rest_dates}
        visits = Counter()
        for a in rows:
            totals[a.staff_id] += paid[a.shift_id]
            visits[a.staff_id, a.date] += 1
        goals_for_rows = _extra_goals(
            sorted(totals.values()),
            sum(n == 2 for n in visits.values()),
            fairness_first=encoded.ac_priority,
        )
        return tuple(value for _, value in goals_for_rows)

    best_rank = rank(best)
    model.clear_hints()
    for variables, chosen in (
        (encoded.built.actual_variables, set(inc.actual)),
        (encoded.built.virtual_variables, set(inc.virtual)),
    ):
        for a, v in variables.items():
            model.add_hint(v, int(a in chosen))
    for (sid, d), v in encoded.rests.items():
        model.add_hint(v, int(d in base.rest_plans[sid].rest_dates))
    for group, v in patterns.items():
        model.add_hint(
            v,
            int(
                set(group)
                == {
                    a
                    for a in best
                    if a.staff_id == group[0].staff_id and a.date == group[0].date
                }
            ),
        )
    info["status"] = "PARTIAL"
    for index, (name, goal) in enumerate(goals):
        start = clock()
        if start >= deadline:
            break
        # Earlier entries are locked. Never constrain the v3 total to
        # that of the fallback, which could exclude a fairer allocation.
        model.add(goal >= best_rank[index])
        if name.startswith("leximin_"):
            upper = leximin_upper_bound(best_rank, index, paid.values(), ceilings)
            if best_rank[index] > upper:
                raise RuntimeError("Verified backfill exceeds Leximin upper bound")
            if best_rank[index] == upper:
                model.add(goal == upper)
                info["layers"].append(
                    {
                        "name": name,
                        "status": "OPTIMAL",
                        "byBound": True,
                        "value": upper,
                        "elapsedSeconds": clock() - start,
                    }
                )
                continue
            model.add(goal <= upper)
        model.maximize(goal)
        solver.parameters.max_time_in_seconds = deadline - start
        status = solver.solve(model)
        entry = {
            "name": name,
            "status": solver.status_name(status),
            "elapsedSeconds": clock() - start,
        }
        info["layers"].append(entry)
        if status == cp_model.UNKNOWN:
            break
        if status not in (cp_model.OPTIMAL, cp_model.FEASIBLE):
            raise RuntimeError(f"Invalid joint solution: {entry}")
        selected = selected_input(mi, encoded.rests, solver)
        actual, virtual = _extract_assignments(
            solver, encoded.built.actual_variables, encoded.built.virtual_variables
        )
        metrics, score, sat = _validate_and_score(
            selected,
            {s: p.rest_dates for s, p in selected.rest_plans.items()},
            mi.policy["dailyRules"]["maxShifts"],
            compute_weekly_targets(selected),
            actual,
            virtual,
            name,
            ac_priority=encoded.ac_priority,
        )
        if score != inc.score or sat != inc.sat_pairs:
            raise RuntimeError("Normal objective changed in joint search")
        candidate = tuple(
            a for group, v in patterns.items() if solver.value(v) for a in group
        )
        candidate_rank = rank(candidate)
        if candidate_rank > best_rank:
            inc.selected, inc.actual, inc.virtual, inc.metrics = (
                selected,
                actual,
                virtual,
                metrics,
            )
            best, best_rank = candidate, candidate_rank
        entry["value"] = solver.value(goal)
        if status != cp_model.OPTIMAL:
            break
        if best_rank[index] != entry["value"]:
            raise RuntimeError(f"Backfill rank disagrees with proven {name}")
        model.add(goal == entry["value"])
        model.clear_hints()
        for variables in (
            encoded.built.actual_variables,
            encoded.built.virtual_variables,
            encoded.rests,
            patterns,
        ):
            for v in variables.values():
                model.add_hint(v, solver.value(v))
    else:
        info["status"] = "OPTIMAL"
    info["selectedTotalMinutes"] = sum(paid[a.shift_id] for a in best)
    info["selectedValues"] = list(best_rank)
    return best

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

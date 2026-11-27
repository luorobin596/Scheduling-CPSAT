from calendar import monthrange
from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from typing import Literal
from uuid import UUID

from .contracts import Configuration, Fixed, LeaveDay

VirtualReason = Literal["OUT_OF_MONTH_BOUNDARY", "SPECIAL_CLOSURE_SHORT_WEEK"]


@dataclass(frozen=True)
class VirtualDayTemplate:
    reason: VirtualReason
    open_shifts: frozenset[UUID]
    available: dict[UUID, frozenset[UUID]]
    fixed: tuple[Fixed, ...]


@dataclass(frozen=True)
class Day:
    date: date
    weekday: int
    in_month: bool
    special_closed: bool
    open_shifts: frozenset[UUID]
    available: dict[UUID, frozenset[UUID]]
    off: dict[UUID, frozenset[UUID]]
    required: dict[UUID, frozenset[UUID]]
    fixed: tuple[Fixed, ...]
    week_index: int = 0
    raw_requests: dict[UUID, LeaveDay] = field(default_factory=dict)
    virtual_weekly: VirtualDayTemplate | None = None

    @property
    def counts_for_month_metrics(self) -> bool:
        return self.in_month and bool(self.open_shifts)

    @property
    def weekly_pattern_open_shifts(self) -> frozenset[UUID]:
        if self.virtual_weekly is not None:
            return self.virtual_weekly.open_shifts
        return self.open_shifts

    @property
    def weekly_pattern_available(self) -> dict[UUID, frozenset[UUID]]:
        if self.virtual_weekly is not None:
            return self.virtual_weekly.available
        return self.available

    @property
    def weekly_pattern_fixed(self) -> tuple[Fixed, ...]:
        if self.virtual_weekly is not None:
            return self.virtual_weekly.fixed
        return self.fixed


class RequestConflict(ValueError):
    def __init__(self, staff_id, day, shift):
        self.details = {
            "path": "configuration.requests",
            "staffId": str(staff_id),
            "date": day.isoformat(),
            "shiftId": str(shift),
            "ruleId": "CPF-REQ-002",
            "message": "指定上班與常態時段衝突",
        }
        super().__init__(f"{staff_id} {day} {shift}: 指定上班與常態時段衝突")


def _regular_template(
    weekday: int,
    regular_open: frozenset[UUID],
    staff_ids: list[UUID],
    regular: dict[tuple[UUID, int], frozenset[UUID]],
    fixed_assignments: list[Fixed],
) -> tuple[dict[UUID, frozenset[UUID]], tuple[Fixed, ...]]:
    available = {person: regular.get((person, weekday), frozenset()) & regular_open for person in staff_ids}
    fixed = tuple(f for f in fixed_assignments if f.weekday == weekday and f.shift_id in regular_open)
    return available, fixed


def expand(config: Configuration) -> list[Day]:
    first = date.fromisoformat(config.period.month + "-01")
    last = first.replace(day=monthrange(first.year, first.month)[1])
    start = first - timedelta(days=(first.weekday() + 1) % 7)
    end = last + timedelta(days=(5 - last.weekday()) % 7)

    weekly = {w.weekday: frozenset(w.shift_ids) for w in config.calendar.weekly_open}
    staff_ids = [s.staff_id for s in config.staff]
    regular = {(s.staff_id, w.weekday): frozenset(w.shift_ids) for s in config.staff for w in s.available_weekly}
    requests = {(r.staff_id, d.date): d for r in config.requests for d in r.days}
    closed_dates = frozenset(config.period.closed_dates)

    days: list[Day] = []
    for offset in range((end - start).days + 1):
        day = start + timedelta(days=offset)
        weekday = (day.weekday() + 1) % 7
        week_index = offset // 7
        in_month = first <= day <= last
        closed = in_month and (day in closed_dates)
        regular_opened = weekly.get(weekday, frozenset())
        opened = frozenset() if closed else regular_opened

        available, fixed = _regular_template(weekday, opened, staff_ids, regular, config.fixed_assignments)
        off: dict[UUID, frozenset[UUID]] = {}
        required: dict[UUID, frozenset[UUID]] = {}
        raw_requests: dict[UUID, LeaveDay] = {}

        if in_month and opened:
            for person in staff_ids:
                leave = requests.get((person, day))
                if leave is None:
                    continue
                raw_requests[person] = leave
                off[person] = opened if leave.kind == "FULL_OFF" else frozenset(leave.off_shift_ids)
                if leave.kind == "PARTIAL_OFF":
                    required[person] = opened - off[person]
                    conflict = required[person] - available[person]
                    if conflict:
                        raise RequestConflict(person, day, min(conflict))

        virtual_weekly = (
            VirtualDayTemplate("OUT_OF_MONTH_BOUNDARY", opened, available, fixed)
            if (not in_month and opened)
            else None
        )
        days.append(
            Day(
                date=day,
                weekday=weekday,
                in_month=in_month,
                special_closed=closed,
                open_shifts=opened,
                available=available,
                off=off,
                required=required,
                fixed=fixed,
                week_index=week_index,
                raw_requests=raw_requests,
                virtual_weekly=virtual_weekly,
            )
        )

    # CPF-REQ-016: When special closures reduce a week's actually open applicable weekdays
    # below the active mode's weekly target total, virtually expand those special-closed
    # applicable weekdays from the regular weekly template for weekly pattern calculation only.
    cp = config.comfort_policy
    applicable = frozenset(cp.applicable_weekdays)
    weekly_target_total = cp.ac_target + cp.other_late_target + cp.early_target

    for week_start in range(0, len(days), 7):
        week_slice = days[week_start : week_start + 7]
        actual_open_applicable = sum(1 for d in week_slice if d.weekday in applicable and d.open_shifts)
        if actual_open_applicable >= weekly_target_total:
            continue
        for idx in range(week_start, week_start + len(week_slice)):
            d = days[idx]
            if not (d.in_month and d.special_closed and d.weekday in applicable):
                continue
            regular_opened = weekly.get(d.weekday, frozenset())
            if not regular_opened:
                continue
            v_avail, v_fixed = _regular_template(d.weekday, regular_opened, staff_ids, regular, config.fixed_assignments)
            days[idx] = replace(
                d,
                virtual_weekly=VirtualDayTemplate(
                    reason="SPECIAL_CLOSURE_SHORT_WEEK",
                    open_shifts=regular_opened,
                    available=v_avail,
                    fixed=v_fixed,
                ),
            )

    return days

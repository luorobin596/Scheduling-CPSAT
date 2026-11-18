from calendar import monthrange
from dataclasses import dataclass
from datetime import date, timedelta
from uuid import UUID

from .contracts import Configuration, Fixed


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


class RequestConflict(ValueError):
    def __init__(self, staff_id, day, shift):
        self.details = {"path":"configuration.requests", "staffId":str(staff_id), "date":day.isoformat(),
                        "shiftId":str(shift), "ruleId":"CPF-REQ-002", "message":"指定上班與常態時段衝突"}
        super().__init__(f"{staff_id} {day} {shift}: 指定上班與常態時段衝突")


def expand(config: Configuration) -> list[Day]:
    first = date.fromisoformat(config.period.month + "-01")
    last = first.replace(day=monthrange(first.year, first.month)[1])
    start = first - timedelta(days=(first.weekday()+1)%7)
    end = last + timedelta(days=(5-last.weekday())%7)
    weekly = {w.weekday:frozenset(w.shift_ids) for w in config.calendar.weekly_open}
    regular = {(s.staff_id,w.weekday):frozenset(w.shift_ids) for s in config.staff for w in s.available_weekly}
    requests = {(r.staff_id,d.date):d for r in config.requests for d in r.days}
    days = []
    for offset in range((end-start).days+1):
        day = start + timedelta(days=offset)
        weekday = (day.weekday()+1)%7
        closed = day in config.period.closed_dates
        opened = frozenset() if closed else weekly.get(weekday,frozenset())
        available, off, required = {}, {}, {}
        for s in config.staff:
            person = s.staff_id
            available[person] = regular.get((person,weekday),frozenset()) & opened
            leave = requests.get((person,day))
            if opened and leave:
                off[person] = opened if leave.kind=="FULL_OFF" else frozenset(leave.off_shift_ids)
                if leave.kind=="PARTIAL_OFF":
                    required[person] = opened - off[person]
                    conflict = required[person] - available[person]
                    if conflict:
                        raise RequestConflict(person,day,min(conflict))
        fixed = tuple(f for f in config.fixed_assignments if f.weekday==weekday and f.shift_id in opened)
        days.append(Day(day,weekday,first<=day<=last,closed,opened,available,off,required,fixed))
    return days

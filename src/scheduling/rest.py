from dataclasses import dataclass
from datetime import date
from random import Random
from uuid import UUID

from .calendar import Day
from .contracts import Configuration


@dataclass(frozen=True)
class RestPlan:
    allowance_minutes: int
    personal_minutes: int
    shortfall_minutes: int
    remainder_minutes: int
    rest_dates: tuple[date, ...]
    capacity_minutes: int


def rest_plan(config: Configuration, days: list[Day], seed: int, occupied: set[tuple[UUID,date]],
              day_minutes=480, half_minutes=240):
    """Choose one reproducible pre-rest attempt. occupied includes resolved substitutes."""
    month = [d for d in days if d.in_month]
    weekend = sum(d.weekday in (0,6) for d in month)
    regular_closures = sum(d.weekday in config.calendar.closed_weekdays for d in month)
    if regular_closures > weekend:
        raise ValueError("UNSUPPORTED_CALENDAR_POLICY")
    allowance = (weekend-regular_closures)*day_minutes
    rng = Random(seed)
    plans = {}
    for s in sorted(config.staff,key=lambda row:row.staff_id):
        if s.employment_type != "FT":
            continue
        person = s.staff_id
        available = [d for d in month if d.available[person]]
        personal = 0
        candidates = []
        for d in available:
            if person in d.off:
                required = d.required.get(person,())
                if not required:
                    personal += day_minutes
                elif len(required)==1:
                    personal += half_minutes
            elif (person,d.date) not in occupied and not any(f.staff_id==person for f in d.fixed):
                candidates.append(d.date)
        shortfall = max(0, allowance-personal)
        whole_days,remainder = divmod(shortfall,day_minutes)
        chosen = tuple(sorted(rng.sample(candidates,min(len(candidates),whole_days))))
        capacity = (len(available)-len(chosen))*day_minutes-personal
        plans[person] = RestPlan(allowance,personal,shortfall,remainder,chosen,capacity)
    return plans

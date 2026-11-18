from copy import deepcopy
from datetime import date
from uuid import UUID

from scheduling.calendar import expand
from scheduling.contracts import Configuration
from scheduling.rest import rest_plan
from tests.conftest import uid


def test_unavailable_weekday_zero_only_for_that_person(artificial):
    # July 2026 has eight weekend days; no fixed closures. All weekdays
    # open. A closure adds leave independently of the weekend allowance.
    artificial["period"]={"month":"2026-07","closedDates":["2026-07-15"]}
    week=[{"weekday":d,"shiftIds":[uid(1)]} for d in range(7)]
    artificial["calendar"]["weeklyOpen"]=week
    artificial["staff"][0]["availableWeekly"]=deepcopy(week)
    other=deepcopy(artificial["staff"][0])
    other.update(staffId=uid(5),name="人工乙",availableWeekly=[w for w in week if w["weekday"]!=2])
    artificial["staff"].append(other)
    c=Configuration.model_validate(artificial)
    occupied={(UUID(uid(4)),date(2026,7,1))}
    result=rest_plan(c,expand(c),42,occupied)
    first,second=(result[UUID(uid(i))] for i in (4,5))
    assert first.capacity_minutes==(30-8)*480
    assert second.capacity_minutes==(30-4-8)*480
    assert len(second.rest_dates)==8
    assert all(d.weekday()!=1 for d in second.rest_dates)
    assert date(2026,7,1) not in first.rest_dates
    assert result==rest_plan(c,expand(c),42,occupied)


def test_twelve_hours_short_uses_one_whole_day(artificial):
    # Feb 2026 has eight weekend days. Four fixed Sundays leave four
    # free days (32h); two requested full days plus one half use 20h.
    artificial["period"]={"month":"2026-02","closedDates":[]}
    week=[{"weekday":d,"shiftIds":[uid(1),uid(6)]} for d in range(1,7)]
    artificial["shifts"].append({**artificial["shifts"][0],"shiftId":uid(6),"paidMinutes":180})
    artificial["calendar"].update(closedWeekdays=[0],weeklyOpen=week)
    artificial["staff"][0]["availableWeekly"]=deepcopy(week)
    artificial["requests"]=[{"staffId":uid(4),"submissionState":"SUBMITTED","days":[
        {"date":"2026-02-02","kind":"FULL_OFF","offShiftIds":[]},
        {"date":"2026-02-03","kind":"FULL_OFF","offShiftIds":[]},
        {"date":"2026-02-04","kind":"PARTIAL_OFF","offShiftIds":[uid(1)]}]}]
    c=Configuration.model_validate(artificial)
    p=rest_plan(c,expand(c),42,set())[UUID(uid(4))]
    assert (p.allowance_minutes,p.personal_minutes,p.shortfall_minutes,p.remainder_minutes)==(1920,1200,720,240)
    assert len(p.rest_dates)==1 and p.rest_dates[0].day not in (2,3,4)
    assert p.capacity_minutes==24*480-1200-480

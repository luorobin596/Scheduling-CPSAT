from copy import deepcopy
from datetime import date

import pytest

from scheduling.calendar import expand
from scheduling.contracts import Configuration

from tests.conftest import uid


def test_complete_weeks_and_explicit_rest_only_in_month(artificial):
    artificial["period"] = {"month":"2027-03","closedDates":["2027-03-08"]}
    artificial["calendar"]["weeklyOpen"] = [{"weekday":1,"shiftIds":[uid(1),uid(6),uid(7)]}]
    artificial["shifts"] += [{**artificial["shifts"][0],"shiftId":uid(i)} for i in (6,7)]
    artificial["staff"][0]["availableWeekly"] = deepcopy(artificial["calendar"]["weeklyOpen"])
    artificial["requests"]=[{"staffId":uid(4),"submissionState":"SUBMITTED","days":[
        {"date":"2027-03-01","kind":"PARTIAL_OFF","offShiftIds":[uid(1),uid(6)]}]}]
    days = expand(Configuration.model_validate(artificial))
    assert days[0].date == date(2027,2,28) and not days[0].in_month
    assert days[-1].date == date(2027,4,3) and not days[-1].in_month
    monday=days[1]
    assert {str(s) for s in monday.required[next(iter(monday.required))]} == {uid(7)}
    assert len(monday.off) == 1
    assert days[8].special_closed and not days[8].open_shifts
    assert not days[15].required


def test_reject_conflict_identifies_required_shift(artificial):
    artificial["shifts"].append({**artificial["shifts"][0],"shiftId":uid(6)})
    artificial["calendar"]["weeklyOpen"]=[{"weekday":1,"shiftIds":[uid(1),uid(6)]}]
    artificial["requests"]=[{"staffId":uid(4),"submissionState":"SUBMITTED","days":[
        {"date":"2026-11-02","kind":"PARTIAL_OFF","offShiftIds":[uid(1)]}]}]
    with pytest.raises(ValueError,match=uid(6)):
        expand(Configuration.model_validate(artificial))

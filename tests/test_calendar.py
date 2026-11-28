from copy import deepcopy
from datetime import date
from uuid import UUID

import pytest

from scheduling.calendar import RequestConflict, expand
from scheduling.contracts import Configuration

from tests.conftest import make_month_config, uid


def test_complete_weeks_and_explicit_rest_only_in_month(artificial):
    artificial["period"] = {"month": "2027-03", "closedDates": ["2027-03-08"]}
    artificial["calendar"]["weeklyOpen"] = [{"weekday": 1, "shiftIds": [uid(1), uid(6), uid(7)]}]
    artificial["shifts"] += [{**artificial["shifts"][0], "shiftId": uid(i)} for i in (6, 7)]
    artificial["staff"][0]["availableWeekly"] = deepcopy(artificial["calendar"]["weeklyOpen"])
    artificial["requests"] = [{"staffId": uid(4), "submissionState": "SUBMITTED", "days": [
        {"date": "2027-03-01", "kind": "PARTIAL_OFF", "offShiftIds": [uid(1), uid(6)]}]}]
    days = expand(Configuration.model_validate(artificial))
    assert days[0].date == date(2027, 2, 28) and not days[0].in_month
    assert days[-1].date == date(2027, 4, 3) and not days[-1].in_month
    monday = days[1]
    assert {str(s) for s in monday.required[next(iter(monday.required))]} == {uid(7)}
    assert len(monday.off) == 1
    assert days[8].special_closed and not days[8].open_shifts
    assert not days[15].required


def test_month_end_special_closure_and_next_month_fixed_in_same_week(artificial):
    # CPF-REQ-016 / CPF-REQ-017: 2027-03 ends on Wed 2027-03-31 (special closed).
    # Weekly target is 3 late + 2 early = 5 across Mon-Fri; Thu A has a fixed role.
    # In week 2027-03-28..2027-04-03, actual open applicable weekdays = 4 (< 5),
    # so 2027-03-31 is closed in-month yet virtually expanded for weekly pattern,
    # and 2027-04-01 carries Thu fixed template as an out-of-month boundary day.
    cfg = make_month_config(
        artificial,
        month="2027-03",
        open_weekdays=[1, 2, 3, 4, 5],
        applicable_weekdays=[1, 2, 3, 4, 5],
        closed_dates=["2027-03-31"],
    )
    cfg["fixedAssignments"] = [
        {
            "templateId": uid(90),
            "weekday": 4,
            "shiftId": uid(1),
            "roleId": uid(3),
            "staffId": uid(4),
            "allowSubstitution": True,
        }
    ]
    days = expand(Configuration.model_validate(cfg))
    by_date = {d.date: d for d in days}

    in_month = [d for d in days if d.in_month]
    out_of_month = [d for d in days if not d.in_month]
    assert len(in_month) == 31
    assert [d.date for d in out_of_month] == [
        date(2027, 2, 28),
        date(2027, 4, 1),
        date(2027, 4, 2),
        date(2027, 4, 3),
    ]
    assert all(d.week_index == idx // 7 for idx, d in enumerate(days))

    all_three = frozenset({UUID(uid(1)), UUID(uid(6)), UUID(uid(7))})
    p1 = UUID(uid(4))

    # Normal open day delegates weekly_pattern_* properties to actual fields.
    mar30 = by_date[date(2027, 3, 30)]
    assert mar30.virtual_weekly is None
    assert mar30.weekly_pattern_open_shifts == mar30.open_shifts == all_three
    assert mar30.weekly_pattern_available == mar30.available
    assert mar30.weekly_pattern_fixed == mar30.fixed == ()

    # Special-closed Wed 3/31 stays closed in actual fields, exposes regular template via weekly_pattern_*.
    mar31 = by_date[date(2027, 3, 31)]
    assert mar31.in_month is True
    assert mar31.special_closed is True
    assert mar31.open_shifts == frozenset()
    assert mar31.counts_for_month_metrics is False
    assert mar31.virtual_weekly is not None
    assert mar31.virtual_weekly.reason == "SPECIAL_CLOSURE_SHORT_WEEK"
    assert mar31.weekly_pattern_open_shifts == all_three
    assert mar31.weekly_pattern_available[p1] == all_three
    assert mar31.weekly_pattern_fixed == ()

    # Out-of-month Thu 4/1 carries Thu fixed template in both fixed and weekly_pattern_fixed.
    apr01 = by_date[date(2027, 4, 1)]
    assert apr01.in_month is False
    assert apr01.special_closed is False
    assert apr01.counts_for_month_metrics is False
    assert apr01.virtual_weekly is not None
    assert apr01.virtual_weekly.reason == "OUT_OF_MONTH_BOUNDARY"
    assert len(apr01.fixed) == 1 and apr01.fixed[0].template_id == UUID(uid(90))
    assert apr01.weekly_pattern_fixed == apr01.fixed
    assert mar31.week_index == apr01.week_index == 4


def test_month_starting_on_friday_pads_previous_sunday_to_thursday(artificial):
    # CPF-AC-016: 2027-01-01 is Friday -> pad 2026-12-27 (Sun) .. 2026-12-31 (Thu).
    cfg = make_month_config(
        artificial,
        month="2027-01",
        open_weekdays=[1, 2, 3, 4, 5],
        applicable_weekdays=[1, 2, 3, 4, 5],
    )
    days = expand(Configuration.model_validate(cfg))
    assert days[0].date == date(2026, 12, 27)
    padded_prefix = [d for d in days if d.date < date(2027, 1, 1)]
    assert [d.date for d in padded_prefix] == [
        date(2026, 12, 27),
        date(2026, 12, 28),
        date(2026, 12, 29),
        date(2026, 12, 30),
        date(2026, 12, 31),
    ]
    assert all(not d.in_month and not d.counts_for_month_metrics for d in padded_prefix)
    # Mon-Thu padded days carry OUT_OF_MONTH_BOUNDARY virtual template; Sun is regular closed.
    assert padded_prefix[0].virtual_weekly is None
    assert all(d.virtual_weekly is not None and d.virtual_weekly.reason == "OUT_OF_MONTH_BOUNDARY"
               for d in padded_prefix[1:])


def test_mid_month_special_closure_triggers_virtual_expansion_only_when_below_target_total(artificial):
    # Trigger case: Mon-Fri open (5 days), target total = 5, Wed 2027-03-17 closed -> 4 < 5 -> virtualized.
    trigger_cfg = make_month_config(
        artificial,
        month="2027-03",
        open_weekdays=[1, 2, 3, 4, 5],
        applicable_weekdays=[1, 2, 3, 4, 5],
        closed_dates=["2027-03-17"],
    )
    trigger_cfg["fixedAssignments"] = [
        {
            "templateId": uid(91),
            "weekday": 3,
            "shiftId": uid(1),
            "roleId": uid(3),
            "staffId": uid(4),
            "allowSubstitution": False,
        }
    ]
    trigger_days = {d.date: d for d in expand(Configuration.model_validate(trigger_cfg))}
    wed = trigger_days[date(2027, 3, 17)]
    assert wed.special_closed is True
    assert wed.open_shifts == frozenset()
    assert wed.fixed == ()
    assert wed.counts_for_month_metrics is False
    assert wed.virtual_weekly is not None
    assert wed.virtual_weekly.reason == "SPECIAL_CLOSURE_SHORT_WEEK"
    assert len(wed.weekly_pattern_fixed) == 1 and wed.weekly_pattern_fixed[0].template_id == UUID(uid(91))

    # Control case: Mon-Sat open (6 applicable days), target total = 5, Wed 2027-03-17 closed -> 5 >= 5 -> NOT virtualized.
    control_cfg = make_month_config(
        artificial,
        month="2027-03",
        open_weekdays=[1, 2, 3, 4, 5, 6],
        applicable_weekdays=[1, 2, 3, 4, 5, 6],
        closed_dates=["2027-03-17"],
    )
    control_days = {d.date: d for d in expand(Configuration.model_validate(control_cfg))}
    wed_control = control_days[date(2027, 3, 17)]
    assert wed_control.special_closed is True
    assert wed_control.open_shifts == frozenset()
    assert wed_control.virtual_weekly is None
    assert wed_control.weekly_pattern_open_shifts == frozenset()


def test_special_closure_on_non_applicable_weekday_never_virtualizes(artificial):
    # Mon-Sat open, applicable = Mon-Fri only (target = 5).
    # Both Wed 3/17 (applicable -> 4 < 5) and Sat 3/20 (non-applicable) are closed.
    # Only Wed 3/17 virtualizes; Sat 3/20 must NOT virtualize even though the week is short.
    cfg = make_month_config(
        artificial,
        month="2027-03",
        open_weekdays=[1, 2, 3, 4, 5, 6],
        applicable_weekdays=[1, 2, 3, 4, 5],
        closed_dates=["2027-03-17", "2027-03-20"],
    )
    days = {d.date: d for d in expand(Configuration.model_validate(cfg))}
    assert days[date(2027, 3, 17)].virtual_weekly is not None
    assert days[date(2027, 3, 20)].special_closed is True
    assert days[date(2027, 3, 20)].virtual_weekly is None


def test_four_request_forms_trace_sources_and_personal_leave_does_not_virtualize(artificial):
    # CPF-REQ-011 / API-REQ-010: ABC open -> off AB => required C; off A => required BC;
    # FULL_OFF => no required & all shifts off; cleared => no off & no required.
    # Personal leave reducing a person's available days below 5 must NOT trigger virtual_weekly.
    cfg = make_month_config(
        artificial,
        month="2027-03",
        open_weekdays=[1, 2, 3, 4, 5],
        applicable_weekdays=[1, 2, 3, 4, 5],
    )
    p1 = UUID(uid(4))
    s1, s2, s3 = UUID(uid(1)), UUID(uid(6)), UUID(uid(7))
    cfg["requests"] = [
        {
            "staffId": uid(4),
            "submissionState": "SUBMITTED",
            "days": [
                {"date": "2027-03-08", "kind": "PARTIAL_OFF", "offShiftIds": [uid(1), uid(6)]},
                {"date": "2027-03-09", "kind": "PARTIAL_OFF", "offShiftIds": [uid(1)]},
                {"date": "2027-03-10", "kind": "FULL_OFF", "offShiftIds": []},
            ],
        }
    ]
    days = {d.date: d for d in expand(Configuration.model_validate(cfg))}

    mon = days[date(2027, 3, 8)]
    assert mon.off[p1] == frozenset({s1, s2})
    assert mon.required[p1] == frozenset({s3})
    assert mon.raw_requests[p1].kind == "PARTIAL_OFF"
    assert mon.virtual_weekly is None

    tue = days[date(2027, 3, 9)]
    assert tue.off[p1] == frozenset({s1})
    assert tue.required[p1] == frozenset({s2, s3})
    assert tue.raw_requests[p1].kind == "PARTIAL_OFF"
    assert tue.virtual_weekly is None

    wed = days[date(2027, 3, 10)]
    assert wed.off[p1] == frozenset({s1, s2, s3})
    assert p1 not in wed.required
    assert wed.raw_requests[p1].kind == "FULL_OFF"
    assert wed.virtual_weekly is None

    thu = days[date(2027, 3, 11)]
    assert p1 not in thu.off and p1 not in thu.required and p1 not in thu.raw_requests
    assert thu.virtual_weekly is None


def test_reject_conflict_identifies_required_shift(artificial):
    artificial["shifts"].append({**artificial["shifts"][0], "shiftId": uid(6)})
    artificial["calendar"]["weeklyOpen"] = [{"weekday": 1, "shiftIds": [uid(1), uid(6)]}]
    artificial["requests"] = [{"staffId": uid(4), "submissionState": "SUBMITTED", "days": [
        {"date": "2026-11-02", "kind": "PARTIAL_OFF", "offShiftIds": [uid(1)]}]}]
    with pytest.raises(RequestConflict, match=uid(6)) as exc_info:
        expand(Configuration.model_validate(artificial))
    assert exc_info.value.details["staffId"] == uid(4)
    assert exc_info.value.details["date"] == "2026-11-02"
    assert exc_info.value.details["shiftId"] == uid(6)
    assert exc_info.value.details["ruleId"] == "CPF-REQ-002"

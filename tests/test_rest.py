from copy import deepcopy
from datetime import date
from uuid import UUID

import pytest

from scheduling.calendar import expand
from scheduling.contracts import Configuration
from scheduling.policy import effective_policy
from scheduling.rest import build_month_input, rest_plan
from tests.conftest import make_month_config, uid


def test_unavailable_weekday_zero_only_for_that_person(artificial):
    # July 2026 has eight weekend days; no fixed closures. All weekdays
    # open. A closure adds leave independently of the weekend allowance.
    artificial["period"] = {"month": "2026-07", "closedDates": ["2026-07-15"]}
    week = [{"weekday": d, "shiftIds": [uid(1)]} for d in range(7)]
    artificial["calendar"]["weeklyOpen"] = week
    artificial["staff"][0]["availableWeekly"] = deepcopy(week)
    other = deepcopy(artificial["staff"][0])
    other.update(staffId=uid(5), name="人工乙", availableWeekly=[w for w in week if w["weekday"] != 2])
    artificial["staff"].append(other)
    c = Configuration.model_validate(artificial)
    occupied = {(UUID(uid(4)), date(2026, 7, 1))}
    result = rest_plan(c, expand(c), 42, occupied)
    first, second = (result[UUID(uid(i))] for i in (4, 5))
    assert first.capacity_minutes == (30 - 8) * 480
    assert second.capacity_minutes == (30 - 4 - 8) * 480
    assert len(second.rest_dates) == 8
    assert all(d.weekday() != 1 for d in second.rest_dates)
    assert date(2026, 7, 1) not in first.rest_dates
    assert result == rest_plan(c, expand(c), 42, occupied)


def test_twelve_hours_short_uses_one_whole_day(artificial):
    # Feb 2026 has eight weekend days. Four fixed Sundays leave four
    # free days (32h); two requested full days plus one half use 20h.
    artificial["period"] = {"month": "2026-02", "closedDates": []}
    week = [{"weekday": d, "shiftIds": [uid(1), uid(6)]} for d in range(1, 7)]
    artificial["shifts"].append({**artificial["shifts"][0], "shiftId": uid(6), "paidMinutes": 180})
    artificial["calendar"].update(closedWeekdays=[0], weeklyOpen=week)
    artificial["staff"][0]["availableWeekly"] = deepcopy(week)
    artificial["requests"] = [{"staffId": uid(4), "submissionState": "SUBMITTED", "days": [
        {"date": "2026-02-02", "kind": "FULL_OFF", "offShiftIds": []},
        {"date": "2026-02-03", "kind": "FULL_OFF", "offShiftIds": []},
        {"date": "2026-02-04", "kind": "PARTIAL_OFF", "offShiftIds": [uid(1)]}]}]
    c = Configuration.model_validate(artificial)
    p = rest_plan(c, expand(c), 42, set())[UUID(uid(4))]
    assert (p.allowance_minutes, p.personal_minutes, p.shortfall_minutes, p.remainder_minutes) == (1920, 1200, 720, 240)
    assert len(p.rest_dates) == 1 and p.rest_dates[0].day not in (2, 3, 4)
    assert p.assigned_rest_minutes == 480
    assert p.capacity_minutes == 24 * 480 - 1200 - 480


def test_three_hour_shifts_keep_eight_four_zero_institutional_deductions(artificial):
    # CPF-REQ-001: 3h shifts (180m) still use 8h / 4h / 0h institutional deductions
    # for FULL_OFF, 1-required PARTIAL_OFF, and 2-required PARTIAL_OFF.
    cfg = make_month_config(
        artificial,
        month="2026-02",
        open_weekdays=[1, 2, 3, 4, 5, 6],
        applicable_weekdays=[1, 2, 3, 4, 5],
        paid_minutes=180,
    )
    cfg["requests"] = [
        {
            "staffId": uid(4),
            "submissionState": "SUBMITTED",
            "days": [
                {"date": "2026-02-02", "kind": "FULL_OFF", "offShiftIds": []},
                {"date": "2026-02-03", "kind": "PARTIAL_OFF", "offShiftIds": [uid(1), uid(6)]},
                {"date": "2026-02-04", "kind": "PARTIAL_OFF", "offShiftIds": [uid(1)]},
            ],
        }
    ]
    c = Configuration.model_validate(cfg)
    p = rest_plan(c, expand(c), 7, set())[UUID(uid(4))]
    # 8h + 4h + 0h = 12h (720m), NOT 6h + 3h + 0h (540m).
    assert p.personal_minutes == 720
    # Feb 2026 Mon-Sat = 24 days; allowance = 4*480 = 1920; shortfall = 1200 -> 2 whole days (960), rem 240.
    assert (p.shortfall_minutes, p.whole_days_needed, p.assigned_rest_minutes, p.remainder_minutes) == (1200, 2, 960, 240)
    assert len(p.rest_dates) == 2
    assert p.capacity_minutes == 24 * 480 - 720 - 2 * 480


def test_virtual_special_closure_and_boundary_excluded_from_capacity_and_zero_capacity_kept(artificial):
    # CPF-REQ-012 / CPF-REQ-016 / CPF-REQ-017 / CPF-REQ-021:
    # 2027-03 has 8 weekend days (4 Sun closed, 4 Sat open -> allowance = 4*480 = 1920m).
    # Mon-Sat has 27 days in March 2027; 2027-03-31 (Wed) is special closed (triggers virtual_weekly
    # because Mon-Fri open applicable count in 3/28..4/3 is 4 < 5), leaving 26 actual open days.
    # Neither 2027-03-31 nor 2027-04-01..03 may contribute to March capacity or pre-rest candidates.
    cfg = make_month_config(
        artificial,
        month="2027-03",
        open_weekdays=[1, 2, 3, 4, 5, 6],
        applicable_weekdays=[1, 2, 3, 4, 5],
        closed_dates=["2027-03-31"],
    )
    zero_ft = deepcopy(cfg["staff"][0])
    zero_ft.update(staffId=uid(5), name="人工零容量", availableWeekly=[])
    pt_staff = deepcopy(cfg["staff"][0])
    pt_staff.update(staffId=uid(8), name="人工兼職", employmentType="PT")
    cfg["staff"].extend([zero_ft, pt_staff])

    month_input = build_month_input(cfg, seed=11)
    assert [d.date for d in month_input.out_of_month_days] == [
        date(2027, 2, 28),
        date(2027, 4, 1),
        date(2027, 4, 2),
        date(2027, 4, 3),
    ]
    assert {d.date for d in month_input.virtual_weekly_days} == {
        date(2027, 3, 31),
        date(2027, 4, 1),
        date(2027, 4, 2),
        date(2027, 4, 3),
    }
    assert (month_input.weekend_day_count, month_input.regular_closure_day_count) == (8, 4)

    regular_plan = month_input.rest_plans[UUID(uid(4))]
    assert regular_plan.available_day_count == 26
    assert regular_plan.allowance_minutes == 4 * 480
    assert regular_plan.personal_minutes == 0
    assert len(regular_plan.rest_dates) == 4
    assert regular_plan.assigned_rest_minutes == 4 * 480
    assert regular_plan.capacity_minutes == (26 - 4) * 480
    assert date(2027, 3, 31) not in regular_plan.candidate_dates
    assert date(2027, 3, 31) not in regular_plan.rest_dates
    assert "SPECIAL_CLOSED" in regular_plan.excluded_dates[date(2027, 3, 31)]
    assert all(d.month == 3 for d in regular_plan.candidate_dates)
    assert all(d.month == 3 for d in regular_plan.rest_dates)

    zero_plan = month_input.rest_plans[UUID(uid(5))]
    assert zero_plan.available_day_count == 0
    assert zero_plan.capacity_minutes == 0
    assert zero_plan.assigned_rest_minutes == 0
    assert zero_plan.candidate_dates == ()
    assert zero_plan.rest_dates == ()

    assert UUID(uid(8)) not in month_input.rest_plans


def test_four_shortfall_levels_and_excess_personal_leave(artificial):
    # CPF-REQ-022: Feb 2026 allowance = 32h (1920m).
    # Shortfalls of 4h, 8h, 12h, 16h -> 0, 1, 1, 2 whole days & 4h, 0h, 4h, 0h remainders;
    # Excess leave (40h > 32h) -> 0 shortfall, 0 pre-rest, full 40h still deducted from capacity.
    cfg = make_month_config(
        artificial,
        month="2026-02",
        open_weekdays=[1, 2, 3, 4, 5, 6],
        applicable_weekdays=[1, 2, 3, 4, 5],
    )
    base = cfg["staff"][0]
    cfg["staff"] = [
        {**deepcopy(base), "staffId": uid(i), "name": f"人工{i}"}
        for i in (10, 11, 12, 13, 14)
    ]
    open_feb = ["2026-02-02", "2026-02-03", "2026-02-04", "2026-02-05", "2026-02-06"]
    cfg["requests"] = [
        {
            "staffId": uid(10),
            "submissionState": "SUBMITTED",
            "days": [
                *[{"date": d, "kind": "FULL_OFF", "offShiftIds": []} for d in open_feb[:3]],
                {"date": open_feb[3], "kind": "PARTIAL_OFF", "offShiftIds": [uid(1), uid(6)]},
            ],
        },
        {
            "staffId": uid(11),
            "submissionState": "SUBMITTED",
            "days": [{"date": d, "kind": "FULL_OFF", "offShiftIds": []} for d in open_feb[:3]],
        },
        {
            "staffId": uid(12),
            "submissionState": "SUBMITTED",
            "days": [
                *[{"date": d, "kind": "FULL_OFF", "offShiftIds": []} for d in open_feb[:2]],
                {"date": open_feb[2], "kind": "PARTIAL_OFF", "offShiftIds": [uid(1), uid(6)]},
            ],
        },
        {
            "staffId": uid(13),
            "submissionState": "SUBMITTED",
            "days": [{"date": d, "kind": "FULL_OFF", "offShiftIds": []} for d in open_feb[:2]],
        },
        {
            "staffId": uid(14),
            "submissionState": "SUBMITTED",
            "days": [{"date": d, "kind": "FULL_OFF", "offShiftIds": []} for d in open_feb],
        },
    ]

    plans = build_month_input(cfg, seed=5).rest_plans
    expected = {
        uid(10): (240, 0, 240, 24 * 480 - 28 * 60),
        uid(11): (480, 1, 0, 24 * 480 - 24 * 60 - 480),
        uid(12): (720, 1, 240, 24 * 480 - 20 * 60 - 480),
        uid(13): (960, 2, 0, 24 * 480 - 16 * 60 - 960),
        uid(14): (0, 0, 0, 24 * 480 - 40 * 60),
    }
    for sid, (shortfall, days_count, remainder, cap) in expected.items():
        plan = plans[UUID(sid)]
        assert (plan.shortfall_minutes, len(plan.rest_dates), plan.remainder_minutes, plan.capacity_minutes) == (
            shortfall,
            days_count,
            remainder,
            cap,
        )


def test_candidates_exclusion_reasons_and_unsubmitted_confirmed_staff(artificial):
    # CPF-REQ-023 / CPF-REQ-028: verify explicit exclusion reasons and confirmed unsubmitted staff.
    cfg = make_month_config(
        artificial,
        month="2027-03",
        open_weekdays=[1, 2, 3, 4, 5, 6],
        applicable_weekdays=[1, 2, 3, 4, 5],
        closed_dates=["2027-03-17"],
    )
    cfg["staff"][0]["availableWeekly"] = [w for w in cfg["staff"][0]["availableWeekly"] if w["weekday"] != 6]
    s5 = {**deepcopy(cfg["staff"][0]), "staffId": uid(5), "name": "人工未填顯式",
          "availableWeekly": deepcopy(cfg["calendar"]["weeklyOpen"])}
    s9 = {**deepcopy(cfg["staff"][0]), "staffId": uid(9), "name": "人工未填省略",
          "availableWeekly": deepcopy(cfg["calendar"]["weeklyOpen"])}
    cfg["staff"].extend([s5, s9])
    cfg["fixedAssignments"] = [
        {
            "templateId": uid(92),
            "weekday": 2,
            "shiftId": uid(1),
            "roleId": uid(3),
            "staffId": uid(4),
            "allowSubstitution": True,
        }
    ]
    cfg["requests"] = [
        {
            "staffId": uid(4),
            "submissionState": "SUBMITTED",
            "days": [
                {"date": "2027-03-01", "kind": "FULL_OFF", "offShiftIds": []},
                {"date": "2027-03-03", "kind": "PARTIAL_OFF", "offShiftIds": [uid(1), uid(6)]},
            ],
        },
        {"staffId": uid(5), "submissionState": "NOT_SUBMITTED", "days": []},
    ]
    occupied = {(UUID(uid(4)), date(2027, 3, 4))}
    month_input = build_month_input(cfg, seed=1, occupied=occupied)

    p4 = month_input.rest_plans[UUID(uid(4))]
    assert p4.submission_state == "SUBMITTED"
    assert "PERSONAL_FULL_OFF" in p4.excluded_dates[date(2027, 3, 1)]
    assert "FIXED_ASSIGNMENT" in p4.excluded_dates[date(2027, 3, 2)]
    assert "PERSONAL_PARTIAL_OFF_OR_REQUIRED" in p4.excluded_dates[date(2027, 3, 3)]
    assert "OCCUPIED_SUBSTITUTE" in p4.excluded_dates[date(2027, 3, 4)]
    assert "STAFF_REGULAR_UNAVAILABLE" in p4.excluded_dates[date(2027, 3, 6)]
    assert "REGULAR_CLOSED" in p4.excluded_dates[date(2027, 3, 7)]
    assert "SPECIAL_CLOSED" in p4.excluded_dates[date(2027, 3, 17)]
    for bad_date in (
        date(2027, 3, 1),
        date(2027, 3, 2),
        date(2027, 3, 3),
        date(2027, 3, 4),
        date(2027, 3, 6),
        date(2027, 3, 7),
        date(2027, 3, 17),
    ):
        assert bad_date not in p4.candidate_dates
        assert bad_date not in p4.rest_dates

    for sid in (uid(5), uid(9)):
        unsubmitted = month_input.rest_plans[UUID(sid)]
        assert unsubmitted.submission_state == "NOT_SUBMITTED"
        assert unsubmitted.personal_minutes == 0
        assert unsubmitted.shortfall_minutes == unsubmitted.allowance_minutes
        assert len(unsubmitted.rest_dates) == unsubmitted.whole_days_needed
        assert date(2027, 3, 17) not in unsubmitted.candidate_dates


def test_unsupported_calendar_policy_when_regular_closures_exceed_weekends(artificial):
    # CPF-AC-021: Feb 2026 has 8 weekend days, but 3 closed weekdays (Sun, Wed, Sat) give 12 > 8.
    cfg = make_month_config(
        artificial,
        month="2026-02",
        open_weekdays=[1, 2, 4, 5],
        applicable_weekdays=[1, 2, 4, 5],
    )
    with pytest.raises(ValueError, match="UNSUPPORTED_CALENDAR_POLICY"):
        build_month_input(cfg, seed=0)


def test_candidate_shortage_caps_assigned_rest_days_and_capacity(artificial):
    # Feb 2026: Sun closed -> allowance = 4 days (1920m).
    # Staff is only regularly available on Mondays (4 Mondays in Feb 2026),
    # and 2 Mondays are occupied by substitute assignments -> only 2 candidates left (< 4 needed).
    cfg = make_month_config(
        artificial,
        month="2026-02",
        open_weekdays=[1, 2, 3, 4, 5, 6],
        applicable_weekdays=[1, 2, 3, 4, 5],
    )
    cfg["staff"][0]["availableWeekly"] = [w for w in cfg["staff"][0]["availableWeekly"] if w["weekday"] == 1]
    p_id = UUID(uid(4))
    occupied = {(p_id, date(2026, 2, 2)), (p_id, date(2026, 2, 9))}
    plan = build_month_input(cfg, seed=0, occupied=occupied).rest_plans[p_id]
    assert plan.available_day_count == 4
    assert plan.whole_days_needed == 4
    assert plan.candidate_dates == (date(2026, 2, 16), date(2026, 2, 23))
    assert plan.rest_dates == (date(2026, 2, 16), date(2026, 2, 23))
    assert plan.assigned_rest_minutes == 2 * 480
    assert plan.capacity_minutes == (4 - 2) * 480


def test_build_month_input_unified_entry_validation_and_reselection(artificial):
    # Task 2.3: single pure-backend entry point, policy isolation/validation, and strict selected_rests validation.
    cfg = make_month_config(
        artificial,
        month="2026-02",
        open_weekdays=[1, 2, 3, 4, 5, 6],
        applicable_weekdays=[1, 2, 3, 4, 5],
        closed_dates=["2026-02-11"],
    )
    second_ft = {**deepcopy(cfg["staff"][0]), "staffId": uid(5), "name": "人工乙"}
    pt_staff = {**deepcopy(cfg["staff"][0]), "staffId": uid(8), "name": "人工兼職", "employmentType": "PT"}
    cfg["staff"].extend([second_ft, pt_staff])

    policy = effective_policy(cfg)
    month_input = build_month_input(cfg, policy=policy, seed=3)
    # Mutating caller's nested policy dict must not mutate frozen MonthInput.policy.
    policy["dailyRules"]["capacityMinutes"] = 999
    assert month_input.policy["dailyRules"]["capacityMinutes"] == 480

    p4, p5, p8 = UUID(uid(4)), UUID(uid(5)), UUID(uid(8))
    plan4 = month_input.rest_plans[p4]
    plan5 = month_input.rest_plans[p5]
    assert month_input.policy["policyVersion"] == "comfort-v1"
    assert len(month_input.in_month_days) == 28
    assert month_input.weekly_target_total == 5
    assert plan4.available_day_count == 23
    assert len(plan4.rest_dates) == 4
    assert plan4.capacity_minutes == (23 - 4) * 480

    # Partial explicit valid reselection keeps unselected staff's sampled rest_dates invariant.
    chosen_four = plan4.candidate_dates[:4]
    reselected = month_input.with_rest_selection(selected_rests={p4: chosen_four})
    assert reselected.days == month_input.days
    assert reselected.rest_plans[p4].rest_dates == chosen_four
    assert reselected.rest_plans[p4].capacity_minutes == (23 - 4) * 480
    assert reselected.rest_plans[p5].rest_dates == plan5.rest_dates

    # Strict selected_rests validation errors:
    # 1. Special-closed date
    with pytest.raises(ValueError, match="2026-02-11"):
        month_input.with_rest_selection(selected_rests={p4: (date(2026, 2, 11), *chosen_four[:3])})
    # 2. Out-of-month date
    with pytest.raises(ValueError, match="2026-03-01"):
        month_input.with_rest_selection(selected_rests={p4: (date(2026, 3, 1), *chosen_four[:3])})
    # 3. Duplicate dates
    with pytest.raises(ValueError, match="Duplicate"):
        month_input.with_rest_selection(selected_rests={p4: (chosen_four[0], chosen_four[0], chosen_four[1], chosen_four[2])})
    # 4. Under-selecting pre-rest days (3 instead of 4)
    with pytest.raises(ValueError, match="expected 4"):
        month_input.with_rest_selection(selected_rests={p4: chosen_four[:3]})
    # 5. Over-selecting pre-rest days (5 instead of 4)
    with pytest.raises(ValueError, match="expected 4"):
        month_input.with_rest_selection(selected_rests={p4: plan4.candidate_dates[:5]})
    # 6. Unknown or PT staff ID
    with pytest.raises(ValueError, match="non-FT"):
        month_input.with_rest_selection(selected_rests={p8: chosen_four})
    with pytest.raises(ValueError, match="non-FT"):
        month_input.with_rest_selection(selected_rests={UUID(uid(99)): chosen_four})

    # Policy validation errors: mismatched weeklyTargets & non-positive unit minutes
    bad_weekly = effective_policy(cfg)
    bad_weekly["weeklyTargets"]["earlyTarget"] = 99
    with pytest.raises(ValueError, match="weeklyTargets"):
        build_month_input(cfg, policy=bad_weekly, seed=3)

    bad_units = effective_policy(cfg)
    bad_units["systemRestPolicy"]["wholeDayMinutes"] = 0
    with pytest.raises(ValueError, match="positive"):
        build_month_input(cfg, policy=bad_units, seed=3)

    # Resampling with a newly occupied substitute date excludes that date from candidates & selection.
    blocked_day = chosen_four[0]
    resampled = month_input.with_rest_selection(seed=9, occupied={(p4, blocked_day)})
    assert blocked_day not in resampled.rest_plans[p4].candidate_dates
    assert blocked_day not in resampled.rest_plans[p4].rest_dates
    assert "OCCUPIED_SUBSTITUTE" in resampled.rest_plans[p4].excluded_dates[blocked_day]

"""Independent acceptance tests for normal-snapshot freezing and dynamic backfill (T17 / T20 calc)."""

from copy import deepcopy
from dataclasses import replace
from datetime import date
from fractions import Fraction
from uuid import UUID

import pytest

from scheduling.backfill import (
    apply_month_backfill,
    backfill_normal_snapshot,
    solve_full_month,
)
from scheduling.domain import Assignment
from scheduling.rest import build_month_input
from scheduling.scoring import compute_weekly_targets, extract_month_metrics, score
from scheduling.solver import optimize_normal_month
from scheduling.validation import final_violations
from tests.conftest import make_month_config, uid


def _backfill_base_config(
    artificial,
    *,
    month: str = "2026-11",
    open_weekdays: list[int] | None = None,
    closed_weekdays: list[int] | None = None,
    closed_dates: list[str] | None = None,
    paid_minutes: tuple[int, int, int] = (240, 240, 240),
):
    s_a, s_b, s_c = uid(1), uid(6), uid(7)
    r1, r2 = uid(2), uid(3)
    open_wds = open_weekdays if open_weekdays is not None else [1, 6]
    closed_wds = closed_weekdays if closed_weekdays is not None else [0]
    cfg = make_month_config(
        artificial,
        month=month,
        open_weekdays=open_wds,
        applicable_weekdays=[open_wds[0]],
        closed_dates=closed_dates or [],
    )
    cfg["calendar"]["closedWeekdays"] = list(closed_wds)
    cfg["shifts"] = [
        {"shiftId": s_a, "name": "早班", "startTime": "08:00", "endTime": "12:00", "paidMinutes": paid_minutes[0]},
        {"shiftId": s_b, "name": "午班", "startTime": "13:00", "endTime": "17:00", "paidMinutes": paid_minutes[1]},
        {"shiftId": s_c, "name": "晚班", "startTime": "18:00", "endTime": "22:00", "paidMinutes": paid_minutes[2]},
    ]
    weekly_open = [{"weekday": wd, "shiftIds": [s_a, s_b, s_c]} for wd in open_wds]
    cfg["calendar"]["weeklyOpen"] = deepcopy(weekly_open)
    cfg["roles"] = [
        {"roleId": r1, "name": "骨科", "weeklyOpen": deepcopy(weekly_open)},
        {"roleId": r2, "name": "兒童", "weeklyOpen": deepcopy(weekly_open)},
    ]
    cfg["coverage"] = {
        "countingMode": "SHARED",
        "slots": [
            {
                "weekday": wd,
                "shiftId": sid,
                "targetCount": 2,
                "minimumFullTime": 1,
                "maximumCount": 3,
                "roleRequirements": [
                    {"roleId": r1, "minimumCount": 0, "maximumCount": 3},
                    {"roleId": r2, "minimumCount": 0, "maximumCount": 1},
                ],
            }
            for wd in open_wds
            for sid in (s_a, s_b, s_c)
        ],
        "dailyDistinctMinimums": [],
    }
    cfg["roleBindings"] = {"extraRoleIds": [r1], "specialPairRoleId": r1}
    cfg["comfortPolicy"] = {
        "applicableWeekdays": [wd for wd in open_wds if wd != 6] or [open_wds[0]],
        "acTarget": 1,
        "otherLateTarget": 0,
        "earlyTarget": 1,
        "patternMapping": {
            "late": [[s_a, s_c], [s_b, s_c]],
            "early": [[s_a, s_b]],
            "combination": [s_a, s_c],
            "other": [[s_b, s_c], [s_a, s_b]],
        },
    }
    cfg["fixedAssignments"] = []
    cfg["requests"] = []
    return cfg


def test_double_shift_beats_lower_hours_single_and_preserves_normal_snapshot(artificial):
    # Task 1.1 + CPF-REQ-025 delta scenario:
    # Pre-rest day 2026-11-02 (Mon) has shortfall of 1 on ortho A and 1 on ortho B (target=2, normal=1 each).
    # Staff A (uid 10) has higher normal hours (480m) and can legally backfill BOTH A & B (DOUBLE).
    # Staff B (uid 11) has lower normal hours (240m) and is regularly unavailable on B -> can ONLY backfill A (SINGLE).
    # DOUBLE tier MUST beat SINGLE tier: Staff A gets A+B, shortfalls on A & B become 0, Staff B stays UNFILLED,
    # and both staff's normal hours, capacity, ratio, and 19-component score remain frozen!
    s_a, s_b = uid(1), uid(6)
    r1 = uid(2)
    # 2026-11 closedWeekdays=[0] -> 5 Sun closed, 9 weekend -> allowance = 4 days (1920m).
    # Each staff takes 3 FULL_OFF on 11/16, 11/23, 11/30 -> 1 pre-rest day needed.
    cfg = _backfill_base_config(artificial, month="2026-11", open_weekdays=[1], closed_weekdays=[0])
    cfg["shifts"] = cfg["shifts"][:2]  # A(240m), B(240m)
    mon_ab = [{"weekday": 1, "shiftIds": [s_a, s_b]}]
    mon_a = [{"weekday": 1, "shiftIds": [s_a]}]
    cfg["calendar"]["weeklyOpen"] = deepcopy(mon_ab)
    cfg["roles"] = [{"roleId": r1, "name": "骨科", "weeklyOpen": deepcopy(mon_ab)}]
    cfg["coverage"] = {
        "countingMode": "INDEPENDENT",
        "slots": [
            {"weekday": 1, "shiftId": s_a, "roleId": r1, "targetCount": 2, "minimumFullTime": 0, "maximumCount": 2},
            {"weekday": 1, "shiftId": s_b, "roleId": r1, "targetCount": 2, "minimumFullTime": 0, "maximumCount": 2},
        ],
        "dailyDistinctMinimums": [],
    }
    cfg["comfortPolicy"] = {
        "applicableWeekdays": [1],
        "acTarget": 0,
        "otherLateTarget": 0,
        "earlyTarget": 1,
        "patternMapping": {"late": [], "early": [[s_a, s_b]], "combination": [], "other": []},
    }
    p_a, p_b, p_c = UUID(uid(10)), UUID(uid(11)), UUID(uid(12))
    cfg["staff"] = [
        {"staffId": uid(10), "employeeNumber": None, "employmentType": "FT", "name": "甲雙節", "roleIds": [r1], "availableWeekly": deepcopy(mon_ab)},
        {"staffId": uid(11), "employeeNumber": None, "employmentType": "FT", "name": "乙低時單節", "roleIds": [r1], "availableWeekly": deepcopy(mon_a)},
        {"staffId": uid(12), "employeeNumber": None, "employmentType": "FT", "name": "丙正職", "roleIds": [r1], "availableWeekly": deepcopy(mon_ab)},
    ]
    off_later = [{"date": d, "kind": "FULL_OFF", "offShiftIds": []} for d in ("2026-11-16", "2026-11-23", "2026-11-30")]
    cfg["requests"] = [
        {"staffId": uid(10), "submissionState": "SUBMITTED", "days": deepcopy(off_later)},
        {"staffId": uid(11), "submissionState": "SUBMITTED", "days": deepcopy(off_later)},
        {"staffId": uid(12), "submissionState": "SUBMITTED", "days": deepcopy(off_later)},
    ]
    mi = build_month_input(
        cfg,
        seed=0,
        selected_rests={
            p_a: [date(2026, 11, 2)],
            p_b: [date(2026, 11, 2)],
            p_c: [date(2026, 11, 9)],
        },
    )
    # Normal snapshot: 11/02 C works AB (shortfall 1 on A & B); 11/09 A works AB (480m), B works A (240m).
    u_a, u_b, u_r1 = UUID(s_a), UUID(s_b), UUID(r1)
    normal_actual = (
        Assignment(p_c, date(2026, 11, 2), u_a, u_r1),
        Assignment(p_c, date(2026, 11, 2), u_b, u_r1),
        Assignment(p_a, date(2026, 11, 9), u_a, u_r1),
        Assignment(p_a, date(2026, 11, 9), u_b, u_r1),
        Assignment(p_b, date(2026, 11, 9), u_a, u_r1),
    )
    expected_wt = compute_weekly_targets(mi)
    expected_metrics, _ = extract_month_metrics(mi, normal_actual, (), weekly_targets=expected_wt)
    expected_score = score(expected_metrics)

    res = backfill_normal_snapshot(mi, normal_actual)
    assert not final_violations(mi, res.normal_snapshot, res.final_snapshot)

    assert len(res.final_snapshot.backfill_steps) == 2
    step1 = res.final_snapshot.backfill_steps[0]
    assert step1.tier == "DOUBLE"
    assert step1.staff_id == p_a
    assert step1.date == date(2026, 11, 2)
    assert {a.shift_id for a in step1.assignments} == {u_a, u_b}

    b_trace = next(t for t in res.final_snapshot.pre_rest_traces if t.staff_id == p_b and t.date == date(2026, 11, 2))
    assert b_trace.status == "UNFILLED"
    assert b_trace.filled_shifts == ()
    assert b_trace.source == "SYSTEM_PRE_REST"

    assert res.normal_snapshot.actual_assignments == tuple(
        sorted(normal_actual, key=lambda r: (r.date, str(r.shift_id), str(r.role_id), str(r.staff_id)))
    )
    assert res.normal_snapshot.metrics == expected_metrics
    assert res.normal_snapshot.score == expected_score

    summaries = {s.staff_id: s for s in res.final_snapshot.staff_summaries}
    assert summaries[p_a].normal_minutes == 480
    assert summaries[p_a].backfill_minutes == 480
    assert summaries[p_a].final_minutes == 960
    assert summaries[p_a].normal_ratio == Fraction(480, mi.rest_plans[p_a].capacity_minutes)
    assert summaries[p_b].normal_minutes == 240
    assert summaries[p_b].backfill_minutes == 0
    assert summaries[p_b].final_minutes == 240
    assert summaries[p_b].normal_ratio == Fraction(240, mi.rest_plans[p_b].capacity_minutes)


def test_dynamic_hours_reversal_and_reproducible_tie_break(artificial):
    # Task 1.1 + CPF-AC-025:
    # 1) Dynamic hours reversal: A starts at 1680m, B starts at 1920m. Round 1 picks A (+480 -> 2160m),
    #    reversing order so Round 2 picks B (1920m < 2160m) on the second pre-rest day.
    # 2) Exact tie reproducibility: identical normal hours & candidates produce identical results on repeated runs.
    s_a, s_b = uid(1), uid(6)
    r1 = uid(2)
    cfg = _backfill_base_config(artificial, month="2026-02", open_weekdays=[1, 2], closed_weekdays=[0])
    cfg["shifts"] = cfg["shifts"][:2]
    open_mt = [{"weekday": wd, "shiftIds": [s_a, s_b]} for wd in (1, 2)]
    cfg["calendar"]["weeklyOpen"] = deepcopy(open_mt)
    cfg["roles"] = [{"roleId": r1, "name": "骨科", "weeklyOpen": deepcopy(open_mt)}]
    cfg["coverage"] = {
        "countingMode": "INDEPENDENT",
        "slots": [
            {"weekday": wd, "shiftId": sid, "roleId": r1, "targetCount": 2, "minimumFullTime": 1, "maximumCount": 3}
            for wd in (1, 2)
            for sid in (s_a, s_b)
        ],
        "dailyDistinctMinimums": [],
    }
    cfg["comfortPolicy"] = {
        "applicableWeekdays": [1],
        "acTarget": 0,
        "otherLateTarget": 0,
        "earlyTarget": 1,
        "patternMapping": {"late": [], "early": [[s_a, s_b]], "combination": [], "other": []},
    }
    p_a, p_b, p_c = UUID(uid(20)), UUID(uid(21)), UUID(uid(22))
    cfg["staff"] = [
        {"staffId": uid(20), "employeeNumber": None, "employmentType": "FT", "name": "甲", "roleIds": [r1], "availableWeekly": deepcopy(open_mt)},
        {"staffId": uid(21), "employeeNumber": None, "employmentType": "FT", "name": "乙", "roleIds": [r1], "availableWeekly": deepcopy(open_mt)},
        {"staffId": uid(22), "employeeNumber": None, "employmentType": "FT", "name": "丙", "roleIds": [r1], "availableWeekly": deepcopy(open_mt)},
    ]
    # 2026-02 closedWeekdays=[0] -> allowance=4 days. A & B take 2 FULL_OFF (2/9, 2/10) -> 2 pre-rest (2/2, 2/3);
    # C takes 4 FULL_OFF (2/16, 2/17, 2/23, 2/24) -> 0 pre-rest.
    cfg["requests"] = [
        {"staffId": uid(20), "submissionState": "SUBMITTED", "days": [{"date": d, "kind": "FULL_OFF", "offShiftIds": []} for d in ("2026-02-09", "2026-02-10")]},
        {"staffId": uid(21), "submissionState": "SUBMITTED", "days": [{"date": d, "kind": "FULL_OFF", "offShiftIds": []} for d in ("2026-02-09", "2026-02-10")]},
        {"staffId": uid(22), "submissionState": "SUBMITTED", "days": [{"date": d, "kind": "FULL_OFF", "offShiftIds": []} for d in ("2026-02-16", "2026-02-17", "2026-02-23", "2026-02-24")]},
    ]
    mi = build_month_input(
        cfg,
        seed=0,
        selected_rests={
            p_a: [date(2026, 2, 2), date(2026, 2, 3)],
            p_b: [date(2026, 2, 2), date(2026, 2, 3)],
            p_c: [],
        },
    )
    u_a, u_b, u_r1 = UUID(s_a), UUID(s_b), UUID(r1)
    # Normal assignments:
    # - 2/2, 2/3: C works A+B (shortfall 1 on A & B each day!).
    # - 2/9, 2/10: C works A+B (no one on pre-rest).
    # - 2/16, 2/17, 2/23, 2/24: A works A ONLY on 2/16 (240m) + A+B on 2/17, 2/23, 2/24 -> total A = 1680m.
    #   B works A+B on all 4 days (2/16, 2/17, 2/23, 2/24) -> total B = 1920m!
    #   Difference: A = 1680m, B = 1920m (A < B by 240m, while DOUBLE adds 480m!).
    normal_actual = (
        Assignment(p_c, date(2026, 2, 2), u_a, u_r1), Assignment(p_c, date(2026, 2, 2), u_b, u_r1),
        Assignment(p_c, date(2026, 2, 3), u_a, u_r1), Assignment(p_c, date(2026, 2, 3), u_b, u_r1),
        Assignment(p_c, date(2026, 2, 9), u_a, u_r1), Assignment(p_c, date(2026, 2, 9), u_b, u_r1),
        Assignment(p_c, date(2026, 2, 10), u_a, u_r1), Assignment(p_c, date(2026, 2, 10), u_b, u_r1),
        Assignment(p_a, date(2026, 2, 16), u_a, u_r1),
        Assignment(p_a, date(2026, 2, 17), u_a, u_r1), Assignment(p_a, date(2026, 2, 17), u_b, u_r1),
        Assignment(p_a, date(2026, 2, 23), u_a, u_r1), Assignment(p_a, date(2026, 2, 23), u_b, u_r1),
        Assignment(p_a, date(2026, 2, 24), u_a, u_r1), Assignment(p_a, date(2026, 2, 24), u_b, u_r1),
        Assignment(p_b, date(2026, 2, 16), u_a, u_r1), Assignment(p_b, date(2026, 2, 16), u_b, u_r1),
        Assignment(p_b, date(2026, 2, 17), u_a, u_r1), Assignment(p_b, date(2026, 2, 17), u_b, u_r1),
        Assignment(p_b, date(2026, 2, 23), u_a, u_r1), Assignment(p_b, date(2026, 2, 23), u_b, u_r1),
        Assignment(p_b, date(2026, 2, 24), u_a, u_r1), Assignment(p_b, date(2026, 2, 24), u_b, u_r1),
    )

    res = backfill_normal_snapshot(mi, normal_actual, seed=7)
    assert not final_violations(mi, res.normal_snapshot, res.final_snapshot)
    assert len(res.final_snapshot.backfill_steps) == 2
    s1, s2 = res.final_snapshot.backfill_steps
    # Round 1: Staff A (1680m < 1920m) wins DOUBLE (+480 -> 2160m).
    assert s1.staff_id == p_a and s1.current_minutes_before == 1680 and s1.current_minutes_after == 2160
    # Round 2: Reversal! Staff B (1920m < 2160m) wins DOUBLE on the remaining day (+480 -> 2400m)!
    assert s2.staff_id == p_b and s2.current_minutes_before == 1920 and s2.current_minutes_after == 2400
    assert s1.date != s2.date

    # Exact-tie reproducibility: make A & B have IDENTICAL normal hours (1920m vs 1920m).
    tied_normal = (*normal_actual, Assignment(p_a, date(2026, 2, 16), u_b, u_r1))
    run1 = backfill_normal_snapshot(mi, tied_normal, seed=42)
    run2 = backfill_normal_snapshot(mi, tied_normal, seed=42)
    assert run1.final_snapshot.backfill_assignments == run2.final_snapshot.backfill_assignments
    assert run1.final_snapshot.backfill_steps == run2.final_snapshot.backfill_steps
    # Round 1 winner reaches 2400m, so Round 2 MUST still alternate to the other staff (1920m < 2400m)!
    assert {step.staff_id for step in run1.final_snapshot.backfill_steps} == {p_a, p_b}


def test_backfill_rejects_personal_leave_overlap_limits_disallowed_role_and_closed_role(artificial):
    # Task 1.2 + CPF-REQ-024:
    # - Personal FULL_OFF day with shortfall -> MUST NOT backfill.
    # - Personal PARTIAL_OFF day with shortfall -> MUST NOT backfill.
    # - Overlapping shifts A (08:00-12:00) & B (11:00-15:00) on pre-rest day -> CANNOT pair as DOUBLE, only 1 shift allowed.
    # - Role R2 NOT in extraRoleIds -> MUST NOT backfill even though R2 has shortfall.
    # - Closed role cell (unavailable non-sub fixed) -> MUST NOT backfill.
    # - Slot already at targetCount (even when maximumCount > targetCount) -> MUST NOT overfill.
    s_a, s_b, s_c = uid(1), uid(6), uid(7)
    r1, r2 = uid(2), uid(3)
    cfg = _backfill_base_config(artificial, month="2026-02", open_weekdays=[1], closed_weekdays=[0])
    # Make A and B OVERLAP (08:00-12:00 and 11:00-15:00), C non-overlapping (18:00-22:00).
    cfg["shifts"] = [
        {"shiftId": s_a, "name": "早班", "startTime": "08:00", "endTime": "12:00", "paidMinutes": 240},
        {"shiftId": s_b, "name": "重疊午班", "startTime": "11:00", "endTime": "15:00", "paidMinutes": 240},
        {"shiftId": s_c, "name": "晚班", "startTime": "18:00", "endTime": "22:00", "paidMinutes": 240},
    ]
    mon_abc = [{"weekday": 1, "shiftIds": [s_a, s_b, s_c]}]
    cfg["calendar"]["weeklyOpen"] = deepcopy(mon_abc)
    cfg["roles"] = [
        {"roleId": r1, "name": "骨科", "weeklyOpen": deepcopy(mon_abc)},
        {"roleId": r2, "name": "兒童", "weeklyOpen": deepcopy(mon_abc)},
    ]
    # Independent mode:
    # - A(R1): target=2, min=1, max=3 -> shortfall when count=1
    # - B(R1): target=2, min=1, max=3 -> overlaps A!
    # - C(R1): target=1, min=1, max=3 -> ALREADY AT TARGET when count=1 (must NOT overfill into max=3!)
    # - A(R2): target=2, min=0, max=2 -> R2 is NOT in extraRoleIds (must NOT backfill!)
    # - B(R2): target=1, min=0, max=1 -> closed on 2/2 when fixed staff off!
    # - C(R2): target=1, min=0, max=1 -> R2 NOT in extraRoleIds.
    cfg["coverage"] = {
        "countingMode": "INDEPENDENT",
        "slots": [
            {"weekday": 1, "shiftId": s_a, "roleId": r1, "targetCount": 2, "minimumFullTime": 1, "maximumCount": 3},
            {"weekday": 1, "shiftId": s_b, "roleId": r1, "targetCount": 2, "minimumFullTime": 1, "maximumCount": 3},
            {"weekday": 1, "shiftId": s_c, "roleId": r1, "targetCount": 1, "minimumFullTime": 1, "maximumCount": 3},
            {"weekday": 1, "shiftId": s_a, "roleId": r2, "targetCount": 2, "minimumFullTime": 0, "maximumCount": 2},
            {"weekday": 1, "shiftId": s_b, "roleId": r2, "targetCount": 1, "minimumFullTime": 0, "maximumCount": 1},
            {"weekday": 1, "shiftId": s_c, "roleId": r2, "targetCount": 1, "minimumFullTime": 0, "maximumCount": 1},
        ],
        "dailyDistinctMinimums": [],
    }
    cfg["roleBindings"] = {"extraRoleIds": [r1], "specialPairRoleId": None}
    p_a, p_b, p_c = UUID(uid(30)), UUID(uid(31)), UUID(uid(32))
    cfg["staff"] = [
        {"staffId": uid(30), "employeeNumber": None, "employmentType": "FT", "name": "骨兒甲", "roleIds": [r1, r2], "availableWeekly": deepcopy(mon_abc)},
        {"staffId": uid(31), "employeeNumber": None, "employmentType": "FT", "name": "純兒乙", "roleIds": [r2], "availableWeekly": deepcopy(mon_abc)},
        {"staffId": uid(32), "employeeNumber": None, "employmentType": "FT", "name": "骨科丙", "roleIds": [r1], "availableWeekly": deepcopy(mon_abc)},
    ]
    # 2026-02 has 4 Mondays (2/2, 2/9, 2/16, 2/23) and allowance = 4 days.
    # Staff A (uid 30): FULL_OFF on 2/9, PARTIAL_OFF on 2/16 (off A & B -> required C), works 2/23, pre-rest on 2/2!
    #   personal = 480 + 240 = 720m -> shortfall = 1200m -> whole_days_needed = 2, candidates = {2/2, 2/23} -> wait, give FULL_OFF on 2/9 & 2/23 so candidates = {2/2} -> 1 pre-rest on 2/2!
    # Staff B (uid 31): FULL_OFF on 2/9, 2/16, 2/23 -> pre-rest on 2/2 (only has R2, NOT in extraRoleIds -> MUST NOT backfill!).
    # Staff C (uid 32): FULL_OFF on 2/16, 2/23, fixed on Mon B(R1)? No, let C work 2/2, 2/9 -> pre-rest on 2/23? Wait, give C 3 FULL_OFF? Need C to work 2/2, 2/9, 2/16, 2/23!
    # Add Staff D (uid 33) to cover 2/2..2/23 cleanly:
    p_d = UUID(uid(33))
    cfg["staff"].append(
        {"staffId": uid(33), "employeeNumber": None, "employmentType": "FT", "name": "值班丁", "roleIds": [r1], "availableWeekly": deepcopy(mon_abc)}
    )
    cfg["requests"] = [
        {
            "staffId": uid(30),
            "submissionState": "SUBMITTED",
            "days": [
                {"date": "2026-02-09", "kind": "FULL_OFF", "offShiftIds": []},
                {"date": "2026-02-16", "kind": "PARTIAL_OFF", "offShiftIds": [s_a, s_b]},
                {"date": "2026-02-23", "kind": "FULL_OFF", "offShiftIds": []},
            ],
        },
        {
            "staffId": uid(31),
            "submissionState": "SUBMITTED",
            "days": [
                {"date": "2026-02-09", "kind": "FULL_OFF", "offShiftIds": []},
                {"date": "2026-02-16", "kind": "FULL_OFF", "offShiftIds": []},
                {"date": "2026-02-23", "kind": "FULL_OFF", "offShiftIds": []},
            ],
        },
        {
            "staffId": uid(32),
            "submissionState": "SUBMITTED",
            "days": [{"date": d, "kind": "PARTIAL_OFF", "offShiftIds": [s_b]} for d in ("2026-02-02", "2026-02-09", "2026-02-16", "2026-02-23")],
        },
        {
            "staffId": uid(33),
            "submissionState": "SUBMITTED",
            "days": [{"date": d, "kind": "PARTIAL_OFF", "offShiftIds": [s_a]} for d in ("2026-02-02", "2026-02-09", "2026-02-16", "2026-02-23")],
        },
    ]
    mi = build_month_input(cfg, seed=0)
    assert mi.rest_plans[p_a].rest_dates == (date(2026, 2, 2),)
    assert mi.rest_plans[p_b].rest_dates == (date(2026, 2, 2),)

    u_a, u_b, u_c, u_r1, u_r2 = UUID(s_a), UUID(s_b), UUID(s_c), UUID(r1), UUID(r2)
    normal_actual = (
        # All 4 Mondays: p_c works A(R1)+C(R1), p_d works B(R1)+C(R1); on 2/16 p_a works C(R1) (PARTIAL_OFF A,B).
        # On 2/2: A(R1)=1 (<target 2), B(R1)=1 (<target 2, overlaps A), C(R1)=2 (>=target 1 -> NO shortfall), R2 NOT in extraRoleIds.
        *(Assignment(p_c, d, sh, u_r1) for d in (date(2026, 2, 2), date(2026, 2, 9), date(2026, 2, 16), date(2026, 2, 23)) for sh in (u_a, u_c)),
        *(Assignment(p_d, d, sh, u_r1) for d in (date(2026, 2, 2), date(2026, 2, 9), date(2026, 2, 16), date(2026, 2, 23)) for sh in (u_b, u_c)),
        Assignment(p_a, date(2026, 2, 16), u_c, u_r1),
    )
    res = backfill_normal_snapshot(mi, normal_actual)
    assert not final_violations(mi, res.normal_snapshot, res.final_snapshot)

    # 1) Staff B (R2 only, NOT in extraRoleIds) gets ZERO backfill.
    assert all(a.staff_id != p_b for a in res.final_snapshot.backfill_assignments)
    # 2) Staff A gets NO backfill on personal FULL_OFF (2/9, 2/23) or PARTIAL_OFF (2/16).
    assert all(a.date == date(2026, 2, 2) for a in res.final_snapshot.backfill_assignments)
    # 3) On 2/2, A & B overlap and C is already at targetCount=1 -> Staff A can ONLY backfill 1 shift (SINGLE, A or B).
    assert len(res.final_snapshot.backfill_assignments) == 1
    bf = res.final_snapshot.backfill_assignments[0]
    assert bf.staff_id == p_a and bf.role_id == u_r1 and bf.shift_id in (u_a, u_b)
    assert res.final_snapshot.backfill_steps[0].tier == "SINGLE"
    traces = {(t.staff_id, t.date): t for t in res.final_snapshot.pre_rest_traces}
    assert traces[p_a, date(2026, 2, 2)].status == "PARTIALLY_FILLED"
    assert traces[p_b, date(2026, 2, 2)].status == "UNFILLED"

    # 4) Closed role cell (unavailable non-sub fixed staff on R2 while R2 IS in extraRoleIds) -> MUST NOT backfill (B, R2)!
    cfg_closed = deepcopy(cfg)
    cfg_closed["roleBindings"]["extraRoleIds"] = [r1, r2]
    cfg_closed["fixedAssignments"] = [
        {"templateId": uid(78), "weekday": 1, "shiftId": s_b, "roleId": r2, "staffId": uid(31), "allowSubstitution": False},
    ]
    # Staff 31 has FULL_OFF on 2/9 (so (B, R2) is CLOSED on 2/9); give Staff 30 pre-rest on 2/9 by swapping 30's FULL_OFF to 2/2!
    cfg_closed["requests"][0]["days"] = [
        {"date": "2026-02-02", "kind": "FULL_OFF", "offShiftIds": []},
        {"date": "2026-02-16", "kind": "PARTIAL_OFF", "offShiftIds": [s_a, s_b]},
        {"date": "2026-02-23", "kind": "FULL_OFF", "offShiftIds": []},
    ]
    # Staff 31 is fixed on Mon B(R2) so 31 has 0 pre-rest candidates; keep 31 working 2/2, 2/16, 2/23 and FULL_OFF on 2/9!
    cfg_closed["requests"][1]["days"] = [{"date": "2026-02-09", "kind": "FULL_OFF", "offShiftIds": []}]
    mi_closed = build_month_input(cfg_closed, seed=0)
    assert mi_closed.rest_plans[p_a].rest_dates == (date(2026, 2, 9),)
    normal_closed = (
        *normal_actual,
        *(Assignment(p_b, d, u_b, u_r2) for d in (date(2026, 2, 2), date(2026, 2, 16), date(2026, 2, 23))),
    )
    res_closed = backfill_normal_snapshot(mi_closed, normal_closed)
    assert not final_violations(mi_closed, res_closed.normal_snapshot, res_closed.final_snapshot)
    assert all(not (a.date == date(2026, 2, 9) and a.shift_id == u_b and a.role_id == u_r2) for a in res_closed.final_snapshot.backfill_assignments)


def test_independent_validator_catches_tampered_backfill_and_verifies_traceability(artificial):
    # Task 2.1 + CPF-REQ-026 + API-REQ-011:
    # Verify independent final_violations() passes genuine result and catches every illegal tamper mode without CP-SAT.
    s_a, s_b = uid(1), uid(6)
    r1, r2 = uid(2), uid(3)
    cfg = _backfill_base_config(artificial, month="2026-11", open_weekdays=[1], closed_weekdays=[0])
    cfg["shifts"] = cfg["shifts"][:2]
    mon_ab = [{"weekday": 1, "shiftIds": [s_a, s_b]}]
    cfg["calendar"]["weeklyOpen"] = deepcopy(mon_ab)
    cfg["roles"] = [
        {"roleId": r1, "name": "骨科", "weeklyOpen": deepcopy(mon_ab)},
        {"roleId": r2, "name": "兒童", "weeklyOpen": deepcopy(mon_ab)},
    ]
    cfg["coverage"] = {
        "countingMode": "INDEPENDENT",
        "slots": [
            {"weekday": 1, "shiftId": s_a, "roleId": r1, "targetCount": 2, "minimumFullTime": 0, "maximumCount": 3},
            {"weekday": 1, "shiftId": s_b, "roleId": r1, "targetCount": 2, "minimumFullTime": 0, "maximumCount": 3},
            {"weekday": 1, "shiftId": s_a, "roleId": r2, "targetCount": 1, "minimumFullTime": 0, "maximumCount": 1},
            {"weekday": 1, "shiftId": s_b, "roleId": r2, "targetCount": 1, "minimumFullTime": 0, "maximumCount": 1},
        ],
        "dailyDistinctMinimums": [],
    }
    cfg["comfortPolicy"] = {
        "applicableWeekdays": [1],
        "acTarget": 0,
        "otherLateTarget": 0,
        "earlyTarget": 1,
        "patternMapping": {"late": [], "early": [[s_a, s_b]], "combination": [], "other": []},
    }
    p_a, p_b = UUID(uid(40)), UUID(uid(41))
    cfg["staff"] = [
        {"staffId": uid(40), "employeeNumber": None, "employmentType": "FT", "name": "甲", "roleIds": [r1, r2], "availableWeekly": deepcopy(mon_ab)},
        {"staffId": uid(41), "employeeNumber": None, "employmentType": "FT", "name": "乙", "roleIds": [r1, r2], "availableWeekly": deepcopy(mon_ab)},
    ]
    three_offs = [{"date": d, "kind": "FULL_OFF", "offShiftIds": []} for d in ("2026-11-16", "2026-11-23", "2026-11-30")]
    cfg["requests"] = [
        {"staffId": uid(40), "submissionState": "SUBMITTED", "days": deepcopy(three_offs)},
        {"staffId": uid(41), "submissionState": "SUBMITTED", "days": deepcopy(three_offs)},
    ]
    mi = build_month_input(cfg, seed=0, selected_rests={p_a: [date(2026, 11, 2)], p_b: [date(2026, 11, 9)]})
    u_a, u_b, u_r1, u_r2 = UUID(s_a), UUID(s_b), UUID(r1), UUID(r2)
    normal_actual = (
        Assignment(p_b, date(2026, 11, 2), u_a, u_r1),
        Assignment(p_b, date(2026, 11, 2), u_b, u_r1),
        Assignment(p_a, date(2026, 11, 9), u_a, u_r1),
        Assignment(p_a, date(2026, 11, 9), u_b, u_r1),
    )
    res = backfill_normal_snapshot(mi, normal_actual)
    assert not final_violations(mi, res.normal_snapshot, res.final_snapshot)

    # Every backfill traced assignment points to its pre_rest_date and round_index!
    bf_traced = [t for t in res.final_snapshot.traced_assignments if t.source == "EXTRA_BACKFILL"]
    assert len(bf_traced) == 4
    assert all(t.stage == "FINAL_EXTRA" and t.pre_rest_date == t.date and t.backfill_round in (1, 2) for t in bf_traced)

    # Tamper 1: Drop a normal assignment from final_snapshot -> caught!
    bad_drop = replace(
        res.final_snapshot,
        assignments=tuple(a for a in res.final_snapshot.assignments if a != normal_actual[0]),
    )
    assert any("NORMAL_SNAPSHOT_MUTATED" in e for e in final_violations(mi, res.normal_snapshot, bad_drop))

    # Tamper 2: Add backfill on personal FULL_OFF day (2026-11-16) -> caught!
    illegal_personal = Assignment(p_a, date(2026, 11, 16), u_a, u_r1)
    bad_personal = replace(
        res.final_snapshot,
        assignments=(*res.final_snapshot.assignments, illegal_personal),
        backfill_assignments=(*res.final_snapshot.backfill_assignments, illegal_personal),
    )
    assert any("BACKFILL_NOT_PRE_REST" in e for e in final_violations(mi, res.normal_snapshot, bad_personal))

    # Tamper 3: Add backfill on disallowed role R2 (not in extraRoleIds) -> caught!
    illegal_role = Assignment(p_a, date(2026, 11, 2), u_a, u_r2)
    bad_role = replace(
        res.final_snapshot,
        assignments=(*res.final_snapshot.assignments, illegal_role),
        backfill_assignments=(*res.final_snapshot.backfill_assignments, illegal_role),
    )
    assert any("BACKFILL_DISALLOWED_ROLE" in e for e in final_violations(mi, res.normal_snapshot, bad_role))

    # Tamper 4: Mutate normal score -> caught!
    bad_norm = replace(res.normal_snapshot, score=(999, *res.normal_snapshot.score[1:]))
    assert any("NORMAL_SCORE_MISMATCH" in e for e in final_violations(mi, bad_norm, res.final_snapshot))

    # Tamper 5: Mutate final_minutes in staff_summaries -> caught!
    bad_sum = replace(
        res.final_snapshot,
        staff_summaries=(replace(res.final_snapshot.staff_summaries[0], final_minutes=9999), *res.final_snapshot.staff_summaries[1:]),
    )
    assert any("FINAL_HOURS_MISMATCH" in e for e in final_violations(mi, res.normal_snapshot, bad_sum))

    # Tamper 6: Same shift assigned twice with different roles -> caught!
    assert any("SAME_SHIFT_MULTI_ROLE" in e for e in final_violations(mi, res.normal_snapshot, bad_role))


def test_full_month_partial_backfill_full_off_time_limit_and_normal_vs_final_metrics(artificial):
    # Task 2.2 + CPF-REQ-026 + CPF-REQ-029 + API-REQ-011:
    # Run optimize_normal_month (both mid-layer time-limited FEASIBLE and full OPTIMAL) -> apply_month_backfill:
    # - Saturday pre-rest backfilled with 2 ortho shifts increases final_saturday_pair_count while normal_snapshot.saturday_pair_count stays frozen.
    # - Unfilled pre-rest day remains UNFILLED (all-day OFF preserved with SYSTEM_PRE_REST).
    # - Partial backfill (1 shift filled on Mon 11/16 where B target=1 already met, A target=2) -> PARTIALLY_FILLED and final_singles += 1 while normal_singles stays frozen!
    # - Remaining shortfalls list slots still below targetCount.
    # - Failed normal result (INFEASIBLE) passes through with no snapshots.
    s_a, s_b = uid(1), uid(6)
    r1 = uid(2)
    cfg = _backfill_base_config(
        artificial,
        month="2026-11",
        open_weekdays=[1, 6],
        closed_weekdays=[0],  # 5 Sundays closed, 9 weekend -> allowance = 4 days
    )
    cfg["shifts"] = cfg["shifts"][:2]
    open_ms = [{"weekday": 1, "shiftIds": [s_a, s_b]}, {"weekday": 6, "shiftIds": [s_a, s_b]}]
    cfg["calendar"]["weeklyOpen"] = deepcopy(open_ms)
    cfg["roles"] = [{"roleId": r1, "name": "骨科", "weeklyOpen": deepcopy(open_ms)}]
    cfg["coverage"] = {
        "countingMode": "INDEPENDENT",
        "slots": [
            # Monday: A target=2 (1 working on 11/16 -> shortfall=1), B target=1 (already met by 1 working on 11/16 -> PARTIALLY_FILLED!).
            {"weekday": 1, "shiftId": s_a, "roleId": r1, "targetCount": 2, "minimumFullTime": 1, "maximumCount": 2},
            {"weekday": 1, "shiftId": s_b, "roleId": r1, "targetCount": 1, "minimumFullTime": 1, "maximumCount": 2},
            # Saturday: target=4 (2 working on Sat 11/07 -> shortfall=2; 1 pre-rest staff backfills AB -> still leaves shortfall=1).
            {"weekday": 6, "shiftId": s_a, "roleId": r1, "targetCount": 4, "minimumFullTime": 1, "maximumCount": 4},
            {"weekday": 6, "shiftId": s_b, "roleId": r1, "targetCount": 4, "minimumFullTime": 1, "maximumCount": 4},
        ],
        "dailyDistinctMinimums": [],
    }
    cfg["roleBindings"] = {"extraRoleIds": [r1], "specialPairRoleId": r1}
    cfg["comfortPolicy"] = {
        "applicableWeekdays": [1],
        "acTarget": 0,
        "otherLateTarget": 0,
        "earlyTarget": 1,
        "patternMapping": {"late": [], "early": [[s_a, s_b]], "combination": [], "other": []},
    }
    p50, p51, p52 = UUID(uid(50)), UUID(uid(51)), UUID(uid(52))
    cfg["staff"] = [
        {"staffId": uid(50), "employeeNumber": None, "employmentType": "FT", "name": "週六回補甲", "roleIds": [r1], "availableWeekly": deepcopy(open_ms)},
        {"staffId": uid(51), "employeeNumber": None, "employmentType": "FT", "name": "未補休乙", "roleIds": [r1], "availableWeekly": deepcopy(open_ms)},
        {"staffId": uid(52), "employeeNumber": None, "employmentType": "FT", "name": "部分回補丙", "roleIds": [r1], "availableWeekly": deepcopy(open_ms)},
    ]
    cfg["requests"] = [
        {"staffId": uid(50), "submissionState": "SUBMITTED", "days": [{"date": d, "kind": "FULL_OFF", "offShiftIds": []} for d in ("2026-11-09", "2026-11-14", "2026-11-16")]},
        {"staffId": uid(51), "submissionState": "SUBMITTED", "days": [{"date": d, "kind": "FULL_OFF", "offShiftIds": []} for d in ("2026-11-21", "2026-11-23", "2026-11-28")]},
        {"staffId": uid(52), "submissionState": "SUBMITTED", "days": [{"date": d, "kind": "FULL_OFF", "offShiftIds": []} for d in ("2026-11-09", "2026-11-23", "2026-11-30")]},
    ]
    forced_rests = [
        {
            p50: [date(2026, 11, 7)],   # Sat 11/07 -> backfilled AB (FULLY_FILLED, +1 final Saturday pair)
            p51: [date(2026, 11, 2)],   # Mon 11/02 -> target=2 on A & 1 on B already met by p50+p52 -> UNFILLED
            p52: [date(2026, 11, 16)],  # Mon 11/16 -> only p51 works AB -> A has shortfall=1, B target=1 met -> PARTIALLY_FILLED (SINGLE A)!
        }
    ]
    norm_partial = optimize_normal_month(
        cfg, seed=0, total_budget_seconds=15.0, candidate_rest_combinations=forced_rests, stop_after_layer=3
    )
    assert norm_partial.status == "FEASIBLE"
    assert norm_partial.proven_prefix == 3

    full = apply_month_backfill(norm_partial)
    assert full.status == "FEASIBLE"
    assert full.normal_snapshot is not None and full.final_snapshot is not None
    assert not full.validation_errors
    assert not final_violations(full.month_input, full.normal_snapshot, full.final_snapshot)

    assert full.normal_snapshot.score == norm_partial.score
    assert full.final_snapshot.final_saturday_pair_count == full.normal_snapshot.saturday_pair_count + 1
    traces = {(t.staff_id, t.date): t for t in full.final_snapshot.pre_rest_traces}
    assert traces[p50, date(2026, 11, 7)].status == "FULLY_FILLED"
    assert traces[p51, date(2026, 11, 2)].status == "UNFILLED"
    assert traces[p52, date(2026, 11, 16)].status == "PARTIALLY_FILLED"

    # Normal vs final singles & Saturday stats separation (API-REQ-011 / tasks.md 2.2):
    summaries = {s.staff_id: s for s in full.final_snapshot.staff_summaries}
    assert summaries[p52].final_singles == summaries[p52].normal_singles + 1
    assert full.final_snapshot.final_singles_by_staff[p52] == full.final_snapshot.normal_singles_by_staff[p52] + 1
    assert summaries[p50].final_saturday_pairs == summaries[p50].normal_saturday_pairs + 1
    assert summaries[p50].final_saturday_shifts == summaries[p50].normal_saturday_shifts + 2

    sat_shortfalls = [s for s in full.final_snapshot.remaining_shortfalls if s.date == date(2026, 11, 7)]
    assert len(sat_shortfalls) == 2
    assert all(s.shortfall == 1 and s.target_count == 4 and s.assigned_count == 3 for s in sat_shortfalls)

    full_opt = solve_full_month(cfg, seed=0, total_budget_seconds=15.0, candidate_rest_combinations=forced_rests)
    assert full_opt.status == "OPTIMAL"
    assert full_opt.normal_snapshot.proven_prefix == 19
    assert not full_opt.validation_errors

    bad_cfg = deepcopy(cfg)
    bad_cfg["requests"][0]["days"].append({"date": "2026-11-30", "kind": "FULL_OFF", "offShiftIds": []})
    bad_cfg["requests"][1]["days"].append({"date": "2026-11-30", "kind": "FULL_OFF", "offShiftIds": []})
    failed = solve_full_month(bad_cfg, seed=0, total_budget_seconds=10.0)
    assert failed.status == "INFEASIBLE"
    assert failed.normal_snapshot is None
    assert failed.final_snapshot is None


def test_shared_mode_backfill_role_caps_and_max_shifts_cap(artificial):
    # Required review fix: Exercise SHARED counting mode backfill (role maximumCount cap, shared targetCount cap,
    # closed_roles reporting in RemainingShortfall) AND 3 non-overlapping shifts capped at max_shifts == 2.
    s_a, s_b, s_c = uid(1), uid(6), uid(7)
    r1, r2 = uid(2), uid(3)
    cfg = _backfill_base_config(artificial, month="2026-02", open_weekdays=[1], closed_weekdays=[0])
    mon_abc = [{"weekday": 1, "shiftIds": [s_a, s_b, s_c]}]
    cfg["calendar"]["weeklyOpen"] = deepcopy(mon_abc)
    cfg["roles"] = [
        {"roleId": r1, "name": "骨科", "weeklyOpen": deepcopy(mon_abc)},
        {"roleId": r2, "name": "兒童", "weeklyOpen": deepcopy(mon_abc)},
    ]
    # SHARED mode: target=3, max=4, R2 max=1 (saturated by normal!), R1 max=3.
    # All 3 non-overlapping shifts A, B, C have shortfall on 2/2 -> pre-rest staff MUST stop at max_shifts=2 (NOT 3!).
    cfg["coverage"] = {
        "countingMode": "SHARED",
        "slots": [
            {
                "weekday": 1,
                "shiftId": sid,
                "targetCount": 3,
                "minimumFullTime": 0,
                "maximumCount": 4,
                "roleRequirements": [
                    {"roleId": r1, "minimumCount": 0, "maximumCount": 3},
                    {"roleId": r2, "minimumCount": 0, "maximumCount": 1},
                ],
            }
            for sid in (s_a, s_b, s_c)
        ],
        "dailyDistinctMinimums": [],
    }
    cfg["roleBindings"] = {"extraRoleIds": [r1, r2], "specialPairRoleId": None}
    p_a, p_b, p_c = UUID(uid(60)), UUID(uid(61)), UUID(uid(62))
    cfg["staff"] = [
        {"staffId": uid(60), "employeeNumber": None, "employmentType": "FT", "name": "共用甲", "roleIds": [r1, r2], "availableWeekly": deepcopy(mon_abc)},
        {"staffId": uid(61), "employeeNumber": None, "employmentType": "FT", "name": "純兒乙", "roleIds": [r2], "availableWeekly": deepcopy(mon_abc)},
        {"staffId": uid(62), "employeeNumber": None, "employmentType": "FT", "name": "值班丙", "roleIds": [r1, r2], "availableWeekly": deepcopy(mon_abc)},
    ]
    three_offs = [{"date": d, "kind": "FULL_OFF", "offShiftIds": []} for d in ("2026-02-09", "2026-02-16", "2026-02-23")]
    cfg["requests"] = [
        {"staffId": uid(60), "submissionState": "SUBMITTED", "days": deepcopy(three_offs)},
        {"staffId": uid(61), "submissionState": "SUBMITTED", "days": deepcopy(three_offs)},
        {"staffId": uid(62), "submissionState": "SUBMITTED", "days": deepcopy(three_offs)},
    ]
    mi = build_month_input(
        cfg,
        seed=0,
        selected_rests={p_a: [date(2026, 2, 2)], p_b: [date(2026, 2, 2)], p_c: []},
    ) if False else None
    # p_c needs 1 pre-rest too if 3 FULL_OFF; give p_c 4 FULL_OFF? Only 4 Mondays; give p_c PARTIAL_OFF on 2/2 (off C -> req A,B) so p_c has 0 pre-rest!
    cfg["requests"][2]["days"].append({"date": "2026-02-02", "kind": "PARTIAL_OFF", "offShiftIds": [s_c]})
    mi = build_month_input(cfg, seed=0, selected_rests={p_a: [date(2026, 2, 2)], p_b: [date(2026, 2, 2)], p_c: []})
    u_a, u_b, u_c, u_r1, u_r2 = UUID(s_a), UUID(s_b), UUID(s_c), UUID(r1), UUID(r2)
    # Normal on 2/2: p_c takes A(R2) and B(R2) -> R2 max=1 is ALREADY SATURATED on A and B, while C has R2=0!
    normal_actual = (
        Assignment(p_c, date(2026, 2, 2), u_a, u_r2),
        Assignment(p_c, date(2026, 2, 2), u_b, u_r2),
    )
    res = backfill_normal_snapshot(mi, normal_actual, seed=0)
    assert not final_violations(mi, res.normal_snapshot, res.final_snapshot)

    # 1) Staff A (p_a) has all 3 non-overlapping shifts A, B, C with shortfall, yet MUST stop at max_shifts == 2!
    a_bf = [x for x in res.final_snapshot.backfill_assignments if x.staff_id == p_a]
    assert len(a_bf) == 2
    assert all(x.role_id == u_r1 for x in a_bf if x.shift_id in (u_a, u_b))  # R2 saturated on A & B!
    # 2) Staff B (R2-only) CANNOT backfill A or B (R2 max=1 saturated!), so Staff B can ONLY take C(R2) (SINGLE)!
    b_bf = [x for x in res.final_snapshot.backfill_assignments if x.staff_id == p_b]
    assert b_bf == [Assignment(p_b, date(2026, 2, 2), u_c, u_r2)]
    # 3) SHARED RemainingShortfall entries have role_id=None and counting_mode="SHARED".
    sf_feb2 = [s for s in res.final_snapshot.remaining_shortfalls if s.date == date(2026, 2, 2)]
    assert sf_feb2 and all(s.role_id is None and s.counting_mode == "SHARED" for s in sf_feb2)


def test_zero_capacity_staff_backfill_and_normal_vs_final_singles(artificial):
    # Required review fix:
    # 1) Zero-capacity FT staff (1 open day in month which is their 1 SYSTEM_PRE_REST day -> capacity=0, normal=0)
    #    backfilled on that pre-rest day -> final_minutes > 0, normal_minutes == 0, normal_ratio is None!
    # 2) Voluntary PARTIAL_OFF single stays 0 in both normal_singles & final_singles, whereas partial backfill
    #    increases final_singles by +1 while normal_singles remains 0.
    s_a, s_b = uid(1), uid(6)
    r1 = uid(2)
    cfg = _backfill_base_config(
        artificial,
        month="2026-02",
        open_weekdays=[1],
        closed_weekdays=[0],
        closed_dates=["2026-02-09", "2026-02-16", "2026-02-23"],  # ONLY 2026-02-02 open!
    )
    cfg["shifts"] = cfg["shifts"][:2]
    mon_ab = [{"weekday": 1, "shiftIds": [s_a, s_b]}]
    cfg["calendar"]["weeklyOpen"] = deepcopy(mon_ab)
    cfg["roles"] = [{"roleId": r1, "name": "骨科", "weeklyOpen": deepcopy(mon_ab)}]
    cfg["coverage"] = {
        "countingMode": "INDEPENDENT",
        "slots": [
            {"weekday": 1, "shiftId": s_a, "roleId": r1, "targetCount": 2, "minimumFullTime": 1, "maximumCount": 2},
            {"weekday": 1, "shiftId": s_b, "roleId": r1, "targetCount": 1, "minimumFullTime": 0, "maximumCount": 2},
        ],
        "dailyDistinctMinimums": [],
    }
    cfg["roleBindings"] = {"extraRoleIds": [r1], "specialPairRoleId": None}
    cfg["comfortPolicy"] = {
        "applicableWeekdays": [1],
        "acTarget": 0,
        "otherLateTarget": 0,
        "earlyTarget": 0,
        "patternMapping": {"late": [], "early": [[s_a, s_b]], "combination": [], "other": []},
    }
    p_zero, p_vol = UUID(uid(70)), UUID(uid(71))
    cfg["staff"] = [
        {"staffId": uid(70), "employeeNumber": None, "employmentType": "FT", "name": "零容預休甲", "roleIds": [r1], "availableWeekly": deepcopy(mon_ab)},
        {"staffId": uid(71), "employeeNumber": None, "employmentType": "FT", "name": "自願單節乙", "roleIds": [r1], "availableWeekly": deepcopy(mon_ab)},
    ]
    # p_zero has 1 open day (2/2) and allowance=4 days -> 1 pre-rest on 2/2 -> capacity = 480 - 480 = 0!
    # p_vol takes PARTIAL_OFF (off B -> required A) on 2/2 -> voluntary single A!
    cfg["requests"] = [
        {"staffId": uid(71), "submissionState": "SUBMITTED", "days": [{"date": "2026-02-02", "kind": "PARTIAL_OFF", "offShiftIds": [s_b]}]},
    ]
    cfg["coverage"]["slots"][1]["targetCount"] = 0
    mi = build_month_input(cfg, seed=0)
    assert mi.rest_plans[p_zero].capacity_minutes == 0
    assert mi.rest_plans[p_zero].rest_dates == (date(2026, 2, 2),)
    u_a, u_b, u_r1 = UUID(s_a), UUID(s_b), UUID(r1)
    normal_actual = (Assignment(p_vol, date(2026, 2, 2), u_a, u_r1),)
    res = backfill_normal_snapshot(mi, normal_actual)
    assert not final_violations(mi, res.normal_snapshot, res.final_snapshot)

    summaries = {s.staff_id: s for s in res.final_snapshot.staff_summaries}
    assert summaries[p_zero].capacity_minutes == 0
    assert summaries[p_zero].normal_minutes == 0
    assert summaries[p_zero].backfill_minutes == 240
    assert summaries[p_zero].final_minutes == 240
    assert summaries[p_zero].normal_ratio is None
    assert summaries[p_zero].normal_singles == 0
    assert summaries[p_zero].final_singles == 1
    assert summaries[p_vol].normal_singles == 0
    assert summaries[p_vol].final_singles == 0


def test_final_violations_catches_unopened_cell_unknown_shift_metadata_tamper_and_inconsistent_normal_result(artificial):
    # Critical #1 + Required #1 + Required #2:
    # 1) Backfill onto a role NOT open on that shift -> caught (BACKFILL_UNOPENED_CELL)!
    # 2) Backfill with unknown shift_id -> returns violation (BACKFILL_UNKNOWN_SHIFT) without KeyError crash!
    # 3) Direct backfill_normal_snapshot derives role_closures automatically when role_closures=None!
    # 4) Tampering remaining_shortfalls, pre_rest_traces, backfill_steps, traced_assignments, final_saturday_pair_count,
    #    normal_snapshot.weekly_targets, normal_snapshot.role_closures, BACKFILL_EXCEEDS_TARGET, BACKFILL_CLOSED_ROLE -> ALL caught!
    # 5) Passing a tampered NormalMonthOptimizationResult to apply_month_backfill() raises ValueError!
    s_a, s_b = uid(1), uid(6)
    r1, r2 = uid(2), uid(3)
    cfg = _backfill_base_config(
        artificial,
        month="2026-02",
        open_weekdays=[1],
        closed_weekdays=[0],
        closed_dates=["2026-02-09", "2026-02-16", "2026-02-23"],
    )
    cfg["shifts"] = cfg["shifts"][:2]
    mon_ab = [{"weekday": 1, "shiftIds": [s_a, s_b]}]
    mon_a = [{"weekday": 1, "shiftIds": [s_a]}]
    cfg["calendar"]["weeklyOpen"] = deepcopy(mon_ab)
    # R1 open on A & B; R2 open ONLY on A (NOT on B!).
    cfg["roles"] = [
        {"roleId": r1, "name": "骨科", "weeklyOpen": deepcopy(mon_ab)},
        {"roleId": r2, "name": "兒童", "weeklyOpen": deepcopy(mon_a)},
    ]
    cfg["coverage"] = {
        "countingMode": "SHARED",
        "slots": [
            {
                "weekday": 1,
                "shiftId": s_a,
                "targetCount": 2,
                "minimumFullTime": 1,
                "maximumCount": 3,
                "roleRequirements": [
                    {"roleId": r1, "minimumCount": 0, "maximumCount": 3},
                    {"roleId": r2, "minimumCount": 0, "maximumCount": 1},
                ],
            },
            {
                "weekday": 1,
                "shiftId": s_b,
                "targetCount": 2,
                "minimumFullTime": 0,
                "maximumCount": 3,
                "roleRequirements": [
                    {"roleId": r1, "minimumCount": 0, "maximumCount": 3},
                ],
            },
        ],
        "dailyDistinctMinimums": [],
    }
    cfg["roleBindings"] = {"extraRoleIds": [r1, r2], "specialPairRoleId": None}
    cfg["comfortPolicy"] = {
        "applicableWeekdays": [],
        "acTarget": 0,
        "otherLateTarget": 0,
        "earlyTarget": 0,
        "patternMapping": {"late": [], "early": [[s_a, s_b]], "combination": [], "other": []},
    }
    p_x, p_y = UUID(uid(80)), UUID(uid(81))
    cfg["staff"] = [
        {"staffId": uid(80), "employeeNumber": None, "employmentType": "FT", "name": "雙職甲", "roleIds": [r1, r2], "availableWeekly": deepcopy(mon_ab)},
        {"staffId": uid(81), "employeeNumber": None, "employmentType": "FT", "name": "值班乙", "roleIds": [r1, r2], "availableWeekly": deepcopy(mon_ab)},
    ]
    cfg["requests"] = [
        {"staffId": uid(81), "submissionState": "SUBMITTED", "days": [{"date": "2026-02-02", "kind": "PARTIAL_OFF", "offShiftIds": [s_b]}]},
    ]
    mi = build_month_input(cfg, seed=0)
    u_a, u_b, u_r1, u_r2 = UUID(s_a), UUID(s_b), UUID(r1), UUID(r2)
    normal_actual = (Assignment(p_y, date(2026, 2, 2), u_a, u_r1),)
    res = backfill_normal_snapshot(mi, normal_actual)
    assert not final_violations(mi, res.normal_snapshot, res.final_snapshot)

    # Critical #1a: Tamper backfill onto (Mon B, R2) which is NOT an open cell for R2 -> MUST be caught!
    bad_cell_row = Assignment(p_x, date(2026, 2, 2), u_b, u_r2)
    bad_cell = replace(
        res.final_snapshot,
        assignments=(*normal_actual, bad_cell_row),
        backfill_assignments=(bad_cell_row,),
    )
    assert any("BACKFILL_UNOPENED_CELL" in e for e in final_violations(mi, res.normal_snapshot, bad_cell))

    # Critical #1b: Tamper backfill with an unknown shift_id -> MUST return violation without KeyError!
    unknown_shift_row = Assignment(p_x, date(2026, 2, 2), UUID(uid(999)), u_r1)
    bad_shift = replace(
        res.final_snapshot,
        assignments=(*normal_actual, unknown_shift_row),
        backfill_assignments=(unknown_shift_row,),
    )
    errs_unknown = final_violations(mi, res.normal_snapshot, bad_shift)
    assert any("BACKFILL_UNKNOWN_SHIFT" in e for e in errs_unknown)

    # Required #1: Tamper metadata deliverables -> ALL caught!
    assert any("REMAINING_SHORTFALLS_MISMATCH" in e for e in final_violations(mi, res.normal_snapshot, replace(res.final_snapshot, remaining_shortfalls=())))
    assert any("PRE_REST_TRACES_MISMATCH" in e for e in final_violations(mi, res.normal_snapshot, replace(res.final_snapshot, pre_rest_traces=())))
    assert any("FINAL_SATURDAY_PAIR_MISMATCH" in e for e in final_violations(mi, res.normal_snapshot, replace(res.final_snapshot, final_saturday_pair_count=99)))
    assert any("BACKFILL_STEPS_MISMATCH" in e for e in final_violations(mi, res.normal_snapshot, replace(res.final_snapshot, backfill_steps=())))
    bad_trace_target = replace(
        res.final_snapshot,
        traced_assignments=tuple(
            replace(t, shift_id=u_b) if t.source == "EXTRA_BACKFILL" and t.shift_id == u_a else t
            for t in res.final_snapshot.traced_assignments
        ),
    )
    assert any("INVALID_BACKFILL_TRACE" in e for e in final_violations(mi, res.normal_snapshot, bad_trace_target))
    bad_wt = replace(res.normal_snapshot, weekly_targets=replace(res.normal_snapshot.weekly_targets, weeks=(99,)))
    assert any("NORMAL_WEEKLY_TARGETS_MISMATCH" in e for e in final_violations(mi, bad_wt, res.final_snapshot))

    # Required #2a: Direct backfill_normal_snapshot auto-derives role_closures when role_closures is omitted!
    cfg_rc = deepcopy(cfg)
    cfg_rc["fixedAssignments"] = [
        {"templateId": uid(91), "weekday": 1, "shiftId": s_a, "roleId": r2, "staffId": uid(80), "allowSubstitution": False},
    ]
    # Make p_x FULL_OFF on 2/2 so (2/2, A, R2) is CLOSED!
    cfg_rc["requests"].append({"staffId": uid(80), "submissionState": "SUBMITTED", "days": [{"date": "2026-02-02", "kind": "FULL_OFF", "offShiftIds": []}]})
    mi_rc = build_month_input(cfg_rc, seed=0)
    res_rc = backfill_normal_snapshot(mi_rc, normal_actual)
    assert len(res_rc.normal_snapshot.role_closures) == 1
    assert res_rc.normal_snapshot.role_closures[0].role_id == u_r2
    assert any("ROLE_CLOSURES_MISMATCH" in e for e in final_violations(mi_rc, replace(res_rc.normal_snapshot, role_closures=()), res_rc.final_snapshot))

    # Required #2b: Tampered NormalMonthOptimizationResult passed to apply_month_backfill raises ValueError!
    norm_res = optimize_normal_month(cfg, seed=0, total_budget_seconds=10.0)
    tampered_norm = replace(norm_res, score=(999, *norm_res.score[1:]))
    with pytest.raises(ValueError, match="normal_result"):
        apply_month_backfill(tampered_norm)


# ---------------------------------------------------------------------------
# Option A (CPF-REQ-024..026): Backfill weekly-target upper-bound guardrail
# ---------------------------------------------------------------------------


def _make_weekly_guardrail_config(
    *,
    month: str = "2026-12",
    include_saturday: bool = False,
    fixed_four_late_mon_thu: bool = False,
) -> tuple[dict, UUID, UUID, UUID, UUID, UUID, UUID]:
    """Minimal 2-FT week fixture with standard clinic comfort targets (1 AC, 2 other late, 2 early)."""
    s_a, s_b, s_c = uid(910), uid(911), uid(912)
    r_ortho = uid(920)
    p1, p2 = uid(930), uid(931)

    open_wds = [1, 2, 3, 4, 5, 6] if include_saturday else [1, 2, 3, 4, 5]
    closed_wds = [0] if include_saturday else [0, 6]
    weekly_open = [{"weekday": wd, "shiftIds": [s_a, s_b, s_c]} for wd in (1, 2, 3, 4, 5)]
    if include_saturday:
        weekly_open.append({"weekday": 6, "shiftIds": [s_a, s_b]})

    slots = []
    for wd in (1, 2, 3, 4, 5):
        for sid in (s_a, s_b, s_c):
            slots.append(
                {
                    "weekday": wd,
                    "shiftId": sid,
                    "targetCount": 2,
                    "minimumFullTime": 0,
                    "maximumCount": 2,
                    "roleId": r_ortho,
                }
            )
    if include_saturday:
        for sid in (s_a, s_b):
            slots.append(
                {
                    "weekday": 6,
                    "shiftId": sid,
                    "targetCount": 2,
                    "minimumFullTime": 0,
                    "maximumCount": 2,
                    "roleId": r_ortho,
                }
            )

    fixed_assignments = []
    if fixed_four_late_mon_thu:
        for idx, wd in enumerate((1, 2, 3, 4), start=1):
            fixed_assignments.append(
                {
                    "templateId": uid(940 + idx),
                    "weekday": wd,
                    "shiftId": s_c,
                    "roleId": r_ortho,
                    "staffId": p1,
                    "allowSubstitution": False,
                }
            )

    cfg = {
        "schemaVersion": 1,
        "calendar": {"timezone": "Asia/Taipei", "closedWeekdays": closed_wds, "weeklyOpen": weekly_open},
        "shifts": [
            {"shiftId": s_a, "name": "早", "startTime": "08:00", "endTime": "12:00", "paidMinutes": 240},
            {"shiftId": s_b, "name": "午", "startTime": "13:30", "endTime": "17:30", "paidMinutes": 240},
            {"shiftId": s_c, "name": "晚", "startTime": "17:30", "endTime": "21:30", "paidMinutes": 240},
        ],
        "roles": [{"roleId": r_ortho, "name": "骨科", "weeklyOpen": deepcopy(weekly_open)}],
        "coverage": {"countingMode": "INDEPENDENT", "slots": slots, "dailyDistinctMinimums": []},
        "staff": [
            {
                "staffId": p1,
                "employeeNumber": None,
                "employmentType": "FT",
                "name": "正職甲",
                "roleIds": [r_ortho],
                "availableWeekly": deepcopy(weekly_open),
            },
            {
                "staffId": p2,
                "employeeNumber": None,
                "employmentType": "FT",
                "name": "正職乙",
                "roleIds": [r_ortho],
                "availableWeekly": deepcopy(weekly_open),
            },
        ],
        "fixedAssignments": fixed_assignments,
        "period": {"month": month, "closedDates": []},
        "requests": [
            {"staffId": p1, "submissionState": "SUBMITTED", "days": []},
            {"staffId": p2, "submissionState": "SUBMITTED", "days": []},
        ],
        "mode": "COMFORT",
        "roleBindings": {"extraRoleIds": [r_ortho], "specialPairRoleId": None},
        "comfortPolicy": {
            "applicableWeekdays": [1, 2, 3, 4, 5],
            "acTarget": 1,
            "otherLateTarget": 2,
            "earlyTarget": 2,
            "patternMapping": {
                "late": [[s_a, s_c], [s_b, s_c], [s_c]],
                "early": [[s_a, s_b], [s_a], [s_b]],
                "combination": [s_a, s_c],
                "other": [[s_b, s_c], [s_a, s_b]],
            },
        },
        "presentation": {
            "roleTextColors": {},
            "sourceColors": {
                "personal": "#cfe2f3",
                "systemRest": "#d9ead3",
                "extra": "#d9ead3",
                "roleClosure": "#f4cccc",
                "clinicClosure": "#d9d9d9",
            },
        },
    }
    return cfg, UUID(s_a), UUID(s_b), UUID(s_c), UUID(r_ortho), UUID(p1), UUID(p2)


def _baseline_normal_rows_for_month(
    mi,
    *,
    p1: UUID,
    p2: UUID,
    u_a: UUID,
    u_b: UUID,
    u_c: UUID,
    u_r: UUID,
    p1_week_patterns: dict[date, tuple[UUID, ...]],
    p2_overrides: dict[date, tuple[UUID, ...]] | None = None,
) -> tuple[tuple[Assignment, ...], tuple[Assignment, ...]]:
    """Construct legal in-month actual and boundary virtual assignments for every non-off/non-rest day."""
    p1_rests = frozenset(mi.rest_plans[p1].rest_dates)
    p2_rests = frozenset(mi.rest_plans[p2].rest_dates)
    p2_overrides = p2_overrides or {}
    actual: list[Assignment] = []
    virtual: list[Assignment] = []
    for d in mi.days:
        if d.counts_for_month_metrics:
            for sid, rests, overrides in ((p1, p1_rests, p1_week_patterns), (p2, p2_rests, p2_overrides)):
                if d.date in rests:
                    continue
                avail = d.available.get(sid, frozenset()) - d.off.get(sid, frozenset())
                if not avail:
                    continue
                pats = overrides.get(d.date, (u_a, u_b))
                for sh in pats:
                    actual.append(Assignment(sid, d.date, sh, u_r))
        elif d.virtual_weekly is not None:
            for sid in (p1, p2):
                fixed_shifts = [f.shift_id for f in d.weekly_pattern_fixed if f.staff_id == sid]
                if fixed_shifts:
                    chosen = tuple(dict.fromkeys([*fixed_shifts, u_b if u_b not in fixed_shifts else u_a]))[:2]
                else:
                    chosen = (u_a, u_b)
                for sh in chosen:
                    if sh in d.weekly_pattern_open_shifts:
                        virtual.append(Assignment(sid, d.date, sh, u_r))
    return tuple(actual), tuple(virtual)


def test_backfill_weekly_target_guardrail_blocks_fourth_late_and_picks_early_double():
    """CPF-REQ-024/025/026: When a staff already has 3 late + 1 early in a week, backfill never creates a 4th late day."""
    cfg, u_a, u_b, u_c, u_r, p1, p2 = _make_weekly_guardrail_config(month="2026-12", include_saturday=True)
    # 2026-12: 4 Sat + 4 Sun - 4 Sun closed = 4 days allowance (32h). Give p1 3 full-offs (24h) -> 1 system pre-rest (8h) on Fri 12/11.
    # Give p2 4 full-offs (32h) -> 0 system pre-rests.
    cfg["requests"][0]["days"] = [
        {"date": "2026-12-05", "kind": "FULL_OFF", "offShiftIds": []},
        {"date": "2026-12-19", "kind": "FULL_OFF", "offShiftIds": []},
        {"date": "2026-12-26", "kind": "FULL_OFF", "offShiftIds": []},
    ]
    cfg["requests"][1]["days"] = [
        {"date": "2026-12-05", "kind": "FULL_OFF", "offShiftIds": []},
        {"date": "2026-12-12", "kind": "FULL_OFF", "offShiftIds": []},
        {"date": "2026-12-19", "kind": "FULL_OFF", "offShiftIds": []},
        {"date": "2026-12-26", "kind": "FULL_OFF", "offShiftIds": []},
    ]
    mi = build_month_input(cfg, seed=0, selected_rests={p1: [date(2026, 12, 11)], p2: []})

    # Week of 2026-12-07..11: p1 works 3 late (12/7 AC, 12/8 BC, 12/9 BC) + 1 early (12/10 AB), pre-rest on 12/11.
    p1_week = {
        date(2026, 12, 7): (u_a, u_c),
        date(2026, 12, 8): (u_b, u_c),
        date(2026, 12, 9): (u_b, u_c),
        date(2026, 12, 10): (u_a, u_b),
    }

    # Case 1: On Fri, targetCount=1 (maximumCount=2) for A and B, targetCount=2 for C; p2 works A+B -> ONLY C has shortfall on 12/11!
    cfg_only_c = deepcopy(cfg)
    for slot in cfg_only_c["coverage"]["slots"]:
        if slot["weekday"] == 5 and slot["shiftId"] in (str(u_a), str(u_b)):
            slot["targetCount"] = 1
            slot["maximumCount"] = 2
    mi_only_c = build_month_input(cfg_only_c, seed=0, selected_rests={p1: [date(2026, 12, 11)], p2: []})
    normal_only_c, virt_only_c = _baseline_normal_rows_for_month(
        mi_only_c, p1=p1, p2=p2, u_a=u_a, u_b=u_b, u_c=u_c, u_r=u_r, p1_week_patterns=p1_week
    )
    res_only_c = backfill_normal_snapshot(mi_only_c, normal_only_c, virt_only_c, seed=7)
    assert res_only_c.validation_errors == ()
    # MUST NOT backfill C on 12/11 because p1 already has 3 late days in that week!
    assert res_only_c.final_snapshot.backfill_assignments == ()
    assert res_only_c.final_snapshot.pre_rest_traces[0].status == "UNFILLED"

    # Case 2: On 2026-12-11, A, B, and C ALL have shortfalls (p2 works A+B with target=2 -> A gap=1, B gap=1, C gap=2).
    normal_abc, virt_abc = _baseline_normal_rows_for_month(
        mi, p1=p1, p2=p2, u_a=u_a, u_b=u_b, u_c=u_c, u_r=u_r, p1_week_patterns=p1_week
    )
    for test_seed in range(16):
        res_abc = backfill_normal_snapshot(mi, normal_abc, virt_abc, seed=test_seed)
        assert res_abc.validation_errors == ()
        bf_shifts = {a.shift_id for a in res_abc.final_snapshot.backfill_assignments}
        assert bf_shifts == {u_a, u_b}, f"seed={test_seed} picked {bf_shifts} instead of early double A+B"


def test_backfill_weekly_target_guardrail_allows_non_applicable_saturday_and_blocks_exceeded_normal():
    """Saturday (outside applicableWeekdays) remains backfillable; pre-existing >cap normal late count cannot grow."""
    # Part A: Saturday pre-rest backfill is NOT blocked even when Mon-Fri already hit 3 late + 2 early.
    cfg, u_a, u_b, u_c, u_r, p1, p2 = _make_weekly_guardrail_config(month="2026-12", include_saturday=True)
    cfg["requests"][0]["days"] = [
        {"date": "2026-12-05", "kind": "FULL_OFF", "offShiftIds": []},
        {"date": "2026-12-19", "kind": "FULL_OFF", "offShiftIds": []},
        {"date": "2026-12-26", "kind": "FULL_OFF", "offShiftIds": []},
    ]
    cfg["requests"][1]["days"] = [
        {"date": "2026-12-05", "kind": "FULL_OFF", "offShiftIds": []},
        {"date": "2026-12-19", "kind": "FULL_OFF", "offShiftIds": []},
        {"date": "2026-12-26", "kind": "FULL_OFF", "offShiftIds": []},
        {"date": "2026-12-01", "kind": "FULL_OFF", "offShiftIds": []},
    ]
    mi_sat = build_month_input(cfg, seed=0, selected_rests={p1: [date(2026, 12, 12)], p2: []})
    p1_full_week = {
        date(2026, 12, 7): (u_a, u_c),
        date(2026, 12, 8): (u_b, u_c),
        date(2026, 12, 9): (u_b, u_c),
        date(2026, 12, 10): (u_a, u_b),
        date(2026, 12, 11): (u_a, u_b),
    }
    normal_sat, virt_sat = _baseline_normal_rows_for_month(
        mi_sat, p1=p1, p2=p2, u_a=u_a, u_b=u_b, u_c=u_c, u_r=u_r, p1_week_patterns=p1_full_week
    )
    res_sat = backfill_normal_snapshot(mi_sat, normal_sat, virt_sat, seed=3)
    assert res_sat.validation_errors == ()
    assert {a.shift_id for a in res_sat.final_snapshot.backfill_assignments} == {u_a, u_b}
    assert all(a.date == date(2026, 12, 12) for a in res_sat.final_snapshot.backfill_assignments)

    # Part B: Normal schedule already has 4 fixed late days (Mon-Thu) > cap 3 -> Fri backfill MUST pick A+B, never C!
    cfg_over, u_a, u_b, u_c, u_r, p1, p2 = _make_weekly_guardrail_config(
        month="2026-12", include_saturday=True, fixed_four_late_mon_thu=True
    )
    cfg_over["requests"][0]["days"] = [
        {"date": "2026-12-05", "kind": "FULL_OFF", "offShiftIds": []},
        {"date": "2026-12-19", "kind": "FULL_OFF", "offShiftIds": []},
        {"date": "2026-12-26", "kind": "FULL_OFF", "offShiftIds": []},
    ]
    cfg_over["requests"][1]["days"] = [
        {"date": "2026-12-05", "kind": "FULL_OFF", "offShiftIds": []},
        {"date": "2026-12-12", "kind": "FULL_OFF", "offShiftIds": []},
        {"date": "2026-12-19", "kind": "FULL_OFF", "offShiftIds": []},
        {"date": "2026-12-26", "kind": "FULL_OFF", "offShiftIds": []},
    ]
    mi_over = build_month_input(cfg_over, seed=0, selected_rests={p1: [date(2026, 12, 11)], p2: []})
    p1_four_late = {
        d.date: (u_b, u_c)
        for d in mi_over.in_month_days
        if d.counts_for_month_metrics and d.weekday in (1, 2, 3, 4)
    }
    normal_over, virt_over = _baseline_normal_rows_for_month(
        mi_over, p1=p1, p2=p2, u_a=u_a, u_b=u_b, u_c=u_c, u_r=u_r, p1_week_patterns=p1_four_late
    )
    res_over = backfill_normal_snapshot(mi_over, normal_over, virt_over, seed=5)
    assert res_over.validation_errors == ()
    assert {a.shift_id for a in res_over.final_snapshot.backfill_assignments} == {u_a, u_b}

    # Part B2: With 4 fixed late days > cap 3 and ONLY C shortfall on 12/11 -> MUST stay UNFILLED,
    # and tampering a 5th late day MUST be rejected by final_violations!
    cfg_over_c = deepcopy(cfg_over)
    for slot in cfg_over_c["coverage"]["slots"]:
        if slot["weekday"] == 5 and slot["shiftId"] in (str(u_a), str(u_b)):
            slot["targetCount"] = 1
            slot["maximumCount"] = 2
    mi_over_c = build_month_input(cfg_over_c, seed=0, selected_rests={p1: [date(2026, 12, 11)], p2: []})
    normal_over_c, virt_over_c = _baseline_normal_rows_for_month(
        mi_over_c, p1=p1, p2=p2, u_a=u_a, u_b=u_b, u_c=u_c, u_r=u_r, p1_week_patterns=p1_four_late
    )
    res_over_c = backfill_normal_snapshot(mi_over_c, normal_over_c, virt_over_c, seed=5)
    assert res_over_c.validation_errors == ()
    assert res_over_c.final_snapshot.backfill_assignments == ()
    assert res_over_c.final_snapshot.pre_rest_traces[0].status == "UNFILLED"

    bad_fifth_late = Assignment(p1, date(2026, 12, 11), u_c, u_r)
    tampered_fifth = replace(
        res_over_c.final_snapshot,
        assignments=tuple(
            sorted((*normal_over_c, bad_fifth_late), key=lambda a: (a.date, str(a.shift_id), str(a.role_id), str(a.staff_id)))
        ),
        backfill_assignments=(bad_fifth_late,),
    )
    assert "BACKFILL_EXCEEDS_WEEKLY_TARGET" in final_violations(mi_over_c, res_over_c.normal_snapshot, tampered_fifth)


def test_final_violations_rejects_backfill_exceeding_weekly_target():
    """Independent validator catches any FinalSnapshot whose backfill pushes a staff over weekly targets."""
    cfg, u_a, u_b, u_c, u_r, p1, p2 = _make_weekly_guardrail_config(month="2026-12", include_saturday=True)
    for slot in cfg["coverage"]["slots"]:
        if slot["weekday"] == 5 and slot["shiftId"] in (str(u_a), str(u_b)):
            slot["targetCount"] = 1
            slot["maximumCount"] = 2
    cfg["requests"][0]["days"] = [
        {"date": "2026-12-05", "kind": "FULL_OFF", "offShiftIds": []},
        {"date": "2026-12-19", "kind": "FULL_OFF", "offShiftIds": []},
        {"date": "2026-12-26", "kind": "FULL_OFF", "offShiftIds": []},
    ]
    cfg["requests"][1]["days"] = [
        {"date": "2026-12-05", "kind": "FULL_OFF", "offShiftIds": []},
        {"date": "2026-12-12", "kind": "FULL_OFF", "offShiftIds": []},
        {"date": "2026-12-19", "kind": "FULL_OFF", "offShiftIds": []},
        {"date": "2026-12-26", "kind": "FULL_OFF", "offShiftIds": []},
    ]
    mi = build_month_input(cfg, seed=0, selected_rests={p1: [date(2026, 12, 11)], p2: []})
    p1_week = {
        date(2026, 12, 7): (u_a, u_c),
        date(2026, 12, 8): (u_b, u_c),
        date(2026, 12, 9): (u_b, u_c),
        date(2026, 12, 10): (u_a, u_b),
    }
    normal_rows, virt_rows = _baseline_normal_rows_for_month(
        mi, p1=p1, p2=p2, u_a=u_a, u_b=u_b, u_c=u_c, u_r=u_r, p1_week_patterns=p1_week
    )
    res = backfill_normal_snapshot(mi, normal_rows, virt_rows, seed=0)
    bad_row = Assignment(p1, date(2026, 12, 11), u_c, u_r)
    tampered_final = replace(
        res.final_snapshot,
        assignments=tuple(sorted((*normal_rows, bad_row), key=lambda a: (a.date, str(a.shift_id), str(a.role_id), str(a.staff_id)))),
        backfill_assignments=(bad_row,),
    )
    errs = final_violations(mi, res.normal_snapshot, tampered_final)
    assert "BACKFILL_EXCEEDS_WEEKLY_TARGET" in errs


def test_backfill_equal_hours_prefers_deficit_reducing_pattern():
    """CPF-REQ-025: When AC, BC, AB are all legal at equal hours, AC (deficit_gain=2) beats BC/AB (deficit_gain=1)."""
    cfg, u_a, u_b, u_c, u_r, p1, p2 = _make_weekly_guardrail_config(month="2026-12", include_saturday=True)
    # p1 takes 12/10 FULL_OFF + 12/05, 12/19 FULL_OFF (24h personal -> 1 system pre-rest on Fri 12/11).
    cfg["requests"][0]["days"] = [
        {"date": "2026-12-05", "kind": "FULL_OFF", "offShiftIds": []},
        {"date": "2026-12-10", "kind": "FULL_OFF", "offShiftIds": []},
        {"date": "2026-12-19", "kind": "FULL_OFF", "offShiftIds": []},
    ]
    cfg["requests"][1]["days"] = [
        {"date": "2026-12-05", "kind": "FULL_OFF", "offShiftIds": []},
        {"date": "2026-12-12", "kind": "FULL_OFF", "offShiftIds": []},
        {"date": "2026-12-19", "kind": "FULL_OFF", "offShiftIds": []},
        {"date": "2026-12-26", "kind": "FULL_OFF", "offShiftIds": []},
    ]
    mi = build_month_input(cfg, seed=0, selected_rests={p1: [date(2026, 12, 11)], p2: []})
    # Week 2 normal for p1: 2 late (BC, BC), 0 AC, 1 early (AB) -> all 3 doubles (AC, BC, AB) are within caps!
    # AC reduces BOTH late and AC deficits (deficit_gain=2) vs BC/AB (deficit_gain=1).
    p1_week = {
        date(2026, 12, 7): (u_b, u_c),
        date(2026, 12, 8): (u_b, u_c),
        date(2026, 12, 9): (u_a, u_b),
    }
    normal_rows, virt_rows = _baseline_normal_rows_for_month(
        mi, p1=p1, p2=p2, u_a=u_a, u_b=u_b, u_c=u_c, u_r=u_r, p1_week_patterns=p1_week
    )
    for test_seed in range(16):
        res = backfill_normal_snapshot(mi, normal_rows, virt_rows, seed=test_seed)
        assert res.validation_errors == ()
        bf_shifts = {a.shift_id for a in res.final_snapshot.backfill_assignments}
        assert bf_shifts == {u_a, u_c}, f"seed={test_seed} picked {bf_shifts} instead of deficit_gain=2 AC"


def test_backfill_enforces_ac_and_early_caps_independently():
    """CPF-REQ-024: cap_ac and cap_early each independently block backfill and fail final_violations if tampered."""
    cfg, u_a, u_b, u_c, u_r, p1, p2 = _make_weekly_guardrail_config(month="2026-12", include_saturday=True)
    cfg["requests"][0]["days"] = [
        {"date": "2026-12-05", "kind": "FULL_OFF", "offShiftIds": []},
        {"date": "2026-12-19", "kind": "FULL_OFF", "offShiftIds": []},
        {"date": "2026-12-26", "kind": "FULL_OFF", "offShiftIds": []},
    ]
    cfg["requests"][1]["days"] = [
        {"date": "2026-12-05", "kind": "FULL_OFF", "offShiftIds": []},
        {"date": "2026-12-12", "kind": "FULL_OFF", "offShiftIds": []},
        {"date": "2026-12-19", "kind": "FULL_OFF", "offShiftIds": []},
        {"date": "2026-12-26", "kind": "FULL_OFF", "offShiftIds": []},
    ]
    mi = build_month_input(cfg, seed=0, selected_rests={p1: [date(2026, 12, 11)], p2: []})

    # Week 2 normal for p1: 2 late (AC + BC), 1 AC (AT CAP!), 2 early (AB + AB, AT CAP!).
    # On 12/11 with A, B, C shortfalls: AC blocked by cap_ac=1, AB blocked by cap_early=2 -> MUST pick BC!
    p1_ac_and_early_full = {
        date(2026, 12, 7): (u_a, u_c),
        date(2026, 12, 8): (u_b, u_c),
        date(2026, 12, 9): (u_a, u_b),
        date(2026, 12, 10): (u_a, u_b),
    }
    normal_rows, virt_rows = _baseline_normal_rows_for_month(
        mi, p1=p1, p2=p2, u_a=u_a, u_b=u_b, u_c=u_c, u_r=u_r, p1_week_patterns=p1_ac_and_early_full
    )
    for test_seed in range(16):
        res = backfill_normal_snapshot(mi, normal_rows, virt_rows, seed=test_seed)
        assert res.validation_errors == ()
        bf_shifts = {a.shift_id for a in res.final_snapshot.backfill_assignments}
        assert bf_shifts == {u_b, u_c}, f"seed={test_seed} picked {bf_shifts} instead of BC"

    # Tampering AC (violates cap_ac=1) or AB (violates cap_early=2) MUST trigger BACKFILL_EXCEEDS_WEEKLY_TARGET!
    res_base = backfill_normal_snapshot(mi, normal_rows, virt_rows, seed=0)
    for bad_pair in ((u_a, u_c), (u_a, u_b)):
        bad_rows = tuple(Assignment(p1, date(2026, 12, 11), sh, u_r) for sh in bad_pair)
        tampered = replace(
            res_base.final_snapshot,
            assignments=tuple(
                sorted((*normal_rows, *bad_rows), key=lambda a: (a.date, str(a.shift_id), str(a.role_id), str(a.staff_id)))
            ),
            backfill_assignments=bad_rows,
        )
        assert "BACKFILL_EXCEEDS_WEEKLY_TARGET" in final_violations(mi, res_base.normal_snapshot, tampered)

    # When C is full (only A and B have shortfalls) and early is already at cap 2 -> MUST remain UNFILLED!
    cfg_only_ab = deepcopy(cfg)
    for slot in cfg_only_ab["coverage"]["slots"]:
        if slot["weekday"] == 5 and slot["shiftId"] == str(u_c):
            slot["targetCount"] = 1
            slot["maximumCount"] = 2
    mi_only_ab = build_month_input(cfg_only_ab, seed=0, selected_rests={p1: [date(2026, 12, 11)], p2: []})
    normal_ab, virt_ab = _baseline_normal_rows_for_month(
        mi_only_ab,
        p1=p1,
        p2=p2,
        u_a=u_a,
        u_b=u_b,
        u_c=u_c,
        u_r=u_r,
        p1_week_patterns=p1_ac_and_early_full,
        p2_overrides={date(2026, 12, 11): (u_c,)},
    )
    res_only_ab = backfill_normal_snapshot(mi_only_ab, normal_ab, virt_ab, seed=0)
    assert res_only_ab.validation_errors == ()
    assert res_only_ab.final_snapshot.backfill_assignments == ()
    assert res_only_ab.final_snapshot.pre_rest_traces[0].status == "UNFILLED"


def test_backfill_counts_special_closure_virtual_day_toward_weekly_cap():
    """CPF-REQ-016/017/024: Virtual SPECIAL_CLOSURE_SHORT_WEEK late day counts toward weekly cap in backfill & validation."""
    cfg, u_a, u_b, u_c, u_r, p1, p2 = _make_weekly_guardrail_config(month="2026-12", include_saturday=True)
    # Special clinic closure on Fri 2026-12-25 triggers SPECIAL_CLOSURE_SHORT_WEEK virtual expansion for 12/25!
    cfg["period"]["closedDates"] = ["2026-12-25"]
    cfg["requests"][0]["days"] = [
        {"date": "2026-12-05", "kind": "FULL_OFF", "offShiftIds": []},
        {"date": "2026-12-19", "kind": "FULL_OFF", "offShiftIds": []},
        {"date": "2026-12-26", "kind": "FULL_OFF", "offShiftIds": []},
    ]
    cfg["requests"][1]["days"] = [
        {"date": "2026-12-05", "kind": "FULL_OFF", "offShiftIds": []},
        {"date": "2026-12-12", "kind": "FULL_OFF", "offShiftIds": []},
        {"date": "2026-12-19", "kind": "FULL_OFF", "offShiftIds": []},
        {"date": "2026-12-26", "kind": "FULL_OFF", "offShiftIds": []},
    ]
    # Pre-rest on Thu 2026-12-24; in-month Mon-Wed has 2 late (12/21 AC, 12/22 BC) + 1 early (12/23 AB),
    # and virtual Fri 2026-12-25 has 1 late (BC) -> total normal late = 3 (AT CAP!).
    mi = build_month_input(cfg, seed=0, selected_rests={p1: [date(2026, 12, 24)], p2: []})
    p1_week4 = {
        date(2026, 12, 21): (u_a, u_c),
        date(2026, 12, 22): (u_b, u_c),
        date(2026, 12, 23): (u_a, u_b),
    }
    normal_rows, base_virt = _baseline_normal_rows_for_month(
        mi, p1=p1, p2=p2, u_a=u_a, u_b=u_b, u_c=u_c, u_r=u_r, p1_week_patterns=p1_week4
    )
    # Replace p1's virtual 2026-12-25 assignment with B+C (late) so week 4 has 3 late (2 in-month + 1 virtual).
    virt_rows = tuple(
        [
            a
            for a in base_virt
            if not (a.staff_id == p1 and a.date == date(2026, 12, 25))
        ]
        + [
            Assignment(p1, date(2026, 12, 25), u_b, u_r),
            Assignment(p1, date(2026, 12, 25), u_c, u_r),
        ]
    )

    # With A, B, C shortfalls on Thu 12/24 -> MUST pick early A+B (never BC or AC!) across all seeds.
    for test_seed in range(16):
        res = backfill_normal_snapshot(mi, normal_rows, virt_rows, seed=test_seed)
        assert res.validation_errors == ()
        bf_shifts = {a.shift_id for a in res.final_snapshot.backfill_assignments}
        assert bf_shifts == {u_a, u_b}, f"seed={test_seed} ignored virtual 12/25 late day and picked {bf_shifts}"

    # Tampering C onto Thu 12/24 -> MUST trigger BACKFILL_EXCEEDS_WEEKLY_TARGET in independent validator!
    res_base = backfill_normal_snapshot(mi, normal_rows, virt_rows, seed=0)
    bad_c = Assignment(p1, date(2026, 12, 24), u_c, u_r)
    tampered = replace(
        res_base.final_snapshot,
        assignments=tuple(
            sorted((*normal_rows, bad_c), key=lambda a: (a.date, str(a.shift_id), str(a.role_id), str(a.staff_id)))
        ),
        backfill_assignments=(bad_c,),
    )
    assert "BACKFILL_EXCEEDS_WEEKLY_TARGET" in final_violations(mi, res_base.normal_snapshot, tampered)




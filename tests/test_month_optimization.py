"""Full-month 19-component fairness optimization, weekly targets, and stop-condition tests (T16)."""

from copy import deepcopy
from datetime import date
from fractions import Fraction
from itertools import product
from uuid import UUID

import pytest

from ortools.sat.python import cp_model

from scheduling.domain import Assignment, Metrics
from scheduling.normal import solve_legal_normal_month
from scheduling.scoring import score
from scheduling.solver import (
    compute_weekly_targets,
    extract_month_metrics,
    optimize_normal_month,
    solve_candidates,
)
from scheduling.rest import build_month_input
from scheduling.validation import violations
from tests.conftest import make_month_config, uid


def _three_shift_month(
    artificial,
    *,
    month: str,
    open_weekdays: list[int],
    applicable_weekdays: list[int],
    closed_dates: list[str] = (),
    paid_minutes: tuple[int, int, int] = (180, 180, 180),
    ac_target: int = 1,
    other_late_target: int = 2,
    early_target: int = 2,
):
    cfg = make_month_config(
        artificial,
        month=month,
        open_weekdays=open_weekdays,
        applicable_weekdays=applicable_weekdays,
        closed_dates=closed_dates,
        ac_target=ac_target,
        other_late_target=other_late_target,
        early_target=early_target,
    )
    s_a, s_b, s_c = uid(1), uid(6), uid(7)
    for shift, mins in zip(cfg["shifts"], paid_minutes, strict=True):
        shift["paidMinutes"] = mins
    cfg["comfortPolicy"]["patternMapping"] = {
        "late": [[s_a, s_c], [s_b, s_c]],
        "early": [[s_a, s_b]],
        "combination": [s_a, s_c],
        "other": [[s_b, s_c], [s_a, s_b]],
    }
    return cfg


def test_weekly_targets_opportunities_excess_fixed_and_voluntary_singles(artificial):
    # CPF-REQ-012 / 013 / 014 / 015 / 020:
    # 2026-02 (Mon 2/2..Fri 2/6 is a complete in-month week with 5 applicable weekdays).
    # 5 FT staff with 5, 4, 3, 2, 1 workable weekdays in week 1 -> late targets 3,3,3,2,1; early 2,1,0,0,0.
    # 6th FT staff has no C availability -> AC opportunity = 0 -> AC target = 0.
    # 7th FT staff has zero capacity (no regular availability all month).
    cfg = _three_shift_month(
        artificial,
        month="2026-02",
        open_weekdays=[1, 2, 3, 4, 5],
        applicable_weekdays=[1, 2, 3, 4, 5],
    )
    s_a, s_b, s_c = uid(1), uid(6), uid(7)
    r1, r2 = uid(2), uid(3)
    weekly = deepcopy(cfg["calendar"]["weeklyOpen"])
    no_c_weekly = [{"weekday": w["weekday"], "shiftIds": [s_a, s_b]} for w in weekly]

    cfg["staff"] = [
        {"staffId": uid(10 + k), "employeeNumber": None, "employmentType": "FT", "name": f"正職{k}", "roleIds": [r1, r2], "availableWeekly": deepcopy(weekly)}
        for k in range(5)
    ] + [
        {"staffId": uid(15), "employeeNumber": None, "employmentType": "FT", "name": "無晚班資格", "roleIds": [r1], "availableWeekly": no_c_weekly},
        {"staffId": uid(16), "employeeNumber": None, "employmentType": "FT", "name": "零容量正職", "roleIds": [r1], "availableWeekly": []},
    ]
    # Give staff 10..14 progressively 0, 1, 2, 3, 4 FULL_OFF days in week 1 (2026-02-02..06).
    week1_dates = ["2026-02-02", "2026-02-03", "2026-02-04", "2026-02-05", "2026-02-06"]
    cfg["requests"] = [
        {
            "staffId": uid(10 + k),
            "submissionState": "SUBMITTED",
            "days": [{"date": d, "kind": "FULL_OFF", "offShiftIds": []} for d in week1_dates[:k]],
        }
        for k in range(1, 5)
    ]
    # Staff 10 also has 2 immovable fixed AC days (Mon & Tue) -> forced_fixed_ac == 2 (> acTarget=1, CPF-REQ-015).
    cfg["fixedAssignments"] = [
        {"templateId": uid(50), "weekday": 1, "shiftId": s_a, "roleId": r1, "staffId": uid(10), "allowSubstitution": False},
        {"templateId": uid(51), "weekday": 1, "shiftId": s_c, "roleId": r1, "staffId": uid(10), "allowSubstitution": False},
        {"templateId": uid(52), "weekday": 2, "shiftId": s_a, "roleId": r1, "staffId": uid(10), "allowSubstitution": False},
        {"templateId": uid(53), "weekday": 2, "shiftId": s_c, "roleId": r1, "staffId": uid(10), "allowSubstitution": False},
    ]
    # Staff 11 takes 1 FULL_OFF (2/2) -> 4 available days in week 0 (exact CPF-AC-014 5/4/3/2/1 progression).
    # Put PARTIAL_OFF (voluntary single C) on 2026-02-09 (week 1) for staff 11 so week 0 stays a clean 4-day step!
    cfg["requests"][0]["days"].append(
        {"date": "2026-02-09", "kind": "PARTIAL_OFF", "offShiftIds": [s_a, s_b]}
    )

    month_input = build_month_input(cfg, seed=0)
    wt = compute_weekly_targets(month_input)
    # Week index for 2026-02-02..06 (Feb 1 2026 is Sunday -> week_index == 0).
    w0 = 0
    idx = {sid: i for i, sid in enumerate(wt.staff_ids)}
    # CPF-AC-014 exact progression across 5, 4, 3, 2, 1 available days:
    # late = (3, 3, 3, 2, 1), early = (2, 1, 0, 0, 0).
    assert wt.late_targets[w0][idx[UUID(uid(10))]] == 3 and wt.early_targets[w0][idx[UUID(uid(10))]] == 2
    assert wt.ac_targets[w0][idx[UUID(uid(10))]] == 1
    assert wt.forced_fixed_ac[w0][idx[UUID(uid(10))]] == 2
    assert wt.late_targets[w0][idx[UUID(uid(11))]] == 3 and wt.early_targets[w0][idx[UUID(uid(11))]] == 1
    assert wt.ac_targets[w0][idx[UUID(uid(11))]] == 1
    assert wt.late_targets[w0][idx[UUID(uid(12))]] == 3 and wt.early_targets[w0][idx[UUID(uid(12))]] == 0
    assert wt.late_targets[w0][idx[UUID(uid(13))]] == 2 and wt.early_targets[w0][idx[UUID(uid(13))]] == 0
    assert wt.late_targets[w0][idx[UUID(uid(14))]] == 1 and wt.early_targets[w0][idx[UUID(uid(14))]] == 0

    # Staff 15 has NO C shift -> late_opp == 0, ac_opp == 0, early_opp == 5 -> late=0, ac=0, early=2.
    assert wt.late_targets[w0][idx[UUID(uid(15))]] == 0
    assert wt.ac_targets[w0][idx[UUID(uid(15))]] == 0
    assert wt.early_targets[w0][idx[UUID(uid(15))]] == 2

    # Staff 16 (zero capacity): all targets 0.
    assert wt.late_targets[w0][idx[UUID(uid(16))]] == 0
    assert wt.early_targets[w0][idx[UUID(uid(16))]] == 0

    # CPF-REQ-020 voluntary vs involuntary single check on 2026-02-09:
    # Staff 11 works C (voluntary single via PARTIAL_OFF AB); Staff 12 works C (no request -> involuntary single).
    sample_actual = (
        Assignment(UUID(uid(11)), date(2026, 2, 9), UUID(s_c), UUID(r1)),
        Assignment(UUID(uid(12)), date(2026, 2, 9), UUID(s_c), UUID(r1)),
    )
    metrics, _ = extract_month_metrics(month_input, sample_actual, (), weekly_targets=wt)
    assert metrics.singles[idx[UUID(uid(11))]] == 0  # voluntary!
    assert metrics.singles[idx[UUID(uid(12))]] == 1  # involuntary!
    assert metrics.capacities[idx[UUID(uid(16))]] == 0
    assert metrics.hours[idx[UUID(uid(16))]] == 0
    # Score succeeds with zero-capacity FT excluded only from ratios.
    vec = score(metrics)
    assert len(vec) == 19


def test_special_closure_virtual_expansion_allocates_weekly_patterns_and_isolates_month_stats(artificial):
    # Task 1.1 (CPF-REQ-016 / CPF-REQ-017):
    # 2027-03 Mon-Fri open (allowance=0), 2027-03-17 Wed special closed (4 open < 5 -> virtual_weekly active),
    # plus 2027-03-31 Wed special closed + 2027-04-01..02 out-of-month boundary.
    cfg = _three_shift_month(
        artificial,
        month="2027-03",
        open_weekdays=[1, 2, 3, 4, 5],
        applicable_weekdays=[1, 2, 3, 4, 5],
        closed_dates=["2027-03-17", "2027-03-31"],
    )
    r1, r2 = uid(2), uid(3)
    for slot in cfg["coverage"]["slots"]:
        slot["targetCount"] = 2
        slot["minimumFullTime"] = 1
        slot["maximumCount"] = 3
        slot["roleRequirements"] = [
            {"roleId": r1, "minimumCount": 0, "maximumCount": 3},
            {"roleId": r2, "minimumCount": 0, "maximumCount": 1},
        ]
    weekly = deepcopy(cfg["calendar"]["weeklyOpen"])
    cfg["staff"] = [
        {"staffId": uid(20 + i), "employeeNumber": None, "employmentType": "FT", "name": f"員工{i}", "roleIds": [r1, r2], "availableWeekly": deepcopy(weekly)}
        for i in range(3)
    ]

    res = optimize_normal_month(cfg, seed=0, total_budget_seconds=15.0)
    assert res.status in ("OPTIMAL", "FEASIBLE")
    assert res.metrics is not None and res.score is not None

    # Special closed dates & out-of-month dates must NEVER appear in actual_assignments.
    actual_dates = {a.date for a in res.actual_assignments}
    assert date(2027, 3, 17) not in actual_dates
    assert date(2027, 3, 31) not in actual_dates
    assert all(d.month == 3 for d in actual_dates)

    # Virtual weekly days (3/17, 3/31, 4/1, 4/2) appear in virtual_assignments and absorb night/early patterns.
    virtual_dates = {a.date for a in res.virtual_assignments}
    assert {date(2027, 3, 17), date(2027, 3, 31), date(2027, 4, 1), date(2027, 4, 2)} <= virtual_dates

    # Verify monthly hours & capacities strictly reflect actual open in-month days ONLY (23 weekdays - 2 special closed = 21 days = 10080m).
    shift_minutes = {s.shift_id: s.paid_minutes for s in res.month_input.config.shifts}
    ft_ids = sorted(res.month_input.rest_plans)
    for idx_p, sid in enumerate(ft_ids):
        expected_hours = sum(shift_minutes[a.shift_id] for a in res.actual_assignments if a.staff_id == sid)
        assert res.metrics.hours[idx_p] == expected_hours
        assert res.metrics.capacities[idx_p] == 21 * 480

    # CPF-REQ-017 isolation: a single shift on virtual-expanded 2027-03-17 or out-of-month 2027-04-01
    # MUST NOT enter monthly singles, weekly_singles, or hours!
    virtual_single_only = (
        Assignment(ft_ids[0], date(2027, 3, 17), UUID(uid(7)), UUID(r1)),
        Assignment(ft_ids[0], date(2027, 4, 1), UUID(uid(7)), UUID(r1)),
    )
    iso_metrics, _ = extract_month_metrics(
        res.month_input, (), virtual_single_only, weekly_targets=res.weekly_targets
    )
    assert iso_metrics.hours == (0, 0, 0)
    assert iso_metrics.singles == (0, 0, 0)
    assert all(v == 0 for row in iso_metrics.weekly_singles for v in row)

    # Independent verification passes completely.
    rests_map = {sid: p.rest_dates for sid, p in res.month_input.rest_plans.items()}
    assert not violations(
        res.month_input.config,
        res.month_input.in_month_days,
        rests_map,
        res.actual_assignments,
        virtual_assignments=res.virtual_assignments,
    )
    recomputed_metrics, _ = extract_month_metrics(
        res.month_input, res.actual_assignments, res.virtual_assignments, weekly_targets=res.weekly_targets
    )
    assert recomputed_metrics == res.metrics
    assert score(recomputed_metrics) == res.score


def test_exhaustive_small_month_matches_exact_rational_oracle(artificial):
    # Task 1.2 (CPF-REQ-018):
    # 2026-11 has 5 Mondays, allowance=0, coprime shift minutes (181, 193, 211).
    # 3 Mondays (11/16, 11/23, 11/30) are uniquely forced via PARTIAL_OFF (with 1 half-day off on 11/30 for staff 30
    # yielding distinct capacities 2160 vs 2400), leaving 2 free Mondays (11/2, 11/9) for full brute-force enumeration.
    cfg = _three_shift_month(
        artificial,
        month="2026-11",
        open_weekdays=[1],
        applicable_weekdays=[1],
        closed_dates=[],
        paid_minutes=(181, 193, 211),
        ac_target=1,
        other_late_target=0,
        early_target=1,
    )
    cfg["calendar"]["closedWeekdays"] = [0, 6]
    r1 = uid(2)
    s_a, s_b, s_c = uid(1), uid(6), uid(7)
    cfg["roles"] = [{"roleId": r1, "name": "人工職務0", "weeklyOpen": deepcopy(cfg["calendar"]["weeklyOpen"])}]
    cfg["coverage"] = {
        "countingMode": "INDEPENDENT",
        "slots": [
            {"weekday": 1, "shiftId": sid, "roleId": r1, "targetCount": 1, "minimumFullTime": 1, "maximumCount": 2}
            for sid in (s_a, s_b, s_c)
        ],
        "dailyDistinctMinimums": [],
    }
    cfg["roleBindings"] = {"extraRoleIds": [r1], "specialPairRoleId": None}
    weekly = deepcopy(cfg["calendar"]["weeklyOpen"])
    cfg["period"]["closedDates"] = []
    cfg["requests"] = [
        {
            "staffId": uid(30),
            "submissionState": "SUBMITTED",
            "days": [
                {"date": "2026-11-16", "kind": "PARTIAL_OFF", "offShiftIds": [s_a]},
                {"date": "2026-11-23", "kind": "PARTIAL_OFF", "offShiftIds": [s_a]},
                {"date": "2026-11-30", "kind": "PARTIAL_OFF", "offShiftIds": [s_a, s_b]},  # half-day -> distinct capacity!
            ],
        },
        {
            "staffId": uid(31),
            "submissionState": "SUBMITTED",
            "days": [
                {"date": "2026-11-16", "kind": "PARTIAL_OFF", "offShiftIds": [s_c]},
                {"date": "2026-11-23", "kind": "PARTIAL_OFF", "offShiftIds": [s_c]},
                {"date": "2026-11-30", "kind": "PARTIAL_OFF", "offShiftIds": [s_c]},
            ],
        },
    ]
    cfg["staff"] = [
        {"staffId": uid(30), "employeeNumber": None, "employmentType": "FT", "name": "窮舉甲", "roleIds": [r1], "availableWeekly": deepcopy(weekly)},
        {"staffId": uid(31), "employeeNumber": None, "employmentType": "FT", "name": "窮舉乙", "roleIds": [r1], "availableWeekly": deepcopy(weekly)},
    ]

    res = optimize_normal_month(cfg, seed=0, total_budget_seconds=15.0)
    assert res.status == "OPTIMAL"
    assert res.proven_prefix == 19
    assert res.proof_scope == "FIXED_PRE_REST_OPTIMAL"
    assert res.score is not None and res.metrics is not None

    # Exhaustively enumerate ALL legal schedules on free Mondays 11/2 and 11/9 (and fixed forced 11/16, 11/23, 11/30).
    p30, p31 = UUID(uid(30)), UUID(uid(31))
    u_a, u_b, u_c, u_r1 = UUID(s_a), UUID(s_b), UUID(s_c), UUID(r1)
    forced_rows = [
        Assignment(p30, date(2026, 11, 16), u_b, u_r1), Assignment(p30, date(2026, 11, 16), u_c, u_r1),
        Assignment(p31, date(2026, 11, 16), u_a, u_r1), Assignment(p31, date(2026, 11, 16), u_b, u_r1),
        Assignment(p30, date(2026, 11, 23), u_b, u_r1), Assignment(p30, date(2026, 11, 23), u_c, u_r1),
        Assignment(p31, date(2026, 11, 23), u_a, u_r1), Assignment(p31, date(2026, 11, 23), u_b, u_r1),
        Assignment(p30, date(2026, 11, 30), u_c, u_r1),
        Assignment(p31, date(2026, 11, 30), u_a, u_r1), Assignment(p31, date(2026, 11, 30), u_b, u_r1),
    ]
    shift_subsets = [(u_a,), (u_b,), (u_c,), (u_a, u_b), (u_a, u_c), (u_b, u_c)]
    legal_day_pairs = [
        (s0, s1)
        for s0, s1 in product(shift_subsets, repeat=2)
        if set(s0) | set(s1) == {u_a, u_b, u_c}
    ]
    oracle_scores = []
    for (d1_30, d1_31), (d2_30, d2_31) in product(legal_day_pairs, repeat=2):
        candidate_rows = [
            *forced_rows,
            *(Assignment(p30, date(2026, 11, 2), sh, u_r1) for sh in d1_30),
            *(Assignment(p31, date(2026, 11, 2), sh, u_r1) for sh in d1_31),
            *(Assignment(p30, date(2026, 11, 9), sh, u_r1) for sh in d2_30),
            *(Assignment(p31, date(2026, 11, 9), sh, u_r1) for sh in d2_31),
        ]
        m, _ = extract_month_metrics(res.month_input, candidate_rows, (), weekly_targets=res.weekly_targets)
        oracle_scores.append(score(m))

    assert len(oracle_scores) == len(legal_day_pairs) ** 2
    assert res.score == min(oracle_scores)
    # Verify distinct capacities (staff 30 had 1 half-day off -> 2400-240=2160 vs staff 31 -> 2400).
    assert res.metrics.capacities == (2160, 2400)
    assert isinstance(res.score[2], Fraction) or res.score[2] == 0


def test_mid_layer_stop_preserves_verified_incumbent_and_blocks_saturday_pair(artificial):
    # Task 2.1 (CPF-REQ-018 delta + CPF-REQ-029):
    # Two open days (Mon 11/02 & Sat 11/07), allowance=0, shifts A(120m), B(120m), C(240m).
    # Each day has 4 required person-shifts (A:R1, A:R2, B:R1, C:R2) for 2 FT staff -> 0 singles always (layers 1-2 tie).
    # Mon fixed: staff 30 gets A+B (240m), staff 31 gets A+C (360m). Sat fixed: staff 30 gets A(R1).
    # On Sat 11/07 there are exactly two legal schedules:
    # - Option 1 (1 Sat R1 pair): staff 30 takes A(R1)+B(R1)=240m (total 480m), staff 31 takes A(R2)+C(R2)=360m (total 720m)
    #   -> layer 3 ratio spread = 1/4, Sat R1 pairs = 1.
    # - Option 2 (0 Sat R1 pairs): staff 30 takes A(R1)+C(R2)=360m (total 600m), staff 31 takes A(R2)+B(R1)=240m (total 600m)
    #   -> layer 3 ratio spread = 0, Sat R1 pairs = 0.
    # Option 2 strictly beats Option 1 on layer 3; stopping after layer 3 must preserve Option 2 and block Saturday pairing.
    cfg = _three_shift_month(
        artificial,
        month="2026-11",
        open_weekdays=[1, 6],
        applicable_weekdays=[1],
        paid_minutes=(120, 120, 240),
        ac_target=1,
        other_late_target=0,
        early_target=1,
    )
    s_a, s_b, s_c = uid(1), uid(6), uid(7)
    r1, r2 = uid(2), uid(3)
    # closedWeekdays=[0, 2] -> 5 Sun + 4 Tue = 9 == 9 weekend days -> allowance = 0 -> 0 pre-rest!
    cfg["calendar"]["closedWeekdays"] = [0, 2]
    # Keep only Mon 2026-11-02 and Sat 2026-11-07 open (close all other Nov Mondays & Saturdays).
    cfg["period"] = {
        "month": "2026-11",
        "closedDates": [
            "2026-11-09", "2026-11-14", "2026-11-16", "2026-11-21",
            "2026-11-23", "2026-11-28", "2026-11-30",
        ],
    }
    open_both = [
        {"weekday": 1, "shiftIds": [s_a, s_b, s_c]},
        {"weekday": 6, "shiftIds": [s_a, s_b, s_c]},
    ]
    r1_open = [{"weekday": 1, "shiftIds": [s_a, s_b]}, {"weekday": 6, "shiftIds": [s_a, s_b]}]
    r2_open = [{"weekday": 1, "shiftIds": [s_a, s_c]}, {"weekday": 6, "shiftIds": [s_a, s_c]}]
    cfg["roles"] = [
        {"roleId": r1, "name": "骨科", "weeklyOpen": deepcopy(r1_open)},
        {"roleId": r2, "name": "兒童", "weeklyOpen": deepcopy(r2_open)},
    ]
    cfg["coverage"] = {
        "countingMode": "INDEPENDENT",
        "slots": [
            # Monday & Saturday: A(R1)=1, A(R2)=1, B(R1)=1, C(R2)=1 -> 4 person-shifts/day for 2 FT staff (0 singles always!)
            {"weekday": wd, "shiftId": s_a, "roleId": r1, "targetCount": 1, "minimumFullTime": 1, "maximumCount": 1}
            for wd in (1, 6)
        ] + [
            {"weekday": wd, "shiftId": s_a, "roleId": r2, "targetCount": 1, "minimumFullTime": 1, "maximumCount": 1}
            for wd in (1, 6)
        ] + [
            {"weekday": wd, "shiftId": s_b, "roleId": r1, "targetCount": 1, "minimumFullTime": 1, "maximumCount": 1}
            for wd in (1, 6)
        ] + [
            {"weekday": wd, "shiftId": s_c, "roleId": r2, "targetCount": 1, "minimumFullTime": 1, "maximumCount": 1}
            for wd in (1, 6)
        ],
        "dailyDistinctMinimums": [],
    }
    cfg["roleBindings"] = {"extraRoleIds": [r1], "specialPairRoleId": r1}
    cfg["staff"] = [
        {"staffId": uid(30), "employeeNumber": None, "employmentType": "FT", "name": "正職甲", "roleIds": [r1, r2], "availableWeekly": deepcopy(open_both)},
        {"staffId": uid(31), "employeeNumber": None, "employmentType": "FT", "name": "正職乙", "roleIds": [r1, r2], "availableWeekly": deepcopy(open_both)},
    ]
    # Mon fixed: staff 30 gets A(R1)+B(R1)=240m, staff 31 gets A(R2)+C(R2)=360m.
    # Sat fixed: staff 30 gets A(R1).
    cfg["fixedAssignments"] = [
        {"templateId": uid(91), "weekday": 1, "shiftId": s_a, "roleId": r1, "staffId": uid(30), "allowSubstitution": False},
        {"templateId": uid(92), "weekday": 1, "shiftId": s_b, "roleId": r1, "staffId": uid(30), "allowSubstitution": False},
        {"templateId": uid(93), "weekday": 1, "shiftId": s_a, "roleId": r2, "staffId": uid(31), "allowSubstitution": False},
        {"templateId": uid(94), "weekday": 1, "shiftId": s_c, "roleId": r2, "staffId": uid(31), "allowSubstitution": False},
        {"templateId": uid(95), "weekday": 6, "shiftId": s_a, "roleId": r1, "staffId": uid(30), "allowSubstitution": False},
    ]

    full_opt = optimize_normal_month(cfg, seed=0, total_budget_seconds=15.0)
    assert full_opt.status == "OPTIMAL"
    assert full_opt.proven_prefix == 19
    assert full_opt.score[2] == 0  # Option 2 achieves exact ratio spread 0 (hours 600 vs 600)
    assert full_opt.saturday_pair_count == 0  # Option 1 (1 Sat pair, spread 1/4) is rejected by layer 3!

    # CPF-REQ-018 delta scenario: stop right after proving layers 1..3 (before layer 4 finishes).
    partial = optimize_normal_month(cfg, seed=0, total_budget_seconds=15.0, stop_after_layer=3)
    assert partial.status == "FEASIBLE"
    assert partial.proven_prefix == 3
    assert partial.stop_reason == "TIME_LIMIT_REACHED"
    assert partial.proof_scope == "FIXED_PRE_REST_PARTIAL_PREFIX"
    assert partial.saturday_pair_proven is False
    assert partial.score[:3] == full_opt.score[:3] == (0, 0, 0)
    assert partial.saturday_pair_count == 0  # Saturday pairing did NOT pick the worse layer-3 candidate!
    assert [layer.status for layer in partial.layers[:3]] == ["PROVEN_OPTIMAL"] * 3
    assert all(layer.status != "PROVEN_OPTIMAL" for layer in partial.layers[3:])
    assert not violations(
        partial.month_input.config,
        partial.month_input.in_month_days,
        {},
        partial.actual_assignments,
        virtual_assignments=partial.virtual_assignments,
    )

    # Shared budget check (CPF-REQ-029): pre-rest search consumes time from the SAME clock/deadline as layer loop.
    tick = {"t": 0.0}

    def fake_clock() -> float:
        val = tick["t"]
        tick["t"] += 0.2
        return val

    # Budget of 0.5s: pre-rest search consumes ~0.6s on this synthetic clock so layer loop starts with <= 0s left,
    # yet still delivers the verified legal incumbent from solve_legal_normal_month with proven_prefix == 0!
    tight = optimize_normal_month(cfg, seed=0, total_budget_seconds=0.5, clock=fake_clock)
    assert tight.status == "FEASIBLE"
    assert tight.proven_prefix == 0
    assert tight.stop_reason == "TIME_LIMIT_REACHED"
    assert tight.remaining_budget_seconds == 0.0
    assert tight.saturday_pair_proven is False
    assert all(layer.status != "PROVEN_OPTIMAL" for layer in tight.layers)
    assert not violations(
        tight.month_input.config,
        tight.month_input.in_month_days,
        {},
        tight.actual_assignments,
        virtual_assignments=tight.virtual_assignments,
    )


def test_saturday_pairing_breaks_19_tie_never_overrides_higher_priority_and_respects_applicable_weekdays(artificial):
    # Task 2.2 (CPF-REQ-027):
    # 2026-11: open_weekdays=[6], closedWeekdays=[0, 2] -> allowance = 0, only 2026-11-07 open.
    # Give Saturday 2026-11-07 shifts A(180m) & B(180m), two roles R1 (specialPairRoleId) and R2 (other role), SHARED mode.
    # Both staff 40 and 41 have [R1, R2] and work BOTH A and B (identical 19-component vector!):
    # - Option 1: staff 40 does (A: R1, B: R1) -> 1 R1 Saturday pair; staff 41 does (A: R2, B: R2) -> total = 1 pair
    # - Option 2: staff 40 does (A: R1, B: R2), staff 41 does (A: R2, B: R1) -> 0 R1 Saturday pairs
    # Both options have IDENTICAL 19-component score -> Saturday pairing MUST pick Option 1 (saturday_pair_count == 1)!
    cfg = _three_shift_month(
        artificial,
        month="2026-11",
        open_weekdays=[6],
        applicable_weekdays=[1],  # Saturday NOT in applicable_weekdays!
        paid_minutes=(180, 180, 180),
        ac_target=1,
        other_late_target=0,
        early_target=1,
    )
    s_a, s_b = uid(1), uid(6)
    r1, r2 = uid(2), uid(3)
    cfg["shifts"] = cfg["shifts"][:2]
    cfg["calendar"] = {"timezone": "Asia/Taipei", "closedWeekdays": [0, 2], "weeklyOpen": [{"weekday": 6, "shiftIds": [s_a, s_b]}]}
    cfg["period"] = {"month": "2026-11", "closedDates": ["2026-11-14", "2026-11-21", "2026-11-28"]}
    sat_open = [{"weekday": 6, "shiftIds": [s_a, s_b]}]
    cfg["roles"] = [
        {"roleId": r1, "name": "骨科", "weeklyOpen": deepcopy(sat_open)},
        {"roleId": r2, "name": "兒童", "weeklyOpen": deepcopy(sat_open)},
    ]
    cfg["coverage"] = {
        "countingMode": "SHARED",
        "slots": [
            {
                "weekday": 6,
                "shiftId": sid,
                "targetCount": 2,
                "minimumFullTime": 2,
                "maximumCount": 2,
                "roleRequirements": [
                    {"roleId": r1, "minimumCount": 1, "maximumCount": 1},
                    {"roleId": r2, "minimumCount": 1, "maximumCount": 1},
                ],
            }
            for sid in (s_a, s_b)
        ],
        "dailyDistinctMinimums": [],
    }
    cfg["staff"] = [
        {"staffId": uid(40), "employeeNumber": None, "employmentType": "FT", "name": "配對甲", "roleIds": [r1, r2], "availableWeekly": deepcopy(sat_open)},
        {"staffId": uid(41), "employeeNumber": None, "employmentType": "FT", "name": "配對乙", "roleIds": [r1, r2], "availableWeekly": deepcopy(sat_open)},
    ]
    cfg["roleBindings"] = {"extraRoleIds": [r1], "specialPairRoleId": r1}
    cfg["comfortPolicy"] = {
        "applicableWeekdays": [1],  # Saturday NOT applicable -> early/late/ac counts on Sat must be 0!
        "acTarget": 0,
        "otherLateTarget": 0,
        "earlyTarget": 1,
        "patternMapping": {"late": [], "early": [[s_a, s_b]], "combination": [], "other": []},
    }

    res = optimize_normal_month(cfg, seed=0, total_budget_seconds=10.0)
    assert res.status == "OPTIMAL"
    assert res.proven_prefix == 19
    assert res.saturday_pair_proven is True
    assert res.saturday_pair_count == 1
    # Saturday is NOT in applicableWeekdays -> early count across all weeks is 0!
    assert all(v == 0 for row in res.metrics.early for v in row)

    # Now include Saturday (6) in applicableWeekdays:
    # - Week 0 (actual open Sat 11/07) has early == (1, 1)
    # - Weeks 1..3 (special-closed Saturdays < weekly_target_total=1) and week 4 (out-of-month Sat 12/05)
    #   are virtually expanded for weekly pattern balance ONLY -> all 5 weeks have early == (1, 1), total = 10,
    #   while actual monthly hours stay (360, 360)!
    cfg_sat_applicable = deepcopy(cfg)
    cfg_sat_applicable["comfortPolicy"]["applicableWeekdays"] = [6]
    res_sat = optimize_normal_month(cfg_sat_applicable, seed=0, total_budget_seconds=10.0)
    assert res_sat.status == "OPTIMAL"
    assert res_sat.metrics.early[0] == (1, 1)
    assert sum(v for row in res_sat.metrics.early for v in row) == 10
    assert res_sat.metrics.hours == (360, 360)

    # Case 2: Higher priority beats Saturday pairing!
    # Give staff 40 and 41 distinct capacities (via a PARTIAL_OFF on another open day) or make R1 pairing require creating an involuntary single!
    # Specifically, make shift A & B have minimumFullTime=1, targetCount=2, and give staff 40 & 41 R1 only:
    # - 1 pair: staff 40 works AB (360m, 0 singles), staff 41 works A (180m, 1 single) -> singles R = 1, pair = 1
    # - 0 pairs: staff 40 works A (180m, 1 single), staff 41 works B (180m, 1 single) -> singles R = 0, pair = 0!
    # Priority 1 (singles R: 0 < 1) MUST beat Saturday pairing (1 > 0)!
    cfg_priority_wins = deepcopy(cfg)
    cfg_priority_wins["roles"] = [{"roleId": r1, "name": "骨科", "weeklyOpen": deepcopy(sat_open)}]
    cfg_priority_wins["coverage"] = {
        "countingMode": "INDEPENDENT",
        "slots": [
            {"weekday": 6, "shiftId": s_a, "roleId": r1, "targetCount": 1, "minimumFullTime": 1, "maximumCount": 1},
            {"weekday": 6, "shiftId": s_b, "roleId": r1, "targetCount": 1, "minimumFullTime": 1, "maximumCount": 1},
        ],
        "dailyDistinctMinimums": [],
    }
    cfg_priority_wins["staff"] = [
        {"staffId": uid(40), "employeeNumber": None, "employmentType": "FT", "name": "甲", "roleIds": [r1], "availableWeekly": deepcopy(sat_open)},
        {"staffId": uid(41), "employeeNumber": None, "employmentType": "FT", "name": "乙", "roleIds": [r1], "availableWeekly": deepcopy(sat_open)},
    ]
    res_prio = optimize_normal_month(cfg_priority_wins, seed=0, total_budget_seconds=10.0)
    assert res_prio.status == "OPTIMAL"
    assert res_prio.score[0] == 0  # singles R == 0 (both work 1 shift, 0 pairs) beats R == 1 (1 pair)!
    assert res_prio.saturday_pair_count == 0


def test_infeasible_and_numeric_limit_diagnostics_distinguished(artificial):
    # Task 2.1 (CPF-REQ-029): distinguish INFEASIBLE vs MODEL_NUMERIC_LIMIT cleanly.
    cfg = _three_shift_month(
        artificial,
        month="2026-11",
        open_weekdays=[1],
        applicable_weekdays=[1],
    )
    cfg["calendar"]["closedWeekdays"] = [0, 6]
    r1, r2 = uid(2), uid(3)
    s_a = uid(1)
    cfg["fixedAssignments"] = [
        {"templateId": uid(88), "weekday": 1, "shiftId": s_a, "roleId": r2, "staffId": uid(4), "allowSubstitution": True},
    ]
    cfg["requests"] = [
        {"staffId": uid(4), "submissionState": "SUBMITTED", "days": [
            {"date": "2026-11-02", "kind": "FULL_OFF", "offShiftIds": []},
        ]},
    ]
    infeasible = optimize_normal_month(cfg, seed=0)
    assert infeasible.status == "INFEASIBLE"
    assert any(d.code == "NO_LEGAL_SUBSTITUTE" for d in infeasible.diagnostics)

    # Numeric limit test: huge coprime capacities via custom policy trigger MODEL_NUMERIC_LIMIT (not INFEASIBLE!).
    num_cfg = _three_shift_month(
        artificial,
        month="2026-11",
        open_weekdays=[1],
        applicable_weekdays=[1],
    )
    num_cfg["calendar"]["closedWeekdays"] = [0, 6]
    r1 = uid(2)
    num_cfg["roles"] = [{"roleId": r1, "name": "人工職務0", "weeklyOpen": deepcopy(num_cfg["calendar"]["weeklyOpen"])}]
    num_cfg["coverage"] = {
        "countingMode": "INDEPENDENT",
        "slots": [
            {"weekday": 1, "shiftId": sid, "roleId": r1, "targetCount": 1, "minimumFullTime": 1, "maximumCount": 2}
            for sid in (uid(1), uid(6), uid(7))
        ],
        "dailyDistinctMinimums": [],
    }
    num_cfg["roleBindings"] = {"extraRoleIds": [r1], "specialPairRoleId": None}
    weekly = deepcopy(num_cfg["calendar"]["weeklyOpen"])
    num_cfg["staff"] = [
        {"staffId": uid(70), "employeeNumber": None, "employmentType": "FT", "name": "大數甲", "roleIds": [r1], "availableWeekly": deepcopy(weekly)},
        {"staffId": uid(71), "employeeNumber": None, "employmentType": "FT", "name": "大數乙", "roleIds": [r1], "availableWeekly": deepcopy(weekly)},
    ]
    num_cfg["requests"] = [
        {"staffId": uid(70), "submissionState": "SUBMITTED", "days": [
            {"date": "2026-11-02", "kind": "PARTIAL_OFF", "offShiftIds": [uid(1), uid(6)]},
        ]},
    ]
    from scheduling.policy import effective_policy

    huge_policy = effective_policy(num_cfg)
    huge_policy["dailyRules"]["capacityMinutes"] = 10_000_000_003
    huge_policy["dailyRules"]["halfDayLeaveMinutes"] = 1
    huge_policy["systemRestPolicy"]["wholeDayMinutes"] = 10_000_000_003
    num_res = optimize_normal_month(num_cfg, policy=huge_policy, seed=0)
    assert num_res.status == "MODEL_NUMERIC_LIMIT"
    assert num_res.stop_reason == "MODEL_NUMERIC_LIMIT"
    assert any(d.code == "MODEL_NUMERIC_LIMIT" for d in num_res.diagnostics)


def test_fixed_slot_saturation_excludes_other_staff_opportunity_and_preserves_excess_fixed(artificial):
    # CPF-REQ-015:
    # 1) When Staff A is fixed & available on (Wed, C, R2) where R2 max==1, R2-only Staff B has NO legal C on Wed.
    # 2) When Staff A has 2 immovable fixed AC days (Mon & Tue) with acTarget=1, Staff A retains both fixed AC days
    #    end-to-end without auto-adding an unnecessary 3rd AC day.
    cfg = _three_shift_month(
        artificial,
        month="2026-02",
        open_weekdays=[1, 2, 3],
        applicable_weekdays=[1, 2, 3],
        ac_target=1,
        other_late_target=0,
        early_target=1,
    )
    cfg["calendar"]["closedWeekdays"] = [0, 6]
    s_a, s_b, s_c = uid(1), uid(6), uid(7)
    r1, r2 = uid(2), uid(3)
    weekly = deepcopy(cfg["calendar"]["weeklyOpen"])
    cfg["roles"] = [
        {"roleId": r1, "name": "骨科", "weeklyOpen": deepcopy(weekly)},
        {"roleId": r2, "name": "兒童", "weeklyOpen": deepcopy(weekly)},
    ]
    cfg["coverage"] = {
        "countingMode": "SHARED",
        "slots": [
            {
                "weekday": wd,
                "shiftId": sid,
                "targetCount": 2,
                "minimumFullTime": 1,
                "maximumCount": 2,
                "roleRequirements": [
                    {"roleId": r1, "minimumCount": 0, "maximumCount": 2},
                    {"roleId": r2, "minimumCount": 0, "maximumCount": 1},
                ],
            }
            for wd in (1, 2, 3)
            for sid in (s_a, s_b, s_c)
        ],
        "dailyDistinctMinimums": [],
    }
    cfg["staff"] = [
        {"staffId": uid(50), "employeeNumber": None, "employmentType": "FT", "name": "固定甲", "roleIds": [r1, r2], "availableWeekly": deepcopy(weekly)},
        {"staffId": uid(51), "employeeNumber": None, "employmentType": "FT", "name": "兒童乙", "roleIds": [r2], "availableWeekly": deepcopy(weekly)},
        {"staffId": uid(52), "employeeNumber": None, "employmentType": "FT", "name": "骨科丙", "roleIds": [r1], "availableWeekly": deepcopy(weekly)},
    ]
    # Staff 50 fixed on Mon A(R1)+C(R1), Tue A(R1)+C(R1) (2 fixed AC days > acTarget=1), and Wed C(R2) (saturates R2 max=1 on Wed C!).
    cfg["fixedAssignments"] = [
        {"templateId": uid(101), "weekday": 1, "shiftId": s_a, "roleId": r1, "staffId": uid(50), "allowSubstitution": False},
        {"templateId": uid(102), "weekday": 1, "shiftId": s_c, "roleId": r1, "staffId": uid(50), "allowSubstitution": False},
        {"templateId": uid(103), "weekday": 2, "shiftId": s_a, "roleId": r1, "staffId": uid(50), "allowSubstitution": False},
        {"templateId": uid(104), "weekday": 2, "shiftId": s_c, "roleId": r1, "staffId": uid(50), "allowSubstitution": False},
        {"templateId": uid(105), "weekday": 3, "shiftId": s_c, "roleId": r2, "staffId": uid(50), "allowSubstitution": False},
    ]
    # Also test Optional fix: Staff 52 has PARTIAL_OFF on 2026-02-02 leaving A+C, with NO fixed assignment -> forced_fixed_ac == 0.
    cfg["requests"] = [
        {"staffId": uid(52), "submissionState": "SUBMITTED", "days": [
            {"date": "2026-02-02", "kind": "PARTIAL_OFF", "offShiftIds": [s_b]},
        ]},
    ]

    mi = build_month_input(cfg, seed=0)
    wt = compute_weekly_targets(mi)
    idx = {sid: i for i, sid in enumerate(wt.staff_ids)}
    # Staff 51 (R2-only) CANNOT work Wed C because Staff 50 saturates (Wed, C, R2) max=1 -> only 2 late/ac opportunities (Mon, Tue)!
    assert wt.late_opportunities[0][idx[UUID(uid(51))]] == 2
    assert wt.ac_opportunities[0][idx[UUID(uid(51))]] == 2
    assert wt.forced_fixed_ac[0][idx[UUID(uid(50))]] == 2
    assert wt.forced_fixed_ac[0][idx[UUID(uid(52))]] == 0

    # End-to-end: Staff 50 keeps both fixed AC days in week 0 (ac >= 2) and does not get forced into an extra 3rd AC on Wed
    # (Wed C is fixed to 50, so 50 can work BC on Wed instead of AC to balance early/other!).
    res = optimize_normal_month(cfg, seed=0, total_budget_seconds=15.0)
    assert res.status == "OPTIMAL"
    assert res.metrics.ac[0][idx[UUID(uid(50))]] == 2


@pytest.mark.parametrize("staff_count", (5, 8))
def test_full_month_five_and_eight_staff_numeric_bounds_regression(artificial, staff_count):
    # Task 1.2 (CPF-REQ-018): Regress T03 5-staff and 8-staff distinct half-day capacities through full-month optimize_normal_month.
    cfg = _three_shift_month(
        artificial,
        month="2026-11",
        open_weekdays=[1],
        applicable_weekdays=[1],
        ac_target=1,
        other_late_target=0,
        early_target=1,
    )
    cfg["calendar"]["closedWeekdays"] = [0, 6]
    r1 = uid(2)
    s_a, s_b, s_c = uid(1), uid(6), uid(7)
    weekly = deepcopy(cfg["calendar"]["weeklyOpen"])
    cfg["roles"] = [{"roleId": r1, "name": "骨科", "weeklyOpen": deepcopy(weekly)}]
    cfg["coverage"] = {
        "countingMode": "INDEPENDENT",
        "slots": [
            {
                "weekday": 1,
                "shiftId": sid,
                "roleId": r1,
                "targetCount": max(2, staff_count // 2),
                "minimumFullTime": 1,
                "maximumCount": staff_count,
            }
            for sid in (s_a, s_b, s_c)
        ],
        "dailyDistinctMinimums": [],
    }
    cfg["roleBindings"] = {"extraRoleIds": [r1], "specialPairRoleId": None}
    cfg["staff"] = [
        {
            "staffId": uid(200 + i),
            "employeeNumber": None,
            "employmentType": "FT",
            "name": f"壓測正職{i}",
            "roleIds": [r1],
            "availableWeekly": deepcopy(weekly),
        }
        for i in range(staff_count)
    ]
    # Give each staff distinct half-day / full-day leave counts (0..staff_count-1 half-days off across 5 Mondays)
    # so all staff_count capacities are strictly distinct (mirroring T03 5-staff and 8-staff half-day capacity diversity!).
    open_dates = ["2026-11-02", "2026-11-09", "2026-11-16", "2026-11-23", "2026-11-30"]
    requests = []
    for i in range(staff_count):
        days_req = []
        full_offs, half_offs = divmod(i, 2)
        for d in open_dates[:full_offs]:
            days_req.append({"date": d, "kind": "FULL_OFF", "offShiftIds": []})
        if half_offs:
            days_req.append({"date": open_dates[full_offs], "kind": "PARTIAL_OFF", "offShiftIds": [s_a, s_b]})
        if days_req:
            requests.append({"staffId": uid(200 + i), "submissionState": "SUBMITTED", "days": days_req})
    cfg["requests"] = requests

    res = optimize_normal_month(cfg, seed=0, total_budget_seconds=15.0, stop_after_layer=4)
    assert res.status in ("OPTIMAL", "FEASIBLE")
    assert res.status != "MODEL_NUMERIC_LIMIT"
    assert res.proven_prefix >= 4
    assert len(set(res.metrics.capacities)) == staff_count
    assert res.score == score(res.metrics)


def test_saturday_pairing_partial_timeout_never_regresses_and_unknown_reports_time_limit(artificial, monkeypatch):
    # Critical + Required fixes:
    # 1) UNKNOWN timeout during Saturday pairing must set stop_reason == "TIME_LIMIT_REACHED" (not PARTIAL_PREFIX_STOPPED).
    # 2) Layer FEASIBLE timeout records LayerOutcome.status == "FEASIBLE".
    # 3) Partial timeout (FEASIBLE) during Saturday pairing with FEWER pairs must NEVER overwrite a better incumbent.
    # 4) Unexpected INFEASIBLE during layer optimization or Saturday pairing must raise RuntimeError (not fake timeout).
    cfg = _three_shift_month(
        artificial,
        month="2026-11",
        open_weekdays=[6],
        applicable_weekdays=[1],
        paid_minutes=(180, 180, 180),
        ac_target=0,
        other_late_target=0,
        early_target=1,
    )
    s_a, s_b = uid(1), uid(6)
    r1, r2 = uid(2), uid(3)
    cfg["shifts"] = cfg["shifts"][:2]
    cfg["calendar"] = {"timezone": "Asia/Taipei", "closedWeekdays": [0, 2], "weeklyOpen": [{"weekday": 6, "shiftIds": [s_a, s_b]}]}
    cfg["period"] = {"month": "2026-11", "closedDates": ["2026-11-14", "2026-11-21", "2026-11-28"]}
    sat_open = [{"weekday": 6, "shiftIds": [s_a, s_b]}]
    cfg["roles"] = [
        {"roleId": r1, "name": "骨科", "weeklyOpen": deepcopy(sat_open)},
        {"roleId": r2, "name": "兒童", "weeklyOpen": deepcopy(sat_open)},
    ]
    cfg["coverage"] = {
        "countingMode": "SHARED",
        "slots": [
            {
                "weekday": 6,
                "shiftId": sid,
                "targetCount": 2,
                "minimumFullTime": 2,
                "maximumCount": 2,
                "roleRequirements": [
                    {"roleId": r1, "minimumCount": 1, "maximumCount": 1},
                    {"roleId": r2, "minimumCount": 1, "maximumCount": 1},
                ],
            }
            for sid in (s_a, s_b)
        ],
        "dailyDistinctMinimums": [],
    }
    cfg["staff"] = [
        {"staffId": uid(40), "employeeNumber": None, "employmentType": "FT", "name": "配對甲", "roleIds": [r1, r2], "availableWeekly": deepcopy(sat_open)},
        {"staffId": uid(41), "employeeNumber": None, "employmentType": "FT", "name": "配對乙", "roleIds": [r1, r2], "availableWeekly": deepcopy(sat_open)},
    ]
    cfg["roleBindings"] = {"extraRoleIds": [r1], "specialPairRoleId": r1}
    cfg["comfortPolicy"] = {
        "applicableWeekdays": [1],
        "acTarget": 0,
        "otherLateTarget": 0,
        "earlyTarget": 1,
        "patternMapping": {"late": [], "early": [[s_a, s_b]], "combination": [], "other": []},
    }

    real_solve = cp_model.CpSolver.solve

    # Case A: UNKNOWN on Saturday pairing maximize call -> TIME_LIMIT_REACHED with proven_prefix == 19.
    def solve_unknown_on_sat(self, model, *args, **kwargs):
        if model.proto.objective.scaling_factor < 0:  # maximize() uses negative scaling factor in CP-SAT
            return cp_model.UNKNOWN
        return real_solve(self, model, *args, **kwargs)

    monkeypatch.setattr(cp_model.CpSolver, "solve", solve_unknown_on_sat)
    res_unknown = optimize_normal_month(cfg, seed=0, total_budget_seconds=10.0)
    assert res_unknown.status == "FEASIBLE"
    assert res_unknown.proven_prefix == 19
    assert res_unknown.saturday_pair_proven is False
    assert res_unknown.stop_reason == "TIME_LIMIT_REACHED"

    # Case B: Layer 4 returning FEASIBLE -> LayerOutcome.status == "FEASIBLE" and proven_prefix == 3.
    layer_solve_calls = {"n": 0}
    def solve_feasible_at_layer_4(self, model, *args, **kwargs):
        layer_solve_calls["n"] += 1
        st = real_solve(self, model, *args, **kwargs)
        # Call 1 is solve_legal_normal_month; calls 2, 3, 4 are layers 1, 2, 3; call 5 is layer 4.
        if layer_solve_calls["n"] == 5 and st == cp_model.OPTIMAL:
            return cp_model.FEASIBLE
        return st

    monkeypatch.setattr(cp_model.CpSolver, "solve", solve_feasible_at_layer_4)
    res_feas = optimize_normal_month(cfg, seed=0, total_budget_seconds=10.0)
    assert res_feas.status == "FEASIBLE"
    assert res_feas.proven_prefix == 3
    assert res_feas.layers[3].status == "FEASIBLE"
    assert all(layer.status == "SKIPPED" for layer in res_feas.layers[4:])

    # Case C: Non-regression during Saturday pairing FEASIBLE timeout!
    # Force layer 19 solve to pick the 1-pair solution, then force Saturday pairing solve to return a 0-pair FEASIBLE solution!
    call_idx = {"n": 0}
    def solve_one_pair_then_zero_pair_feasible(self, model, *args, **kwargs):
        call_idx["n"] += 1
        if model.proto.objective.scaling_factor < 0:
            # Flip maximize -> minimize so CP-SAT returns 0 pairs, and pretend it timed out with FEASIBLE!
            model.proto.objective.scaling_factor = 1.0
            st = real_solve(self, model, *args, **kwargs)
            assert st == cp_model.OPTIMAL
            return cp_model.FEASIBLE
        return real_solve(self, model, *args, **kwargs)

    # Guarantee pre-sat incumbent has 1 pair by checking with a seed/helper where legal returns 1 pair:
    from scheduling import normal as normal_mod
    real_legal = normal_mod.solve_legal_normal_month

    def legal_with_one_sat_pair(*args, **kwargs):
        leg = real_legal(*args, **kwargs)
        # Replace actual_assignments with the valid 1-pair assignment (40: A-R1, B-R1; 41: A-R2, B-R2).
        from dataclasses import replace as dc_replace
        paired_actual = (
            Assignment(UUID(uid(40)), date(2026, 11, 7), UUID(s_a), UUID(r1)),
            Assignment(UUID(uid(40)), date(2026, 11, 7), UUID(s_b), UUID(r1)),
            Assignment(UUID(uid(41)), date(2026, 11, 7), UUID(s_a), UUID(r2)),
            Assignment(UUID(uid(41)), date(2026, 11, 7), UUID(s_b), UUID(r2)),
        )
        return dc_replace(leg, actual_assignments=paired_actual)

    from scheduling import solver as solver_mod
    monkeypatch.setattr(solver_mod, "solve_legal_normal_month", legal_with_one_sat_pair)
    monkeypatch.setattr(cp_model.CpSolver, "solve", solve_one_pair_then_zero_pair_feasible)
    res_no_reg = optimize_normal_month(cfg, seed=0, total_budget_seconds=10.0)
    assert res_no_reg.status == "FEASIBLE"
    assert res_no_reg.proven_prefix == 19
    assert res_no_reg.saturday_pair_proven is False
    assert res_no_reg.saturday_pair_count == 1  # MUST NOT regress to 0!
    assert res_no_reg.stop_reason == "TIME_LIMIT_REACHED"

    # Case D: Unexpected INFEASIBLE during layer loop or Saturday pairing MUST raise RuntimeError!
    monkeypatch.setattr(solver_mod, "solve_legal_normal_month", real_legal)
    infeas_call = {"n": 0}
    def solve_infeasible_at_layer_2(self, model, *args, **kwargs):
        infeas_call["n"] += 1
        if infeas_call["n"] == 3:  # layer 2
            return cp_model.INFEASIBLE
        return real_solve(self, model, *args, **kwargs)

    monkeypatch.setattr(cp_model.CpSolver, "solve", solve_infeasible_at_layer_2)
    with pytest.raises(RuntimeError, match="Unexpected solver status"):
        optimize_normal_month(cfg, seed=0, total_budget_seconds=10.0)

    def solve_infeasible_at_sat(self, model, *args, **kwargs):
        if model.proto.objective.scaling_factor < 0:
            return cp_model.INFEASIBLE
        return real_solve(self, model, *args, **kwargs)

    monkeypatch.setattr(cp_model.CpSolver, "solve", solve_infeasible_at_sat)
    with pytest.raises(RuntimeError, match="Unexpected solver status"):
        optimize_normal_month(cfg, seed=0, total_budget_seconds=10.0)


def test_no_solution_found_when_pre_rest_budget_exhausted_before_feasible(artificial):
    # Task 2.1 (CPF-REQ-029): When pre-rest search runs out of budget before finding any legal schedule,
    # optimize_normal_month returns NO_SOLUTION_FOUND with proof_scope == PARTIAL_PRE_REST_SEARCH.
    cfg = _three_shift_month(
        artificial,
        month="2026-11",
        open_weekdays=[1],
        applicable_weekdays=[1],
    )
    cfg["calendar"]["closedWeekdays"] = [0, 6]
    tick = {"t": 0.0}

    def exhausted_clock() -> float:
        val = tick["t"]
        tick["t"] += 10.0  # exhausts 1.0s budget before attempt 1 even runs!
        return val

    res = optimize_normal_month(cfg, seed=0, total_budget_seconds=1.0, clock=exhausted_clock)
    assert res.status == "NO_SOLUTION_FOUND"
    assert res.proof_scope == "PARTIAL_PRE_REST_SEARCH"
    assert res.actual_assignments == ()
    assert res.proven_prefix == 0


def test_solve_candidates_respects_other_patterns():
    # Required fix: solve_candidates must honor Metrics.other_patterns (0, 1, or 3 patterns) identically to scoring.score().
    zeros2 = ((0, 0),)
    goals = ((0, 0),)
    # Candidate 0: 3rd pattern in other_patterns has spread 2 -> worse on layer 16!
    # Candidate 1: 3rd pattern in other_patterns has spread 0 -> better on layer 16!
    # Both have identical bc & ab (zeros), so ignoring other_patterns would fail to distinguish them.
    c_worse = Metrics(
        singles=(0, 0), hours=(480, 480), capacities=(480, 480),
        weekly_singles=zeros2, late=zeros2, ac=zeros2, early=zeros2,
        bc=zeros2, ab=zeros2, late_targets=goals, ac_targets=goals, early_targets=goals,
        other_patterns=(zeros2, zeros2, ((2, 0),)),
    )
    c_better = Metrics(
        singles=(0, 0), hours=(480, 480), capacities=(480, 480),
        weekly_singles=zeros2, late=zeros2, ac=zeros2, early=zeros2,
        bc=zeros2, ab=zeros2, late_targets=goals, ac_targets=goals, early_targets=goals,
        other_patterns=(zeros2, zeros2, ((1, 1),)),
    )
    assert score(c_better) < score(c_worse)
    res = solve_candidates([c_worse, c_better])
    assert res["status"] == "OPTIMAL"
    assert res["selected"] == 1
    assert res["score"] == score(c_better)

    # Also verify empty other_patterns=() gives 0 on layers 16..18 even if legacy bc/ab are non-zero.
    c_empty = Metrics(
        singles=(0, 0), hours=(480, 480), capacities=(480, 480),
        weekly_singles=zeros2, late=zeros2, ac=zeros2, early=zeros2,
        bc=((3, 0),), ab=((3, 0),), late_targets=goals, ac_targets=goals, early_targets=goals,
        other_patterns=(),
    )
    res_empty = solve_candidates([c_empty])
    assert res_empty["status"] == "OPTIMAL"
    assert res_empty["score"] == score(c_empty)
    assert res_empty["score"][15:18] == (0, 0, 0)


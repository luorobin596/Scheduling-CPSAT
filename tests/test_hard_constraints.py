from copy import deepcopy
from dataclasses import replace
from datetime import date
from uuid import UUID

from scheduling.calendar import expand
from scheduling.contracts import Configuration
from scheduling.domain import Assignment
from scheduling.normal import build_normal_month, normal, solve_legal_normal_month
from scheduling.rest import build_month_input
from scheduling.staffing import daily_role_minimums
from scheduling.validation import violations
from tests.conftest import make_month_config, uid


def test_automatic_daily_distinct_minimums_follow_actual_open_shifts(artificial):
    cfg = make_month_config(artificial, month="2026-12", open_weekdays=[1, 6], applicable_weekdays=[1])
    role = uid(2)
    cfg["coverage"] = {
        "countingMode": "INDEPENDENT",
        "slots": [
            {"weekday": row["weekday"], "shiftId": shift, "roleId": item["roleId"],
             "targetCount": 1, "minimumFullTime": int(item["roleId"] == role), "maximumCount": 1}
            for row in cfg["calendar"]["weeklyOpen"] for shift in row["shiftIds"] for item in cfg["roles"]
        ],
    }
    config = Configuration.model_validate(cfg)
    orthopedic = UUID(role)
    early, midday, late = (UUID(shift["shiftId"]) for shift in cfg["shifts"])
    all_shifts = {early, midday, late}
    assert daily_role_minimums(config, 1, all_shifts, set(), 2) == {orthopedic: 2}
    assert daily_role_minimums(config, 6, {early, midday}, set(), 2) == {orthopedic: 1}
    assert daily_role_minimums(config, 1, all_shifts, {(late, orthopedic)}, 2) == {orthopedic: 1}
    assert daily_role_minimums(config, 1, set(), set(), 2) == {}

    cfg["shifts"][1].update(startTime="11:00", endTime="15:00")
    overlapping = Configuration.model_validate(cfg)
    assert daily_role_minimums(overlapping, 6, {early, midday}, set(), 2) == {orthopedic: 2}


def test_automatic_shared_minimum_accounts_for_other_active_roles(artificial):
    del artificial["coverage"]["dailyDistinctMinimums"]
    artificial["coverage"]["slots"][0]["minimumFullTime"] = 3
    config = Configuration.model_validate(artificial)
    shift, orthopedic, pediatric = (UUID(uid(i)) for i in (1, 2, 3))
    assert daily_role_minimums(config, 1, {shift}, set(), 2) == {orthopedic: 2, pediatric: 1}
    assert daily_role_minimums(config, 1, {shift}, {(shift, pediatric)}, 2) == {orthopedic: 3}


def three_role_fixture(artificial):
    first = artificial["staff"][0]
    artificial["staff"] = [
        {**deepcopy(first), "staffId": uid(i), "roleIds": [uid(3) if i == 6 else uid(2)]}
        for i in (4, 5, 6, 7)
    ]
    artificial["staff"][-1]["employmentType"] = "PT"
    return Configuration.model_validate(artificial)


def test_shared_three_with_minimum_one_and_part_timer(artificial):
    c = three_role_fixture(artificial)
    days = [d for d in expand(c) if d.date.isoformat() == "2026-11-02"]
    rows = normal(c, days, {})
    assert rows is not None and len(rows) == 3
    assert {r.staff_id for r in rows} == {UUID(uid(i)) for i in (4, 5, 6)}
    assert {r.role_id for r in rows if r.staff_id == UUID(uid(6))} == {UUID(uid(3))}
    assert not violations(c, days, {}, rows)


def test_validator_rejects_arbitrary_off_and_duplicate_assignment(artificial):
    c = three_role_fixture(artificial)
    days = [d for d in expand(c) if d.date.isoformat() == "2026-11-02"]
    assert violations(c, days, {}, [])
    rows = normal(c, days, {})
    assert violations(c, days, {}, rows + rows[:1])
    assert violations(c, days, {}, [replace(rows[0], staff_id=UUID(uid(7))), *rows[1:]])


def test_preserve_shared_minimum_when_fixed_role_closes(artificial):
    # The other role must absorb the entire shared hard minimum.
    c = three_role_fixture(artificial)
    config = c.model_dump(by_alias=True, mode="json")
    config["coverage"]["slots"][0]["minimumFullTime"] = 2
    config["fixedAssignments"] = [{
        "templateId": uid(33), "weekday": 1, "shiftId": uid(1), "roleId": uid(3),
        "staffId": uid(6), "allowSubstitution": False,
    }]
    config["requests"] = [{"staffId": uid(6), "submissionState": "SUBMITTED", "days": [
        {"date": "2026-11-02", "kind": "FULL_OFF", "offShiftIds": []}]}]
    c = Configuration.model_validate(config)
    days = [d for d in expand(c) if d.date.isoformat() == "2026-11-02"]
    rows = normal(c, days, {})
    assert len(rows) == 2 and all(r.role_id == UUID(uid(2)) for r in rows)
    assert not violations(c, days, {}, rows)
    config["fixedAssignments"][0]["allowSubstitution"] = True
    c = Configuration.model_validate(config)
    days = [d for d in expand(c) if d.date.isoformat() == "2026-11-02"]
    assert normal(c, days, {}) is None
    config["staff"][0]["roleIds"].append(uid(3))
    c = Configuration.model_validate(config)
    rows = normal(c, days, {})
    assert any(r.staff_id == UUID(uid(4)) and r.role_id == UUID(uid(3)) for r in rows)
    assert not violations(c, days, {}, rows)


def _substitution_conflict_config(artificial):
    # CPF-REQ-009 (Task 1.1): Monday has shifts A(uid 1), B(uid 6), C(uid 7).
    # Original fixed staff (uid 10) is fixed on C for role R2 (uid 3, allowSubstitution=True) and takes FULL_OFF on 2026-11-02.
    # Candidates qualified for R2:
    # - 甲 (uid 11): has 2 immovable fixed shifts on A and B (daily limit reached)
    # - 乙 (uid 12): has an immovable fixed shift on C for R1 (same-shift conflict)
    # - 丙 (uid 13): qualified for R2 and available on C (the ONLY legal substitute)
    # Plus 丁 (uid 14) on R1 so all slots have enough FT coverage.
    # 2026-11 Mon-Fri open (closedWeekdays=[0, 6]) -> allowance = 0 so pre-rest doesn't interfere.
    cfg = make_month_config(
        artificial,
        month="2026-11",
        open_weekdays=[1, 2, 3, 4, 5],
        applicable_weekdays=[1, 2, 3, 4, 5],
    )
    r1, r2 = uid(2), uid(3)
    s_a, s_b, s_c = uid(1), uid(6), uid(7)
    for slot in cfg["coverage"]["slots"]:
        slot["targetCount"] = 2
        slot["minimumFullTime"] = 1
        slot["maximumCount"] = 4
        slot["roleRequirements"] = [
            {"roleId": r1, "minimumCount": 0, "maximumCount": 4},
            {"roleId": r2, "minimumCount": 0, "maximumCount": 2},
        ]
        if slot["weekday"] == 1 and slot["shiftId"] == s_c:
            slot["roleRequirements"] = [
                {"roleId": r1, "minimumCount": 1, "maximumCount": 3},
                {"roleId": r2, "minimumCount": 1, "maximumCount": 1},
            ]
    weekly = deepcopy(cfg["calendar"]["weeklyOpen"])
    cfg["staff"] = [
        {"staffId": uid(10), "employeeNumber": None, "employmentType": "FT", "name": "原固定人", "roleIds": [r1, r2], "availableWeekly": deepcopy(weekly)},
        {"staffId": uid(11), "employeeNumber": None, "employmentType": "FT", "name": "人工甲滿兩節", "roleIds": [r1, r2], "availableWeekly": deepcopy(weekly)},
        {"staffId": uid(12), "employeeNumber": None, "employmentType": "FT", "name": "人工乙同時段固定", "roleIds": [r1, r2], "availableWeekly": deepcopy(weekly)},
        {"staffId": uid(13), "employeeNumber": None, "employmentType": "FT", "name": "人工丙合法代班", "roleIds": [r1, r2], "availableWeekly": deepcopy(weekly)},
        {"staffId": uid(14), "employeeNumber": None, "employmentType": "FT", "name": "人工丁支援", "roleIds": [r1], "availableWeekly": deepcopy(weekly)},
    ]
    cfg["fixedAssignments"] = [
        {"templateId": uid(50), "weekday": 1, "shiftId": s_c, "roleId": r2, "staffId": uid(10), "allowSubstitution": True},
        {"templateId": uid(51), "weekday": 1, "shiftId": s_a, "roleId": r1, "staffId": uid(11), "allowSubstitution": False},
        {"templateId": uid(52), "weekday": 1, "shiftId": s_b, "roleId": r1, "staffId": uid(11), "allowSubstitution": False},
        {"templateId": uid(53), "weekday": 1, "shiftId": s_c, "roleId": r1, "staffId": uid(12), "allowSubstitution": False},
    ]
    cfg["requests"] = [
        {"staffId": uid(10), "submissionState": "SUBMITTED", "days": [
            {"date": "2026-11-02", "kind": "FULL_OFF", "offShiftIds": []}
        ]},
    ]
    return cfg


def test_substitution_filters_two_shift_and_slot_conflicts_and_diagnoses_when_none_left(artificial):
    # Task 1.1 (CPF-REQ-009): 甲 has 2 immovable fixed shifts, 乙 has immovable fixed shift on C,
    # only 丙 can substitute on (2026-11-02, C, R2). Removing 丙 produces exact NO_LEGAL_SUBSTITUTE diagnosis.
    cfg = _substitution_conflict_config(artificial)
    target_day = date(2026, 11, 2)
    s_c, r2 = UUID(uid(7)), UUID(uid(3))
    p_orig, p_a, p_b, p_c = UUID(uid(10)), UUID(uid(11)), UUID(uid(12)), UUID(uid(13))

    res = solve_legal_normal_month(cfg, seed=1)
    assert res.status == "FEASIBLE"
    assert not res.validation_errors
    assert len(res.substitution_needs) == 1
    need = res.substitution_needs[0]
    assert (need.date, need.shift_id, need.role_id, need.original_staff_id) == (target_day, s_c, r2, p_orig)
    assert need.eligible_candidates == (p_c,)
    assert "DAILY_SHIFT_LIMIT_REACHED" in need.excluded_reasons[p_a]
    assert "FIXED_SHIFT_CONFLICT" in need.excluded_reasons[p_b]
    assert any(
        a.date == target_day and a.shift_id == s_c and a.role_id == r2 and a.staff_id == p_c
        for a in res.actual_assignments
    )

    # Now 丙 also takes FULL_OFF on 2026-11-02 -> NO legal substitute remains -> INFEASIBLE with exact diagnostic.
    cfg["requests"].append({
        "staffId": uid(13),
        "submissionState": "SUBMITTED",
        "days": [{"date": "2026-11-02", "kind": "FULL_OFF", "offShiftIds": []}],
    })
    failed = solve_legal_normal_month(cfg, seed=1)
    assert failed.status == "INFEASIBLE"
    assert failed.all_combinations_exhausted is True
    assert any(
        d.code == "NO_LEGAL_SUBSTITUTE"
        and d.rule_id == "CPF-REQ-009"
        and d.date == target_day
        and d.shift_id == s_c
        and d.role_id == r2
        and d.original_staff_id == p_orig
        for d in failed.diagnostics
    )


def test_full_month_hard_constraints_closures_multiple_substitutes_and_virtual_isolation(artificial):
    # Task 1.2 + Task 2.2 (CPF-REQ-004..010 / 016 / 019):
    # 2027-03 Mon-Fri open (allowance=0), 2027-03-31 Wed special closed (triggers virtual_weekly),
    # 2027-04-01 Thu out-of-month boundary.
    # - Fixed R2 on Thu A (uid 20, allowSubstitution=True): 2027-03-04 original off -> BOTH uid 21 & uid 22 remain free substitutes in CP-SAT!
    # - Fixed R2 on Tue A (uid 20, allowSubstitution=False): 2027-03-02 original off -> role R2 closes on (3/2, A), shared total still >= 2!
    # - Daily distinct minimum: Mon R1 >= 2 distinct staff.
    # - Virtual days (2027-03-31 & 2027-04-01..02) appear ONLY in virtual_assignments, NEVER in actual_assignments.
    cfg = make_month_config(
        artificial,
        month="2027-03",
        open_weekdays=[1, 2, 3, 4, 5],
        applicable_weekdays=[1, 2, 3, 4, 5],
        closed_dates=["2027-03-31"],
    )
    r1, r2 = uid(2), uid(3)
    s_a, s_b, s_c = uid(1), uid(6), uid(7)
    for slot in cfg["coverage"]["slots"]:
        slot["targetCount"] = 2
        slot["minimumFullTime"] = 2
        slot["maximumCount"] = 3
        slot["roleRequirements"] = [
            {"roleId": r1, "minimumCount": 0, "maximumCount": 3},
            {"roleId": r2, "minimumCount": 0, "maximumCount": 1},
        ]
        if slot["weekday"] in (2, 4) and slot["shiftId"] == s_a:
            slot["roleRequirements"] = [
                {"roleId": r1, "minimumCount": 0, "maximumCount": 3},
                {"roleId": r2, "minimumCount": 1, "maximumCount": 1},
            ]
    cfg["coverage"]["dailyDistinctMinimums"] = [{"weekday": 1, "roleId": r1, "minimumCount": 2}]
    weekly = deepcopy(cfg["calendar"]["weeklyOpen"])
    cfg["staff"] = [
        {"staffId": uid(20), "employeeNumber": None, "employmentType": "FT", "name": "固定原人", "roleIds": [r1, r2], "availableWeekly": deepcopy(weekly)},
        {"staffId": uid(21), "employeeNumber": None, "employmentType": "FT", "name": "代班候選一", "roleIds": [r1, r2], "availableWeekly": deepcopy(weekly)},
        {"staffId": uid(22), "employeeNumber": None, "employmentType": "FT", "name": "代班候選二", "roleIds": [r1, r2], "availableWeekly": deepcopy(weekly)},
        {"staffId": uid(23), "employeeNumber": None, "employmentType": "FT", "name": "一般正職", "roleIds": [r1], "availableWeekly": deepcopy(weekly)},
        {"staffId": uid(24), "employeeNumber": None, "employmentType": "PT", "name": "兼職人員", "roleIds": [r1, r2], "availableWeekly": deepcopy(weekly)},
    ]
    cfg["fixedAssignments"] = [
        {"templateId": uid(60), "weekday": 2, "shiftId": s_a, "roleId": r2, "staffId": uid(20), "allowSubstitution": False},
        {"templateId": uid(61), "weekday": 4, "shiftId": s_a, "roleId": r2, "staffId": uid(20), "allowSubstitution": True},
    ]
    cfg["requests"] = [
        {"staffId": uid(20), "submissionState": "SUBMITTED", "days": [
            {"date": "2027-03-02", "kind": "FULL_OFF", "offShiftIds": []},
            {"date": "2027-03-04", "kind": "FULL_OFF", "offShiftIds": []},
        ]},
    ]

    res = solve_legal_normal_month(cfg, seed=3)
    assert res.status == "FEASIBLE"
    assert not res.validation_errors

    # Original fixed staff locked on available Tue 3/9 and Thu 3/11 (CPF-REQ-008)
    assert any(a == Assignment(UUID(uid(20)), date(2027, 3, 9), UUID(s_a), UUID(r2)) for a in res.actual_assignments)
    assert any(a == Assignment(UUID(uid(20)), date(2027, 3, 11), UUID(s_a), UUID(r2)) for a in res.actual_assignments)

    # Role closure on Tue 3/2 (CPF-REQ-010): no R2 on (3/2, A), shared total >= 2 preserved
    assert any(
        c.date == date(2027, 3, 2) and c.shift_id == UUID(s_a) and c.role_id == UUID(r2)
        for c in res.role_closures
    )
    mar02_a = [a for a in res.actual_assignments if a.date == date(2027, 3, 2) and a.shift_id == UUID(s_a)]
    assert len(mar02_a) >= 2 and all(a.role_id == UUID(r1) for a in mar02_a)

    # Multiple legal substitutes on Thu 3/4 remain free in CP-SAT model (neither pre-picked by ID!)
    built = build_normal_month(res.month_input)
    thu04_sub_vars = {
        row.staff_id
        for row in built.actual_variables
        if row.date == date(2027, 3, 4) and row.shift_id == UUID(s_a) and row.role_id == UUID(r2)
    }
    assert thu04_sub_vars == {UUID(uid(21)), UUID(uid(22))}

    # Virtual weekly-pattern days (2027-03-31 special closed & 2027-04-01 out-of-month):
    # ZERO actual assignments; valid virtual assignments including Thu 4/1 fixed template!
    actual_dates = {a.date for a in res.actual_assignments}
    virtual_dates = {a.date for a in res.virtual_assignments}
    assert date(2027, 3, 31) not in actual_dates
    assert date(2027, 4, 1) not in actual_dates
    assert all(d.month == 3 for d in actual_dates)
    assert date(2027, 3, 31) in virtual_dates
    assert date(2027, 4, 1) in virtual_dates
    assert any(a == Assignment(UUID(uid(20)), date(2027, 4, 1), UUID(s_a), UUID(r2)) for a in res.virtual_assignments)

    # Independent validator catches deliberate tampering, including leaking virtual 3/31 into actual_assignments!
    c = res.month_input.config
    rests_map = {sid: plan.rest_dates for sid, plan in res.month_input.rest_plans.items()}
    in_month_days = res.month_input.in_month_days
    assert not violations(c, in_month_days, rests_map, res.actual_assignments, virtual_assignments=res.virtual_assignments)

    leaked_virtual = (*res.actual_assignments, Assignment(UUID(uid(23)), date(2027, 3, 31), UUID(s_a), UUID(r1)))
    assert "ASSIGNMENT_ON_SPECIAL_CLOSED" in violations(c, in_month_days, rests_map, leaked_virtual)

    leaked_out_of_month = (*res.actual_assignments, Assignment(UUID(uid(23)), date(2027, 4, 1), UUID(s_a), UUID(r1)))
    assert violations(c, in_month_days, rests_map, leaked_out_of_month)

    # Tampering fixed assignment on 2027-03-09 (replacing uid 20 with uid 21) -> MISSING_FIXED
    tampered_fixed = [
        replace(a, staff_id=UUID(uid(21))) if a == Assignment(UUID(uid(20)), date(2027, 3, 9), UUID(s_a), UUID(r2)) else a
        for a in res.actual_assignments
    ]
    assert "MISSING_FIXED" in violations(c, in_month_days, rests_map, tampered_fixed)


def test_pre_rest_reselection_retry_exhaustion_and_deadline_branches(artificial):
    # Task 2.1 (CPF-REQ-023 / CPF-REQ-029):
    # Feb 2026: Sun closed -> allowance = 4 days. Staff uid(30) is the ONLY staff qualified for R2,
    # and Mon 2026-02-02 requires R2 >= 1!
    # Give uid(30) 3 FULL_OFF days (2/3, 2/4, 2/5) so whole_days_needed = 1 (shortfall 8h).
    # - Combo 1 picks 2026-02-02 -> unique R2 staff absent -> INFEASIBLE!
    # - Combo 2 picks 2026-02-09 (where R2 min is 0) -> FEASIBLE!
    cfg = make_month_config(
        artificial,
        month="2026-02",
        open_weekdays=[1, 2, 3, 4, 5, 6],
        applicable_weekdays=[1, 2, 3, 4, 5],
    )
    r1, r2 = uid(2), uid(3)
    s_a, s_b, s_c = uid(1), uid(6), uid(7)
    for slot in cfg["coverage"]["slots"]:
        slot["targetCount"] = 2
        slot["minimumFullTime"] = 1
        slot["maximumCount"] = 3
        slot["roleRequirements"] = [
            {"roleId": r1, "minimumCount": 0, "maximumCount": 3},
            {"roleId": r2, "minimumCount": 0, "maximumCount": 1},
        ]
        # Only Mondays (weekday 1) shift A requires R2 >= 1; make uid(30) only available on Mon 2/2 and Tue 2/10!
        if slot["weekday"] == 1 and slot["shiftId"] == s_a:
            slot["roleRequirements"] = [
                {"roleId": r1, "minimumCount": 0, "maximumCount": 3},
                {"roleId": r2, "minimumCount": 1, "maximumCount": 1},
            ]
    weekly = deepcopy(cfg["calendar"]["weeklyOpen"])
    cfg["staff"] = [
        # uid(30): ONLY person with R2! Needs 1 pre-rest day.
        {"staffId": uid(30), "employeeNumber": None, "employmentType": "FT", "name": "唯一專責", "roleIds": [r1, r2], "availableWeekly": deepcopy(weekly)},
        {"staffId": uid(31), "employeeNumber": None, "employmentType": "FT", "name": "支援甲", "roleIds": [r1], "availableWeekly": deepcopy(weekly)},
        {"staffId": uid(32), "employeeNumber": None, "employmentType": "FT", "name": "支援乙", "roleIds": [r1], "availableWeekly": deepcopy(weekly)},
    ]
    # Give uid(30) 3 full off days (Tue 2/3, Wed 2/4, Thu 2/5) -> needs 1 pre-rest day.
    # Give uid(31) and uid(32) 4 full off days so they need 0 pre-rest days (keeps combo space clean).
    cfg["requests"] = [
        {"staffId": uid(30), "submissionState": "SUBMITTED", "days": [
            {"date": "2026-02-03", "kind": "FULL_OFF", "offShiftIds": []},
            {"date": "2026-02-04", "kind": "FULL_OFF", "offShiftIds": []},
            {"date": "2026-02-05", "kind": "FULL_OFF", "offShiftIds": []},
        ]},
        {"staffId": uid(31), "submissionState": "SUBMITTED", "days": [
            {"date": d, "kind": "FULL_OFF", "offShiftIds": []}
            for d in ("2026-02-11", "2026-02-12", "2026-02-13", "2026-02-14")
        ]},
        {"staffId": uid(32), "submissionState": "SUBMITTED", "days": [
            {"date": d, "kind": "FULL_OFF", "offShiftIds": []}
            for d in ("2026-02-18", "2026-02-19", "2026-02-20", "2026-02-21")
        ]},
    ]
    p30 = UUID(uid(30))

    # Branch 1: First combo picks Monday 2/2 (infeasible), second combo picks Tuesday 2/10 (feasible).
    retried = solve_legal_normal_month(
        cfg,
        candidate_rest_combinations=[
            {p30: (date(2026, 2, 2),)},
            {p30: (date(2026, 2, 10),)},
        ],
    )
    assert retried.status == "FEASIBLE"
    assert retried.stop_reason == "FEASIBLE_FOUND"
    assert len(retried.attempts) == 2
    assert retried.attempts[0].status == "INFEASIBLE"
    assert retried.attempts[1].status == "FEASIBLE"
    assert retried.month_input.rest_plans[p30].rest_dates == (date(2026, 2, 10),)
    assert not retried.validation_errors

    # Branch 2: Deadline expires after trying only 1 infeasible combo while many valid combos remain -> NO_SOLUTION_FOUND!
    ticks = iter([0.0, 0.1, 1.0, 2.0])
    timed_out = solve_legal_normal_month(
        cfg,
        total_budget_seconds=0.5,
        per_attempt_seconds=0.5,
        candidate_rest_combinations=[
            {p30: (date(2026, 2, 2),)},
            {p30: (date(2026, 2, 10),)},
        ],
        clock=lambda: next(ticks, 10.0),
    )
    assert timed_out.status == "NO_SOLUTION_FOUND"
    assert timed_out.stop_reason == "TIME_LIMIT_REACHED"
    assert timed_out.all_combinations_exhausted is False
    assert len(timed_out.attempts) == 1
    assert timed_out.attempts[0].status == "INFEASIBLE"

    # Branch 3: All combinations genuinely exhausted & infeasible -> INFEASIBLE!
    # Restrict uid(30) regular availability to ONLY Mondays (4 Mondays, every Monday requires R2 >= 1).
    # With 3 full off days on Tue-Thu impossible, instead remove requests so uid(30) needs 4 rest days on 4 Mondays -> only 1 combo, infeasible!
    exhausted_cfg = deepcopy(cfg)
    exhausted_cfg["staff"][0]["availableWeekly"] = [w for w in weekly if w["weekday"] == 1]
    exhausted_cfg["requests"] = [r for r in exhausted_cfg["requests"] if r["staffId"] != uid(30)]
    exhausted = solve_legal_normal_month(exhausted_cfg, seed=0)
    assert exhausted.status == "INFEASIBLE"
    assert exhausted.stop_reason == "ALL_COMBINATIONS_INFEASIBLE"
    assert exhausted.all_combinations_exhausted is True
    assert len(exhausted.attempts) == 1

    # Branch 4: Automatic small-space enumeration without explicit candidate_rest_combinations finds feasible combo.
    # uid(30) is available on Mon & Tue (8 days), with 3 Tuesdays off -> 5 candidates (4 Mondays + Tue 2/10),
    # needs 1 pre-rest -> only Tue 2/10 is feasible out of 5 combos. Add uid(33) so Wed-Sat stay covered.
    auto_cfg = deepcopy(cfg)
    auto_cfg["staff"][0]["availableWeekly"] = [w for w in weekly if w["weekday"] in (1, 2)]
    auto_cfg["staff"].append(
        {"staffId": uid(33), "employeeNumber": None, "employmentType": "FT", "name": "支援丙", "roleIds": [r1], "availableWeekly": deepcopy(weekly)}
    )
    auto_cfg["requests"] = [
        {"staffId": uid(30), "submissionState": "SUBMITTED", "days": [
            {"date": "2026-02-03", "kind": "FULL_OFF", "offShiftIds": []},
            {"date": "2026-02-17", "kind": "FULL_OFF", "offShiftIds": []},
            {"date": "2026-02-24", "kind": "FULL_OFF", "offShiftIds": []},
        ]},
        *cfg["requests"][1:],
        {"staffId": uid(33), "submissionState": "SUBMITTED", "days": [
            {"date": d, "kind": "FULL_OFF", "offShiftIds": []}
            for d in ("2026-02-25", "2026-02-26", "2026-02-27", "2026-02-28")
        ]},
    ]
    auto_res = solve_legal_normal_month(auto_cfg, seed=0, max_attempts=10)
    assert auto_res.status == "FEASIBLE"
    assert auto_res.month_input.rest_plans[p30].rest_dates == (date(2026, 2, 10),)
    assert not auto_res.validation_errors


def test_multiple_legal_substitutes_are_both_selectable_for_downstream_ranking(artificial):
    # CPF-REQ-009 / Task 2.2: Both legal substitutes remain free in the CP-SAT feasible region
    # so optimize-month-fairness can pick whichever yields a better 19-component vector.
    from ortools.sat.python import cp_model

    cfg = make_month_config(
        artificial,
        month="2027-03",
        open_weekdays=[1, 2, 3, 4, 5],
        applicable_weekdays=[1, 2, 3, 4, 5],
    )
    r1, r2 = uid(2), uid(3)
    s_a = uid(1)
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
        {"staffId": uid(20), "employeeNumber": None, "employmentType": "FT", "name": "原固定", "roleIds": [r1, r2], "availableWeekly": deepcopy(weekly)},
        {"staffId": uid(21), "employeeNumber": None, "employmentType": "FT", "name": "候選甲", "roleIds": [r1, r2], "availableWeekly": deepcopy(weekly)},
        {"staffId": uid(22), "employeeNumber": None, "employmentType": "FT", "name": "候選乙", "roleIds": [r1, r2], "availableWeekly": deepcopy(weekly)},
        {"staffId": uid(23), "employeeNumber": None, "employmentType": "FT", "name": "支援丙", "roleIds": [r1], "availableWeekly": deepcopy(weekly)},
    ]
    cfg["fixedAssignments"] = [
        {"templateId": uid(61), "weekday": 4, "shiftId": s_a, "roleId": r2, "staffId": uid(20), "allowSubstitution": True},
    ]
    cfg["requests"] = [
        {"staffId": uid(20), "submissionState": "SUBMITTED", "days": [
            {"date": "2027-03-04", "kind": "FULL_OFF", "offShiftIds": []},
        ]},
    ]
    month_input = build_month_input(cfg, seed=0)
    for chosen_sub in (UUID(uid(21)), UUID(uid(22))):
        built = build_normal_month(month_input)
        target = Assignment(chosen_sub, date(2027, 3, 4), UUID(s_a), UUID(r2))
        assert target in built.actual_variables
        built.model.add(built.actual_variables[target] == 1)
        solver = cp_model.CpSolver()
        solver.parameters.num_search_workers = 1
        assert solver.solve(built.model) in (cp_model.OPTIMAL, cp_model.FEASIBLE)


def test_validator_catches_tampered_staff_shift_shared_total_distinct_and_virtual(artificial):
    # Task 2.2: independent validator catches every tampering dimension from raw config.
    cfg = make_month_config(
        artificial,
        month="2027-03",
        open_weekdays=[1, 2, 3, 4, 5],
        applicable_weekdays=[1, 2, 3, 4, 5],
        closed_dates=["2027-03-31"],
    )
    r1, r2 = uid(2), uid(3)
    s_a, s_b, s_c = uid(1), uid(6), uid(7)
    for slot in cfg["coverage"]["slots"]:
        slot["targetCount"] = 2
        slot["minimumFullTime"] = 2
        slot["maximumCount"] = 3
        slot["roleRequirements"] = [
            {"roleId": r1, "minimumCount": 0, "maximumCount": 3},
            {"roleId": r2, "minimumCount": 0, "maximumCount": 1},
        ]
    cfg["coverage"]["dailyDistinctMinimums"] = [{"weekday": 1, "roleId": r1, "minimumCount": 2}]
    weekly = deepcopy(cfg["calendar"]["weeklyOpen"])
    cfg["staff"] = [
        {"staffId": uid(40), "employeeNumber": None, "employmentType": "FT", "name": "正職一", "roleIds": [r1, r2], "availableWeekly": deepcopy(weekly)},
        {"staffId": uid(41), "employeeNumber": None, "employmentType": "FT", "name": "正職二", "roleIds": [r1, r2], "availableWeekly": deepcopy(weekly)},
        {"staffId": uid(42), "employeeNumber": None, "employmentType": "FT", "name": "正職三", "roleIds": [r1], "availableWeekly": deepcopy(weekly)},
        {"staffId": uid(43), "employeeNumber": None, "employmentType": "FT", "name": "正職四", "roleIds": [r1], "availableWeekly": deepcopy(weekly)},
    ]
    cfg["fixedAssignments"] = [
        {"templateId": uid(70), "weekday": 4, "shiftId": s_a, "roleId": r2, "staffId": uid(40), "allowSubstitution": False},
    ]
    res = solve_legal_normal_month(cfg, seed=0)
    assert res.status == "FEASIBLE"
    c = res.month_input.config
    in_month = res.month_input.in_month_days
    rests = {sid: p.rest_dates for sid, p in res.month_input.rest_plans.items()}

    # 1. Shared total dropped below minimumFullTime (remove all but 1 assignment on 2027-03-01 shift A)
    mon_a = [a for a in res.actual_assignments if a.date == date(2027, 3, 1) and a.shift_id == UUID(s_a)]
    dropped_shared = [a for a in res.actual_assignments if a not in mon_a[1:]]
    assert "SHIFT_COUNT" in violations(c, in_month, rests, dropped_shared)

    # 2. Same staff assigned to 2 roles in the same shift
    dup_role_same_shift = (*res.actual_assignments, Assignment(UUID(uid(40)), date(2027, 3, 1), UUID(s_a), UUID(r1)),
                           Assignment(UUID(uid(40)), date(2027, 3, 1), UUID(s_a), UUID(r2)))
    assert "SAME_SHIFT_MULTI_ROLE" in violations(c, in_month, rests, dup_role_same_shift)

    # 3. Same staff given 3 shifts on one day (DAILY_LIMIT_OR_OVERLAP)
    three_shifts = [a for a in res.actual_assignments if not (a.date == date(2027, 3, 1) and a.staff_id == UUID(uid(40)))]
    three_shifts.extend([
        Assignment(UUID(uid(40)), date(2027, 3, 1), UUID(s_a), UUID(r1)),
        Assignment(UUID(uid(40)), date(2027, 3, 1), UUID(s_b), UUID(r1)),
        Assignment(UUID(uid(40)), date(2027, 3, 1), UUID(s_c), UUID(r1)),
    ])
    assert "DAILY_LIMIT_OR_OVERLAP" in violations(c, in_month, rests, three_shifts)

    # 4. Tampered virtual_assignments containing an actual non-virtual day
    bad_virtual = (*res.virtual_assignments, Assignment(UUID(uid(40)), date(2027, 3, 1), UUID(s_a), UUID(r1)))
    assert "VIRTUAL_ASSIGNMENT_ON_NON_VIRTUAL_DAY" in violations(
        c, in_month, rests, res.actual_assignments, virtual_assignments=bad_virtual
    )

    # 5. Tampered rests colliding with a fixed-assignment day (Thu 2027-03-04)
    tampered_rests = {**rests, UUID(uid(40)): (date(2027, 3, 4),)}
    assert "PRE_REST_CONFLICT" in violations(c, in_month, tampered_rests, res.actual_assignments)

    # 6. Out-of-month pre-rest, duplicate pre-rest, and non-FT/unknown pre-rest
    assert "PRE_REST_CONFLICT" in violations(c, in_month, {UUID(uid(40)): (date(2027, 4, 1),)}, res.actual_assignments)
    assert "PRE_REST_CONFLICT" in violations(
        c, in_month, {UUID(uid(40)): (date(2027, 3, 1), date(2027, 3, 1))}, res.actual_assignments
    )
    assert "PRE_REST_CONFLICT" in violations(c, in_month, {UUID(uid(99)): (date(2027, 3, 1),)}, res.actual_assignments)

    # 7. Out-of-month actual assignment flagged even when caller passes full expanded days
    leaked_oom = (*res.actual_assignments, Assignment(UUID(uid(40)), date(2027, 4, 1), UUID(s_a), UUID(r1)))
    assert "ASSIGNMENT_OUT_OF_MONTH" in violations(c, res.month_input.days, rests, leaked_oom)

    # 8. DAILY_ROLE_MINIMUM tampered (force all Mon 3/1 R1 shifts onto single staff uid 42)
    single_r1_mon = [
        replace(a, staff_id=UUID(uid(42))) if (a.date == date(2027, 3, 1) and a.role_id == UUID(r1)) else a
        for a in res.actual_assignments
    ]
    assert "DAILY_ROLE_MINIMUM" in violations(c, in_month, rests, single_r1_mon)

    # 9. ROLE_COUNT tampered (exceed R2 maximumCount=1 on Mon 3/1 shift A)
    extra_r2 = (
        *res.actual_assignments,
        Assignment(UUID(uid(40)), date(2027, 3, 1), UUID(s_a), UUID(r2)),
        Assignment(UUID(uid(41)), date(2027, 3, 1), UUID(s_a), UUID(r2)),
    )
    assert "ROLE_COUNT" in violations(c, in_month, rests, extra_r2)

    # 10. MISSING_REQUESTED_SHIFT detected when a derived PARTIAL_OFF required shift is dropped
    req_cfg = deepcopy(cfg)
    req_cfg["requests"] = [
        {"staffId": uid(42), "submissionState": "SUBMITTED", "days": [
            {"date": "2027-03-01", "kind": "PARTIAL_OFF", "offShiftIds": [s_a, s_b]},
        ]}
    ]
    req_res = solve_legal_normal_month(req_cfg, seed=0)
    assert req_res.status == "FEASIBLE"
    dropped_req = [
        a for a in req_res.actual_assignments
        if not (a.date == date(2027, 3, 1) and a.staff_id == UUID(uid(42)) and a.shift_id == UUID(s_c))
    ]
    assert "MISSING_REQUESTED_SHIFT" in violations(
        req_res.month_input.config, req_res.month_input.in_month_days, {}, dropped_req
    )


def test_overlapping_shifts_enforced_in_solver_substitution_and_validator(artificial):
    # Critical regression (CPF-REQ-005 / CPF-REQ-009):
    # Staggered overlap (08:00-12:00 vs 10:00-14:00) AND same-start overlap (08:00-12:00 vs 08:00-10:00).
    cfg = make_month_config(
        artificial,
        month="2026-11",
        open_weekdays=[1, 2, 3, 4, 5],
        applicable_weekdays=[1, 2, 3, 4, 5],
    )
    s_a, s_stagger, s_same_start = uid(1), uid(6), uid(7)
    r1, r2 = uid(2), uid(3)
    cfg["shifts"] = [
        {"shiftId": s_a, "name": "主班", "startTime": "08:00", "endTime": "12:00", "paidMinutes": 240},
        {"shiftId": s_stagger, "name": "錯開重疊班", "startTime": "10:00", "endTime": "14:00", "paidMinutes": 240},
        {"shiftId": s_same_start, "name": "同起點重疊班", "startTime": "08:00", "endTime": "12:00", "paidMinutes": 240},
    ]
    for slot in cfg["coverage"]["slots"]:
        slot["targetCount"] = 1
        slot["minimumFullTime"] = 1
        slot["maximumCount"] = 2
        slot["roleRequirements"] = [
            {"roleId": r1, "minimumCount": 0, "maximumCount": 2},
            {"roleId": r2, "minimumCount": 0, "maximumCount": 1},
        ]
    weekly = deepcopy(cfg["calendar"]["weeklyOpen"])
    # 3 FT staff: orig (uid 60) fixed on s_stagger (R2, allowSub=True) and FULL_OFF on 2026-11-02;
    # staff 61 fixed on s_a (R1, overlaps s_stagger AND s_same_start);
    # staff 62 fixed on s_same_start (R1, overlaps s_a);
    # staff 63 free on s_stagger -> ONLY legal substitute for s_stagger!
    cfg["staff"] = [
        {"staffId": uid(60), "employeeNumber": None, "employmentType": "FT", "name": "原固定", "roleIds": [r1, r2], "availableWeekly": deepcopy(weekly)},
        {"staffId": uid(61), "employeeNumber": None, "employmentType": "FT", "name": "錯開衝突", "roleIds": [r1, r2], "availableWeekly": deepcopy(weekly)},
        {"staffId": uid(62), "employeeNumber": None, "employmentType": "FT", "name": "同起點", "roleIds": [r1], "availableWeekly": deepcopy(weekly)},
        {"staffId": uid(63), "employeeNumber": None, "employmentType": "FT", "name": "合法代班", "roleIds": [r1, r2], "availableWeekly": deepcopy(weekly)},
    ]
    cfg["fixedAssignments"] = [
        {"templateId": uid(71), "weekday": 1, "shiftId": s_stagger, "roleId": r2, "staffId": uid(60), "allowSubstitution": True},
        {"templateId": uid(72), "weekday": 1, "shiftId": s_a, "roleId": r1, "staffId": uid(61), "allowSubstitution": False},
        {"templateId": uid(73), "weekday": 1, "shiftId": s_same_start, "roleId": r1, "staffId": uid(62), "allowSubstitution": False},
    ]
    cfg["requests"] = [
        {"staffId": uid(60), "submissionState": "SUBMITTED", "days": [
            {"date": "2026-11-02", "kind": "FULL_OFF", "offShiftIds": []},
        ]},
    ]
    res = solve_legal_normal_month(cfg, seed=0)
    assert res.status == "FEASIBLE"
    need = res.substitution_needs[0]
    assert "FIXED_TIME_OVERLAP" in need.excluded_reasons[UUID(uid(61))]
    assert need.eligible_candidates == (UUID(uid(63)),)

    # Validator must catch BOTH staggered overlap and same-start overlap regardless of order!
    c = res.month_input.config
    in_month = res.month_input.in_month_days
    stagger_tampered = (
        *res.actual_assignments,
        Assignment(UUID(uid(63)), date(2026, 11, 2), UUID(s_a), UUID(r1)),
        Assignment(UUID(uid(63)), date(2026, 11, 2), UUID(s_stagger), UUID(r2)),
    )
    assert "DAILY_LIMIT_OR_OVERLAP" in violations(c, in_month, {}, stagger_tampered)

    same_start_tampered = (
        *res.actual_assignments,
        Assignment(UUID(uid(63)), date(2026, 11, 2), UUID(s_a), UUID(r1)),
        Assignment(UUID(uid(63)), date(2026, 11, 2), UUID(s_same_start), UUID(r1)),
    )
    assert "DAILY_LIMIT_OR_OVERLAP" in violations(c, in_month, {}, same_start_tampered)


def test_forced_substitute_day_excluded_from_pre_rest_under_candidate_shortage(artificial):
    # Required fix #2 (CPF-REQ-023): If a sole eligible substitute faces candidate shortage,
    # folding forced-substitute (staff, date) into occupied prevents pre-rest from colliding with it.
    cfg = make_month_config(
        artificial,
        month="2026-02",
        open_weekdays=[1, 2, 3, 4, 5, 6],
        applicable_weekdays=[1, 2, 3, 4, 5],
    )
    r1, r2 = uid(2), uid(3)
    s_a = uid(1)
    for slot in cfg["coverage"]["slots"]:
        slot["targetCount"] = 1
        slot["minimumFullTime"] = 1
        slot["maximumCount"] = 3
        slot["roleRequirements"] = [
            {"roleId": r1, "minimumCount": 0, "maximumCount": 3},
            {"roleId": r2, "minimumCount": 0, "maximumCount": 1},
        ]
    weekly = deepcopy(cfg["calendar"]["weeklyOpen"])
    # Feb 2026: Sun closed -> allowance = 4 days.
    # uid(80) fixed on Mon shift A (R2, allowSub=True), takes FULL_OFF on 2026-02-02 (plus 3 Tue-Thu off -> 0 pre-rest).
    # uid(81) is the ONLY other R2-qualified staff, and is ONLY available on Mondays (4 Mondays, needs 4 pre-rests!).
    # Without folding forced-substitute (uid 81, 2026-02-02) into occupied, all 4 Mondays get pre-rested -> false INFEASIBLE!
    cfg["staff"] = [
        {"staffId": uid(80), "employeeNumber": None, "employmentType": "FT", "name": "原固定", "roleIds": [r1, r2], "availableWeekly": deepcopy(weekly)},
        {"staffId": uid(81), "employeeNumber": None, "employmentType": "FT", "name": "唯一代班缺候選", "roleIds": [r1, r2], "availableWeekly": [w for w in weekly if w["weekday"] == 1]},
        {"staffId": uid(82), "employeeNumber": None, "employmentType": "FT", "name": "支援甲", "roleIds": [r1], "availableWeekly": deepcopy(weekly)},
        {"staffId": uid(83), "employeeNumber": None, "employmentType": "FT", "name": "支援乙", "roleIds": [r1], "availableWeekly": deepcopy(weekly)},
        {"staffId": uid(84), "employeeNumber": None, "employmentType": "FT", "name": "支援丙", "roleIds": [r1], "availableWeekly": deepcopy(weekly)},
    ]
    cfg["fixedAssignments"] = [
        {"templateId": uid(85), "weekday": 1, "shiftId": s_a, "roleId": r2, "staffId": uid(80), "allowSubstitution": True},
    ]
    cfg["requests"] = [
        {"staffId": uid(80), "submissionState": "SUBMITTED", "days": [
            {"date": d, "kind": "FULL_OFF", "offShiftIds": []}
            for d in ("2026-02-02", "2026-02-03", "2026-02-04", "2026-02-05")
        ]},
        {"staffId": uid(82), "submissionState": "SUBMITTED", "days": [
            {"date": d, "kind": "FULL_OFF", "offShiftIds": []}
            for d in ("2026-02-06", "2026-02-07", "2026-02-10", "2026-02-11")
        ]},
        {"staffId": uid(83), "submissionState": "SUBMITTED", "days": [
            {"date": d, "kind": "FULL_OFF", "offShiftIds": []}
            for d in ("2026-02-12", "2026-02-13", "2026-02-14", "2026-02-17")
        ]},
        {"staffId": uid(84), "submissionState": "SUBMITTED", "days": [
            {"date": d, "kind": "FULL_OFF", "offShiftIds": []}
            for d in ("2026-02-18", "2026-02-19", "2026-02-20", "2026-02-21")
        ]},
    ]
    res = solve_legal_normal_month(cfg, seed=0)
    assert res.status == "FEASIBLE"
    p81 = UUID(uid(81))
    assert date(2026, 2, 2) not in res.month_input.rest_plans[p81].rest_dates
    assert "OCCUPIED_SUBSTITUTE" in res.month_input.rest_plans[p81].excluded_dates[date(2026, 2, 2)]
    assert any(
        a == Assignment(p81, date(2026, 2, 2), UUID(s_a), UUID(r2))
        for a in res.actual_assignments
    )


def test_independent_counting_mode_and_role_closure_preserves_other_role(artificial):
    # Required fix #5 (CPF-REQ-007 / CPF-AC-010): INDEPENDENT mode feasibility & closure of R2 keeps R1 intact.
    cfg = make_month_config(
        artificial,
        month="2026-11",
        open_weekdays=[1, 2, 3, 4, 5],
        applicable_weekdays=[1, 2, 3, 4, 5],
    )
    r1, r2 = uid(2), uid(3)
    s_a, s_b, s_c = uid(1), uid(6), uid(7)
    cfg["coverage"] = {
        "countingMode": "INDEPENDENT",
        "slots": [
            {
                "weekday": wd,
                "shiftId": sid,
                "roleId": rid,
                "targetCount": 1,
                "minimumFullTime": 1,
                "maximumCount": 2 if rid == r1 else 1,
            }
            for wd in (1, 2, 3, 4, 5)
            for sid in (s_a, s_b, s_c)
            for rid in (r1, r2)
        ],
        "dailyDistinctMinimums": [],
    }
    weekly = deepcopy(cfg["calendar"]["weeklyOpen"])
    cfg["staff"] = [
        {"staffId": uid(90), "employeeNumber": None, "employmentType": "FT", "name": "獨立R2固定", "roleIds": [r2], "availableWeekly": deepcopy(weekly)},
        {"staffId": uid(91), "employeeNumber": None, "employmentType": "FT", "name": "獨立R2支援", "roleIds": [r2], "availableWeekly": deepcopy(weekly)},
        {"staffId": uid(92), "employeeNumber": None, "employmentType": "FT", "name": "獨立R1甲", "roleIds": [r1], "availableWeekly": deepcopy(weekly)},
        {"staffId": uid(93), "employeeNumber": None, "employmentType": "FT", "name": "獨立R1乙", "roleIds": [r1], "availableWeekly": deepcopy(weekly)},
    ]
    cfg["fixedAssignments"] = [
        {"templateId": uid(94), "weekday": 1, "shiftId": s_a, "roleId": r2, "staffId": uid(90), "allowSubstitution": False},
    ]
    cfg["requests"] = [
        {"staffId": uid(90), "submissionState": "SUBMITTED", "days": [
            {"date": "2026-11-02", "kind": "FULL_OFF", "offShiftIds": []},
        ]},
    ]
    res = solve_legal_normal_month(cfg, seed=0)
    assert res.status == "FEASIBLE"
    mon_a = [a for a in res.actual_assignments if a.date == date(2026, 11, 2) and a.shift_id == UUID(s_a)]
    # R2 closed on (2026-11-02, A); R1 still meets its independent minimumFullTime=1!
    assert all(a.role_id == UUID(r1) for a in mon_a) and len(mon_a) >= 1
    assert not violations(res.month_input.config, res.month_input.in_month_days, {}, res.actual_assignments)


def test_short_explicit_candidate_list_reports_candidate_list_exhausted(artificial):
    # Required fix #3: short failing explicit candidate list must not falsely report ATTEMPT_LIMIT_REACHED.
    cfg = make_month_config(
        artificial,
        month="2026-02",
        open_weekdays=[1, 2, 3, 4, 5, 6],
        applicable_weekdays=[1, 2, 3, 4, 5],
    )
    r1, r2 = uid(2), uid(3)
    s_a = uid(1)
    for slot in cfg["coverage"]["slots"]:
        slot["targetCount"] = 1
        slot["minimumFullTime"] = 1
        slot["maximumCount"] = 3
        slot["roleRequirements"] = [
            {"roleId": r1, "minimumCount": 0, "maximumCount": 3},
            {"roleId": r2, "minimumCount": 1 if (slot["weekday"] == 1 and slot["shiftId"] == s_a) else 0, "maximumCount": 1},
        ]
    weekly = deepcopy(cfg["calendar"]["weeklyOpen"])
    cfg["staff"] = [
        {"staffId": uid(30), "employeeNumber": None, "employmentType": "FT", "name": "唯一專責", "roleIds": [r1, r2], "availableWeekly": deepcopy(weekly)},
        {"staffId": uid(31), "employeeNumber": None, "employmentType": "FT", "name": "支援甲", "roleIds": [r1], "availableWeekly": deepcopy(weekly)},
        {"staffId": uid(32), "employeeNumber": None, "employmentType": "FT", "name": "支援乙", "roleIds": [r1], "availableWeekly": deepcopy(weekly)},
    ]
    cfg["requests"] = [
        {"staffId": uid(30), "submissionState": "SUBMITTED", "days": [
            {"date": d, "kind": "FULL_OFF", "offShiftIds": []}
            for d in ("2026-02-03", "2026-02-04", "2026-02-05")
        ]},
        {"staffId": uid(31), "submissionState": "SUBMITTED", "days": [
            {"date": d, "kind": "FULL_OFF", "offShiftIds": []}
            for d in ("2026-02-11", "2026-02-12", "2026-02-13", "2026-02-14")
        ]},
        {"staffId": uid(32), "submissionState": "SUBMITTED", "days": [
            {"date": d, "kind": "FULL_OFF", "offShiftIds": []}
            for d in ("2026-02-18", "2026-02-19", "2026-02-20", "2026-02-21")
        ]},
    ]
    p30 = UUID(uid(30))
    res = solve_legal_normal_month(
        cfg,
        max_attempts=32,
        candidate_rest_combinations=[{p30: (date(2026, 2, 2),)}],
    )
    assert res.status == "NO_SOLUTION_FOUND"
    assert res.stop_reason == "CANDIDATE_LIST_EXHAUSTED"
    assert res.all_combinations_exhausted is False

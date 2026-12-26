"""Playwright E2E acceptance tests for 4.1 browse-version-schedules (T19, T23 schedule part, UI-REQ-004/005/010/017/020)."""

from __future__ import annotations

from copy import deepcopy
import json
import time
from uuid import uuid4

from playwright.sync_api import expect

from tests.browser.conftest import login_fresh_account
from tests.conftest import uid


def _make_browser_schedule_config(
    *,
    month: str,
    staff1_name: str,
    peds_color: str = "#cc0000",
    staff1_leave_days: list[dict] | None = None,
    mon_a_target: int = 3,
    employee_numbers: dict[str, int | None] | None = None,
) -> dict:
    """Fast 2-FT + 1-PT real artificial month with default-black 骨科 and red 小兒."""
    s_a, s_c = uid(911), uid(913)
    r_ortho, r_peds = uid(921), uid(922)
    p1, p2, pt1 = uid(931), uid(932), uid(933)
    nums = employee_numbers or {}

    open_weekdays = [1, 2, 3, 4, 5]
    weekly_open = [{"weekday": wd, "shiftIds": [s_a, s_c]} for wd in open_weekdays]
    peds_open = [{"weekday": 1, "shiftIds": [s_c]}]

    slots = []
    for wd in open_weekdays:
        for sid in (s_a, s_c):
            target = mon_a_target if (wd == 1 and sid == s_a) else 1
            slots.append(
                {
                    "weekday": wd,
                    "shiftId": sid,
                    "targetCount": target,
                    "minimumFullTime": 1,
                    "maximumCount": max(2, target),
                    "roleId": r_ortho,
                }
            )
    slots.append(
        {
            "weekday": 1,
            "shiftId": s_c,
            "targetCount": 1,
            "minimumFullTime": 1,
            "maximumCount": 1,
            "roleId": r_peds,
        }
    )

    return {
        "schemaVersion": 1,
        "calendar": {"timezone": "Asia/Taipei", "closedWeekdays": [0, 6], "weeklyOpen": weekly_open},
        "shifts": [
            {"shiftId": s_a, "name": "早診", "startTime": "08:00", "endTime": "12:00", "paidMinutes": 240},
            {"shiftId": s_c, "name": "晚診", "startTime": "17:30", "endTime": "21:30", "paidMinutes": 240},
        ],
        "roles": [
            {"roleId": r_ortho, "name": "骨科", "weeklyOpen": deepcopy(weekly_open)},
            {"roleId": r_peds, "name": "小兒", "weeklyOpen": deepcopy(peds_open)},
        ],
        "coverage": {"countingMode": "INDEPENDENT", "slots": slots, "dailyDistinctMinimums": []},
        "staff": [
            {
                "staffId": p1,
                "employeeNumber": nums.get(p1),
                "name": staff1_name,
                "employmentType": "FT",
                "roleIds": [r_ortho, r_peds],
                "availableWeekly": deepcopy(weekly_open),
            },
            {
                "staffId": p2,
                "employeeNumber": nums.get(p2),
                "name": "陳乙",
                "employmentType": "FT",
                "roleIds": [r_ortho, r_peds],
                "availableWeekly": deepcopy(weekly_open),
            },
            {
                "staffId": pt1,
                "employeeNumber": nums.get(pt1),
                "name": "兼職丙",
                "employmentType": "PT",
                "roleIds": [r_ortho],
                "availableWeekly": [{"weekday": 1, "shiftIds": [s_a]}],
            },
        ],
        "fixedAssignments": [
            {
                "templateId": uid(941),
                "weekday": 1,
                "shiftId": s_c,
                "roleId": r_peds,
                "staffId": p1,
                "allowSubstitution": False,
            }
        ],
        "requests": [
            {"staffId": p1, "submissionState": "SUBMITTED", "days": staff1_leave_days or []},
            {"staffId": p2, "submissionState": "SUBMITTED", "days": []},
        ],
        "period": {"month": month, "closedDates": []},
        "mode": "COMFORT",
        "roleBindings": {"extraRoleIds": [r_ortho], "specialPairRoleId": None},
        "comfortPolicy": {
            "applicableWeekdays": [1, 2, 3, 4, 5],
            "acTarget": 2,
            "otherLateTarget": 0,
            "earlyTarget": 1,
            "patternMapping": {
                "late": [[s_a, s_c], [s_c]],
                "early": [[s_a]],
                "combination": [s_a, s_c],
                "other": [],
            },
        },
        "presentation": {
            # Default role (骨科) intentionally omitted -> renders in default black; 小兒 renders in red.
            "roleTextColors": {r_peds: peds_color},
            "sourceColors": {
                "personal": "#cfe2f3",
                "systemRest": "#d9ead3",
                "extra": "#d9ead3",
                "roleClosure": "#f4cccc",
                "clinicClosure": "#d9d9d9",
            },
        },
    }


def _save_and_run_until_done(page, live_url: str, config: dict, *, base_id: str | None) -> tuple[dict, dict]:
    save_resp = page.request.put(
        f"{live_url}/api/configuration",
        headers={"Idempotency-Key": f"cfg-{uuid4()}", "Origin": live_url},
        data={"baseConfigurationId": base_id, "configuration": config},
    )
    assert save_resp.status == 200, save_resp.text()
    saved = save_resp.json()["data"]

    run_resp = page.request.post(
        f"{live_url}/api/runs",
        headers={"Idempotency-Key": f"run-{uuid4()}", "Origin": live_url},
        data={"configurationId": saved["configurationId"], "seed": 1, "budgetMs": 15000},
    )
    assert run_resp.status == 202, run_resp.text()
    run_id = run_resp.json()["data"]["runId"]

    deadline = time.monotonic() + 25.0
    while time.monotonic() < deadline:
        r = page.request.get(f"{live_url}/api/runs/{run_id}")
        assert r.status == 200
        view = r.json()["data"]
        if view["jobState"] in ("COMPLETED", "FAILED", "INTERRUPTED"):
            return saved, view
        time.sleep(0.1)
    raise AssertionError(f"Run {run_id} did not finish in time")


def test_switch_two_versions_restores_names_role_colors_closures_and_shortfalls(page, live_url, live_db_path):
    """Tasks 1.1, 1.2, 1.3 (UI-REQ-004/005/017/020): switch Alpha <-> Beta and verify snapshot fidelity."""
    login_fresh_account(page, live_url, live_db_path)
    month = "2029-07"  # 2029-07-01 Sun .. 2029-07-31 Tue (31 in-month days + cross-week boundary)
    p1, p2, pt1 = uid(931), uid(932), uid(933)

    # Version Alpha: "林甲舊名", partial closure on 2029-07-02 C ('-'), full closure on 2029-07-09 ('OFF'), mon A shortfall
    cfg_alpha = _make_browser_schedule_config(
        month=month,
        staff1_name="林甲舊名",
        peds_color="#cc0000",
        staff1_leave_days=[
            {"date": "2029-07-02", "kind": "PARTIAL_OFF", "offShiftIds": [uid(913)]},
            {"date": "2029-07-09", "kind": "FULL_OFF", "offShiftIds": []},
        ],
        mon_a_target=3,
    )
    saved_alpha, run_alpha = _save_and_run_until_done(page, live_url, cfg_alpha, base_id=None)
    assert run_alpha["hasFinalSolution"] is True
    allocated = {s["staffId"]: s["employeeNumber"] for s in saved_alpha["configuration"]["staff"]}

    # Version Beta: renamed "林甲新名", no leave on 07-02/07-09 so Staff 1 works Monday C (小兒 red) + A (骨科 black), no shortfall
    cfg_beta = _make_browser_schedule_config(
        month=month,
        staff1_name="林甲新名",
        peds_color="#dc2626",
        staff1_leave_days=[],
        mon_a_target=1,
        employee_numbers=allocated,
    )
    _, run_beta = _save_and_run_until_done(page, live_url, cfg_beta, base_id=saved_alpha["configurationId"])
    assert run_beta["hasFinalSolution"] is True

    # Open /schedules?month=2029-07 -> defaults to Beta (latest published)
    page.goto(f"{live_url}/schedules?month={month}")
    expect(page.locator(".version-list li")).to_have_count(2)
    expect(page.locator(".schedule-table")).to_be_visible()

    # Check Beta displays updated name, exact 31 in-month rows (07-01..07-31), and zero edit controls
    expect(page.locator(f"th.staff-col-header[data-staff-id='{p1}']")).to_contain_text("林甲新名")
    rows = page.locator(".schedule-table tbody tr")
    expect(rows).to_have_count(31)
    assert rows.first.get_attribute("data-date") == "2029-07-01"
    assert rows.last.get_attribute("data-date") == "2029-07-31"
    # Verify Sunday row grey background
    expect(rows.first).to_have_class("row-sunday row-closed")
    # Verify PT column is blank and entire schedule table is strictly read-only
    pt_cells = page.locator(f"td[data-staff-id='{pt1}'][data-source='pt-readonly']")
    assert pt_cells.count() > 0
    expect(pt_cells.first).to_have_text("")
    expect(page.locator(".schedule-table input, .schedule-table select, .schedule-table textarea")).to_have_count(0)

    # Verify same-day two-role cell on a Monday in Beta where Staff 1 works A (骨科 default black) + C (小兒 red)
    mon_cell = page.locator(f"td[data-date='2029-07-02'][data-staff-id='{p1}']")
    expect(mon_cell).to_have_text("AC")
    tokens = mon_cell.locator(".shift-token")
    assert tokens.count() == 2
    first_color = tokens.nth(0).evaluate("el => getComputedStyle(el).color")
    second_color = tokens.nth(1).evaluate("el => getComputedStyle(el).color")
    # First shift is 骨科 (unlisted in roleTextColors -> default black rgb(17, 24, 39))
    assert first_color == "rgb(17, 24, 39)", f"Expected default black for 骨科, got {first_color}"
    # Second shift is 小兒 (configured #dc2626 -> rgb(220, 38, 38))
    assert second_color == "rgb(220, 38, 38)", f"Expected red for 小兒, got {second_color}"

    # Verify full-week pattern stats section is present
    expect(page.locator(".weekly-stats-section")).to_contain_text("林甲新名")
    expect(page.locator(".shortfalls-section")).to_contain_text("無剩餘缺額")

    # Switch back to Version Alpha -> must restore old name, closures ('-' and 'OFF'), #cc0000 legend, and shortfall!
    page.locator(f"button.version-btn[data-run-id='{run_alpha['runId']}']").click()
    expect(page.locator(f"th.staff-col-header[data-staff-id='{p1}']")).to_contain_text("林甲舊名")

    # 2029-07-02 partial closure: worked A (black) + closed '-' with light-red roleClosure background
    alpha_partial = page.locator(f"td[data-date='2029-07-02'][data-staff-id='{p1}']")
    expect(alpha_partial).to_have_attribute("data-source", "role-closure")
    expect(alpha_partial).to_contain_text("A")
    expect(alpha_partial).to_contain_text("-")
    assert alpha_partial.evaluate("el => getComputedStyle(el).backgroundColor") == "rgb(244, 204, 204)"
    assert alpha_partial.locator(".shift-token").first.evaluate("el => getComputedStyle(el).color") == "rgb(17, 24, 39)"

    # 2029-07-09 full-day closure: 'OFF' with light-red background
    alpha_full = page.locator(f"td[data-date='2029-07-09'][data-staff-id='{p1}']")
    expect(alpha_full).to_have_attribute("data-source", "role-closure")
    expect(alpha_full).to_have_text("OFF")
    assert alpha_full.evaluate("el => getComputedStyle(el).backgroundColor") == "rgb(244, 204, 204)"

    # Alpha has guaranteed Monday A shortfall listed in remaining shortfalls section
    expect(page.locator(".shortfalls-section")).to_contain_text("2029-07-02")
    expect(page.locator(".shortfalls-section")).to_contain_text("骨科")

    # Reload directly on Alpha URL -> still shows Alpha's historical snapshot
    page.reload()
    expect(page.locator(f"th.staff-col-header[data-staff-id='{p1}']")).to_contain_text("林甲舊名")
    expect(page.locator(f"td[data-date='2029-07-09'][data-staff-id='{p1}']")).to_have_text("OFF")

    # Switch back to Beta -> restored updated name and zero closures
    page.locator(f"button.version-btn[data-run-id='{run_beta['runId']}']").click()
    expect(page.locator(f"th.staff-col-header[data-staff-id='{p1}']")).to_contain_text("林甲新名")
    expect(page.locator("td[data-source='role-closure']")).to_have_count(0)


def test_narrow_viewport_sticky_bidirectional_scroll_pre_rest_sources_and_failed_version(page, live_url, live_db_path):
    """Task 1.2 & 1.3 (UI-REQ-010/017/020): sticky headers/columns on narrow scroll, pre-rest partial/unfilled, failed run view."""
    login_fresh_account(page, live_url, live_db_path)
    month = "2029-08"
    s_a, s_b, s_c = str(uuid4()), str(uuid4()), str(uuid4())
    r_ortho, r_peds = str(uuid4()), str(uuid4())
    ft_ids = [str(uuid4()) for _ in range(6)]
    pt_ids = [str(uuid4()) for _ in range(2)]
    pub_run_id = str(uuid4())
    fail_run_id = str(uuid4())
    cfg_id = str(uuid4())

    # Build 31 in-month days for 2029-08 (2029-08-01 Wed .. 2029-08-31 Fri) plus 2 virtual boundary days
    days = [
        {"date": "2029-07-30", "weekday": 1, "weekIndex": 0, "inMonth": False, "countsForMonthMetrics": False, "specialClosed": False, "regularClosed": False, "openShifts": [s_a, s_b, s_c], "virtualWeeklyReason": "BOUNDARY"},
        {"date": "2029-07-31", "weekday": 2, "weekIndex": 0, "inMonth": False, "countsForMonthMetrics": False, "specialClosed": False, "regularClosed": False, "openShifts": [s_a, s_b, s_c], "virtualWeeklyReason": "BOUNDARY"},
    ]
    for day_num in range(1, 32):
        # 2029-08-01 is Wednesday (weekday 3)
        wd = (3 + day_num - 1) % 7
        is_sun = wd == 0
        days.append(
            {
                "date": f"2029-08-{day_num:02d}",
                "weekday": wd,
                "weekIndex": (day_num + 2) // 7,
                "inMonth": True,
                "countsForMonthMetrics": not is_sun,
                "specialClosed": False,
                "regularClosed": is_sun,
                "openShifts": [] if is_sun else [s_a, s_b, s_c],
                "virtualWeeklyReason": None,
            }
        )

    staff = [
        {
            "staffId": sid,
            "employeeNumber": i + 1,
            "name": f"正職{i + 1}號",
            "employmentType": "FT",
            "roleIds": [r_ortho, r_peds],
            "availableWeekly": [],
        }
        for i, sid in enumerate(ft_ids)
    ] + [
        {
            "staffId": sid,
            "employeeNumber": 100 + i,
            "name": f"兼職{i + 1}號",
            "employmentType": "PT",
            "roleIds": [r_ortho],
            "availableWeekly": [],
        }
        for i, sid in enumerate(pt_ids)
    ]

    pub_detail = {
        "runId": pub_run_id,
        "configurationId": cfg_id,
        "month": month,
        "mode": "COMFORT",
        "seed": 0,
        "budgetMs": 60000,
        "jobState": "COMPLETED",
        "outcome": "SOLVED",
        "phase": "COMPLETED",
        "elapsedMs": 500,
        "attemptNumber": 1,
        "objectiveStage": "ALL_LAYERS_PROVEN_OPTIMAL",
        "provenPrefixLength": 19,
        "stopReason": "ALL_LAYERS_PROVEN_OPTIMAL",
        "solverInfo": {"status": "OPTIMAL"},
        "hasNormalCheckpoint": True,
        "hasFinalSolution": True,
        "resultId": str(uuid4()),
        "createdAt": "2029-08-01T01:00:00+00:00",
        "startedAt": "2029-08-01T01:00:00+00:00",
        "finishedAt": "2029-08-01T01:00:01+00:00",
        "statusUrl": f"/api/runs/{pub_run_id}",
        "inputHash": "h1",
        "normalHash": "h2",
        "finalHash": "h3",
        "finalizedAt": "2029-08-01T01:00:01+00:00",
        "error": None,
        "diagnostics": [],
        "missingRequestsConfirmation": None,
        "report": None,
        "inputSnapshot": {
            "schemaVersion": 1,
            "policyVersion": "comfort-v1",
            "modelVersion": "comfort-cpsat-v1",
            "configurationId": cfg_id,
            "month": month,
            "mode": "COMFORT",
            "configuration": {
                "schemaVersion": 1,
                "calendar": {"timezone": "Asia/Taipei", "closedWeekdays": [0], "weeklyOpen": []},
                "shifts": [
                    {"shiftId": s_a, "name": "A班", "startTime": "08:00", "endTime": "12:00", "paidMinutes": 240},
                    {"shiftId": s_b, "name": "B班", "startTime": "13:30", "endTime": "17:30", "paidMinutes": 240},
                    {"shiftId": s_c, "name": "C班", "startTime": "17:30", "endTime": "21:30", "paidMinutes": 240},
                ],
                "roles": [
                    {"roleId": r_ortho, "name": "骨科", "weeklyOpen": []},
                    {"roleId": r_peds, "name": "小兒", "weeklyOpen": []},
                ],
                "coverage": {"countingMode": "INDEPENDENT", "slots": [], "dailyDistinctMinimums": []},
                "staff": staff,
                "fixedAssignments": [],
                "requests": [
                    {"staffId": ft_ids[0], "submissionState": "SUBMITTED", "days": [{"date": "2029-08-02", "kind": "FULL_OFF", "offShiftIds": []}]}
                ],
                "period": {"month": month, "closedDates": []},
                "mode": "COMFORT",
                "roleBindings": {"extraRoleIds": [r_ortho], "specialPairRoleId": None},
                "comfortPolicy": {
                    "applicableWeekdays": [1, 2, 3, 4, 5],
                    "acTarget": 1,
                    "otherLateTarget": 2,
                    "earlyTarget": 2,
                    "patternMapping": {"late": [], "early": [], "combination": [], "other": []},
                },
                "presentation": {
                    "roleTextColors": {r_peds: "#cc0000"},
                    "sourceColors": {
                        "personal": "#cfe2f3",
                        "systemRest": "#d9ead3",
                        "extra": "#d9ead3",
                        "roleClosure": "#f4cccc",
                        "clinicClosure": "#d9d9d9",
                    },
                },
            },
            "effectivePolicy": {
                "policyVersion": "comfort-v1",
                "dailyRules": {"maxShifts": 2, "capacityMinutes": 480, "halfDayLeaveMinutes": 240},
            },
        },
        "solution": {
            "normal": {
                "normalization": {
                    "seed": 0,
                    "weekendDayCount": 8,
                    "regularClosureDayCount": 4,
                    "days": days,
                    "restPlans": {},
                },
                "tracedAssignments": [],
                "weeklyTargets": {
                    "weeks": [0],
                    "staffIds": [ft_ids[0]],
                    "lateTargets": [[3]],
                    "acTargets": [[1]],
                    "earlyTargets": [[2]],
                    "lateOpportunities": [[5]],
                    "acOpportunities": [[5]],
                    "earlyOpportunities": [[5]],
                },
                "metrics": {
                    "staffIds": [ft_ids[0]],
                    "singles": [0],
                    "hours": [480],
                    "capacities": [480],
                    "weeklySingles": [[0]],
                    "late": [[3]],
                    "ac": [[1]],
                    "early": [[2]],
                    "bc": [[1]],
                    "ab": [[1]],
                    "lateTargets": [[3]],
                    "acTargets": [[1]],
                    "earlyTargets": [[2]],
                },
                "provenPrefix": 19,
                "saturdayPairCount": 0,
                "saturdayPairProven": True,
                "roleClosures": [
                    {
                        "date": "2029-08-06",
                        "shiftId": s_c,
                        "roleId": r_peds,
                        "originalStaffId": ft_ids[0],
                        "reason": "FIXED_STAFF_UNAVAILABLE_NO_SUBSTITUTION",
                    }
                ],
                "solverInfo": {"status": "OPTIMAL"},
            },
            "final": {
                "tracedAssignments": [
                    # 2029-08-01: Staff 1 works A (骨科 default black) + C (小兒 red)
                    {"staffId": ft_ids[0], "date": "2029-08-01", "shiftId": s_a, "roleId": r_ortho, "stage": "NORMAL", "source": "NORMAL_SYSTEM", "preRestDate": None, "backfillRound": None},
                    {"staffId": ft_ids[0], "date": "2029-08-01", "shiftId": s_c, "roleId": r_peds, "stage": "NORMAL", "source": "FIXED", "preRestDate": None, "backfillRound": None},
                    # 2029-08-03: Staff 1 partially backfilled on pre-rest day (A only, green tint)
                    {"staffId": ft_ids[0], "date": "2029-08-03", "shiftId": s_a, "roleId": r_ortho, "stage": "FINAL_EXTRA", "source": "EXTRA_BACKFILL", "preRestDate": "2029-08-03", "backfillRound": 1},
                    # 2029-08-31: Last FT staff works AC so bottom-right cell has visible content
                    {"staffId": ft_ids[-1], "date": "2029-08-31", "shiftId": s_a, "roleId": r_ortho, "stage": "NORMAL", "source": "NORMAL_SYSTEM", "preRestDate": None, "backfillRound": None},
                    {"staffId": ft_ids[-1], "date": "2029-08-31", "shiftId": s_c, "roleId": r_peds, "stage": "NORMAL", "source": "NORMAL_SYSTEM", "preRestDate": None, "backfillRound": None},
                ],
                "preRestTraces": [
                    {"staffId": ft_ids[0], "date": "2029-08-03", "status": "PARTIALLY_FILLED", "filledShifts": [{"staffId": ft_ids[0], "date": "2029-08-03", "shiftId": s_a, "roleId": r_ortho}], "source": "SYSTEM_PRE_REST"},
                    {"staffId": ft_ids[0], "date": "2029-08-04", "status": "UNFILLED", "filledShifts": [], "source": "SYSTEM_PRE_REST"},
                    # 2029-08-06: system pre-rest + fixed role closure on C (no personalReq) -> must show full-day OFF!
                    {"staffId": ft_ids[0], "date": "2029-08-06", "status": "UNFILLED", "filledShifts": [], "source": "SYSTEM_PRE_REST"},
                ],
                "remainingShortfalls": [
                    {"date": "2029-08-01", "weekday": 3, "shiftId": s_b, "roleId": r_ortho, "countingMode": "INDEPENDENT", "targetCount": 3, "assignedCount": 2, "shortfall": 1, "closedRoles": []},
                ],
                "staffSummaries": [],
                "finalSaturdayPairCount": 0,
                "solverInfo": {"status": "OPTIMAL"},
            },
            "validation": {"normal": {"verified": True, "errors": []}, "final": {"verified": True, "errors": []}},
        },
    }

    fail_detail = {
        **pub_detail,
        "runId": fail_run_id,
        "statusUrl": f"/api/runs/{fail_run_id}",
        "jobState": "FAILED",
        "outcome": "INTERNAL_ERROR",
        "phase": "FAILED",
        "hasNormalCheckpoint": True,
        "hasFinalSolution": False,
        "solution": None,
        "error": {"code": "WORKER_EXITED", "message": "求解工作行程異常終止"},
        "createdAt": "2029-08-01T02:00:00+00:00",
    }

    list_payload = {
        "data": {
            "items": [fail_detail, pub_detail],
            "page": 1,
            "pageSize": 20,
            "total": 2,
        }
    }

    def route_api(route):
        url = route.request.url
        if f"/api/runs/{pub_run_id}" in url:
            route.fulfill(status=200, content_type="application/json", body=json.dumps({"data": pub_detail}))
        elif f"/api/runs/{fail_run_id}" in url:
            route.fulfill(status=200, content_type="application/json", body=json.dumps({"data": fail_detail}))
        elif "/api/runs?month=2029-08" in url:
            route.fulfill(status=200, content_type="application/json", body=json.dumps(list_payload))
        elif "/api/runs?month=2029-09" in url:
            route.fulfill(status=200, content_type="application/json", body=json.dumps({"data": {"items": [], "page": 1, "pageSize": 20, "total": 0}}))
        else:
            route.continue_()

    page.set_viewport_size({"width": 480, "height": 520})
    page.route("**/api/runs**", route_api)
    page.goto(f"{live_url}/schedules?month={month}")

    # Auto-selects the published version (pub_run_id) even though fail_run_id is newer
    expect(page.locator(".schedule-table")).to_be_visible()
    expect(page.locator(".schedule-table tbody tr")).to_have_count(31)
    assert page.locator(".schedule-table tbody tr").first.get_attribute("data-date") == "2029-08-01"
    assert page.locator(".schedule-table tbody tr").last.get_attribute("data-date") == "2029-08-31"

    # Verify source tints: personal full off (blue), partial backfill (green + 'A'), unfilled pre-rest (green + 'OFF'), pre-rest + closure (red + 'OFF')
    c_personal = page.locator(f"td[data-date='2029-08-02'][data-staff-id='{ft_ids[0]}']")
    expect(c_personal).to_have_attribute("data-source", "personal-rest")
    expect(c_personal).to_have_text("OFF")
    assert c_personal.evaluate("el => getComputedStyle(el).backgroundColor") == "rgb(207, 226, 243)"

    c_partial_bf = page.locator(f"td[data-date='2029-08-03'][data-staff-id='{ft_ids[0]}']")
    expect(c_partial_bf).to_have_attribute("data-source", "extra-backfill")
    expect(c_partial_bf).to_have_text("A")
    assert c_partial_bf.evaluate("el => getComputedStyle(el).backgroundColor") == "rgb(217, 234, 211)"

    c_unfilled = page.locator(f"td[data-date='2029-08-04'][data-staff-id='{ft_ids[0]}']")
    expect(c_unfilled).to_have_attribute("data-source", "system-rest")
    expect(c_unfilled).to_have_text("OFF")
    assert c_unfilled.evaluate("el => getComputedStyle(el).backgroundColor") == "rgb(217, 234, 211)"

    c_prerest_closure = page.locator(f"td[data-date='2029-08-06'][data-staff-id='{ft_ids[0]}']")
    expect(c_prerest_closure).to_have_attribute("data-source", "role-closure")
    expect(c_prerest_closure).to_have_text("OFF")
    assert "系統預排休致職務停開" in (c_prerest_closure.get_attribute("title") or "")

    # Verify same-day AC colors: A default black, C red
    c_ac = page.locator(f"td[data-date='2029-08-01'][data-staff-id='{ft_ids[0]}']")
    expect(c_ac).to_have_text("AC")
    assert c_ac.locator(".shift-token").nth(0).evaluate("el => getComputedStyle(el).color") == "rgb(17, 24, 39)"
    assert c_ac.locator(".shift-token").nth(1).evaluate("el => getComputedStyle(el).color") == "rgb(204, 0, 0)"

    # Verify narrow-screen bidirectional scroll keeps BOTH sticky header rows flush & left date/weekday columns aligned!
    wrap = page.locator(".schedule-table-wrap")
    metrics = wrap.evaluate(
        """el => {
            el.scrollTop = el.scrollHeight;
            el.scrollLeft = el.scrollWidth;
            const wr = el.getBoundingClientRect();
            const groupHeader = el.querySelector("thead tr.schedule-group-row th.group-pt");
            const staffHeader = el.querySelector("thead tr.schedule-staff-row th[data-employment='PT']");
            const lastRow = el.querySelector("tbody tr[data-date='2029-08-31']");
            const dateCell = lastRow.querySelector(".sticky-col-date");
            const wdCell = lastRow.querySelector(".sticky-col-weekday");
            return {
                scrolledX: el.scrollLeft,
                scrolledY: el.scrollTop,
                wrapTop: wr.top,
                wrapLeft: wr.left,
                groupTop: groupHeader.getBoundingClientRect().top,
                groupBottom: groupHeader.getBoundingClientRect().bottom,
                staffTop: staffHeader.getBoundingClientRect().top,
                dateLeft: dateCell.getBoundingClientRect().left,
                dateRight: dateCell.getBoundingClientRect().right,
                wdLeft: wdCell.getBoundingClientRect().left,
            };
        }"""
    )
    assert metrics["scrolledX"] > 50, f"Expected horizontal scroll on 480px viewport, got {metrics}"
    assert metrics["scrolledY"] > 100, f"Expected vertical scroll on 520px viewport, got {metrics}"
    assert abs(metrics["groupTop"] - (metrics["wrapTop"] + 1)) <= 2, metrics
    assert abs(metrics["staffTop"] - metrics["groupBottom"]) <= 1.5, metrics
    assert abs(metrics["dateLeft"] - metrics["wrapLeft"]) <= 3, metrics
    assert abs(metrics["wdLeft"] - metrics["dateRight"]) <= 3, metrics

    # Switch to the FAILED version -> must render its error status instead of a schedule table!
    page.locator(f"button.version-btn[data-run-id='{fail_run_id}']").click()
    expect(page.locator(".schedule-table")).to_have_count(0)
    expect(page.locator(".run-headline")).to_contain_text("執行失敗（FAILED）")
    expect(page.locator(".warning-banner")).to_contain_text("僅保留正常班檢查點供診斷")

    # Verify query-string navigation & browser Back syncs month cleanly (App.tsx location.search tracking)
    page.get_by_label("查詢月份").fill("2029-09")
    expect(page.locator(".version-picker")).to_contain_text("2029-09 排班版本列表（共 0 筆）")
    page.go_back()
    expect(page.locator(".version-picker")).to_contain_text("2029-08 排班版本列表（共 2 筆）")

    page.unroute("**/api/runs**", route_api)

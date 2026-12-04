"""Playwright E2E acceptance tests for 3.2 execute-saved-month (T10 confirmation, T18 RunView/polling/outcomes)."""

from __future__ import annotations

from copy import deepcopy
import json
import re
from uuid import uuid4

from playwright.sync_api import expect

from tests.conftest import uid


def _make_fast_browser_month_config(
    *,
    month: str,
    unsubmitted_indices: tuple[int, ...] = (),
    infeasible: bool = False,
) -> dict:
    """Fast 2-FT 2-shift real artificial month that solves to proven OPTIMAL in <1s."""
    s_a, s_c = uid(601), uid(603)
    r_main, r_fixed = uid(701), uid(702)
    staff_ids = [uid(801), uid(802)]

    open_weekdays = [1, 2, 3, 4, 5]
    weekly_open = [{"weekday": wd, "shiftIds": [s_a, s_c]} for wd in open_weekdays]
    fixed_role_open = [{"weekday": 1, "shiftIds": [s_a]}]

    slots = []
    for wd in open_weekdays:
        for sid in (s_a, s_c):
            slots.append(
                {
                    "weekday": wd,
                    "shiftId": sid,
                    "targetCount": 1,
                    "minimumFullTime": 1,
                    "maximumCount": 2,
                    "roleId": r_main,
                }
            )
    slots.append(
        {
            "weekday": 1,
            "shiftId": s_a,
            "targetCount": 2 if infeasible else 1,
            "minimumFullTime": 2 if infeasible else 1,
            "maximumCount": 2 if infeasible else 1,
            "roleId": r_fixed,
        }
    )

    requests = [
        {
            "staffId": sid,
            "submissionState": "NOT_SUBMITTED" if idx in unsubmitted_indices else "SUBMITTED",
            "days": [],
        }
        for idx, sid in enumerate(staff_ids)
    ]

    names = ["王小明", "林美華"]
    return {
        "schemaVersion": 1,
        "calendar": {"timezone": "Asia/Taipei", "closedWeekdays": [0, 6], "weeklyOpen": weekly_open},
        "shifts": [
            {"shiftId": s_a, "name": "A班", "startTime": "08:00", "endTime": "12:00", "paidMinutes": 240},
            {"shiftId": s_c, "name": "C班", "startTime": "18:00", "endTime": "22:00", "paidMinutes": 240},
        ],
        "roles": [
            {"roleId": r_main, "name": "骨科", "weeklyOpen": deepcopy(weekly_open)},
            {"roleId": r_fixed, "name": "特診", "weeklyOpen": deepcopy(fixed_role_open)},
        ],
        "coverage": {"countingMode": "INDEPENDENT", "slots": slots, "dailyDistinctMinimums": []},
        "staff": [
            {
                "staffId": sid,
                "employeeNumber": None,
                "name": names[idx],
                "employmentType": "FT",
                "roleIds": [r_main, r_fixed] if idx == 0 else [r_main],
                "availableWeekly": deepcopy(weekly_open),
            }
            for idx, sid in enumerate(staff_ids)
        ],
        "fixedAssignments": [
            {
                "templateId": uid(901),
                "weekday": 1,
                "shiftId": s_a,
                "roleId": r_fixed,
                "staffId": staff_ids[0],
                "allowSubstitution": False,
            }
        ],
        "requests": requests,
        "period": {"month": month, "closedDates": []},
        "mode": "COMFORT",
        "roleBindings": {"extraRoleIds": [r_main], "specialPairRoleId": None},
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
            "roleTextColors": {r_main: "#1D4ED8", r_fixed: "#7C3AED"},
            "sourceColors": {
                "NORMAL": "#111827",
                "EXTRA": "#C2410C",
                "PERSONAL_REST": "#475569",
                "SYSTEM_REST": "#0369A1",
                "FIXED_CLOSED": "#6B7280",
            },
        },
    }


def _seed_config(page, live_url: str, config: dict) -> dict:
    resp = page.request.put(
        f"{live_url}/api/configuration",
        headers={"Idempotency-Key": f"seed-{uuid4()}"},
        data={"baseConfigurationId": None, "configuration": config},
    )
    assert resp.status == 200, resp.text()
    return resp.json()["data"]


def test_missing_requests_cancel_confirm_and_lost_response_replay_in_browser(page, live_url):
    """Tasks 1.1 & 1.2 (UI-REQ-015 / API-REQ-009): 2 missing -> cancel no run -> confirm with lost-response replay -> 1 run."""
    month = "2029-01"
    _seed_config(page, live_url, _make_fast_browser_month_config(month=month, unsubmitted_indices=(0, 1)))

    page.goto(f"{live_url}/settings?month={month}")
    expect(page.get_by_role("button", name="執行排班")).to_be_enabled()

    # 1. Click launch -> 409 shows alertdialog listing month and BOTH unsubmitted staff
    page.get_by_role("button", name="執行排班").click()
    dialog = page.get_by_role("alertdialog")
    expect(dialog).to_be_visible()
    expect(dialog).to_contain_text(month)
    expect(dialog).to_contain_text("王小明")
    expect(dialog).to_contain_text("林美華")

    # 2. Click 返回補填 -> dialog closes, focus moves to #section-requests, ZERO runs created
    dialog.get_by_role("button", name="返回補填").click()
    expect(dialog).to_be_hidden()
    expect(page.locator("#section-requests")).to_be_focused()
    runs_after_cancel = page.request.get(f"{live_url}/api/runs?month={month}").json()["data"]
    assert runs_after_cancel["total"] == 0

    # 2b. Reopen and dismiss via Escape key (WCAG keyboard dismissal) -> ZERO runs created
    page.get_by_role("button", name="執行排班").click()
    expect(dialog).to_be_visible()
    expect(dialog).to_be_focused()
    page.keyboard.press("Escape")
    expect(dialog).to_be_hidden()
    expect(page.locator("#section-requests")).to_be_focused()

    # 3. Open dialog again, then simulate lost response AFTER backend creates run on first confirmed submit
    page.get_by_role("button", name="執行排班").click()
    expect(dialog).to_be_visible()

    confirmed_keys: list[str] = []
    dropped_once = {"done": False}

    def intercept_confirmed_post(route):
        req = route.request
        if req.method == "POST":
            body = req.post_data_json
            if body and body.get("acceptMissingRequests") is True:
                confirmed_keys.append(req.headers.get("idempotency-key", ""))
                if not dropped_once["done"]:
                    dropped_once["done"] = True
                    # Let backend actually commit the run, then drop the browser response!
                    real_resp = route.fetch()
                    assert real_resp.status == 202
                    route.abort("failed")
                    return
        route.continue_()

    page.route("**/api/runs", intercept_confirmed_post)

    # First confirmed click -> backend creates run, browser sees network drop and preserves Idempotency-Key
    dialog.get_by_role("button", name="確認本次繼續").click()
    expect(page.locator("p[role='alert']")).to_contain_text("連線失敗")
    expect(dialog).to_be_visible()

    # Retry confirmed click -> sends exact SAME Idempotency-Key, replays SAME runId, navigates to /runs/{runId}
    dialog.get_by_role("button", name="確認本次繼續").click()
    page.unroute("**/api/runs", intercept_confirmed_post)

    expect(page).to_have_url(re.compile(r"/runs/[0-9a-f-]+$"))
    assert len(confirmed_keys) == 2
    assert confirmed_keys[0] and confirmed_keys[0] == confirmed_keys[1]

    # Wait for real solver to reach COMPLETED / OPTIMAL
    expect(page.locator(".run-headline")).to_contain_text("已完成（COMPLETED）", timeout=20_000)
    expect(page.locator(".run-headline")).to_contain_text("已證明最優（OPTIMAL）")
    expect(page.locator(".confirm-note")).to_contain_text("2 人")
    expect(page.locator(".run-card")).to_contain_text("19 / 19")
    expect(page.locator(".run-card")).to_contain_text("已驗證並發布")

    # Verify only ONE run exists for this month and original submissionState remains NOT_SUBMITTED
    runs_after_confirm = page.request.get(f"{live_url}/api/runs?month={month}").json()["data"]
    assert runs_after_confirm["total"] == 1
    saved_cfg = page.request.get(f"{live_url}/api/configuration?month={month}").json()["data"]["configuration"]
    assert all(r["submissionState"] == "NOT_SUBMITTED" for r in saved_cfg["requests"])


def test_leave_return_transient_retry_and_terminal_poll_stop(page, live_url):
    """Task 2.2: launch, poll to terminal, verify polling stops, leave & return, and transient network retry."""
    month = "2029-02"
    config = _make_fast_browser_month_config(month=month, unsubmitted_indices=())
    first_slot = config["coverage"]["slots"][0]
    config["coverage"]["dailyDistinctMinimums"] = [
        {"weekday": first_slot["weekday"], "roleId": first_slot["roleId"], "minimumCount": 1}
    ]
    legacy = _seed_config(page, live_url, config)

    page.goto(f"{live_url}/settings?month={month}")
    expect(page.get_by_text("這個月份就會改由系統推算", exact=False)).to_be_visible()
    expect(page.get_by_role("button", name="執行排班")).to_be_disabled()
    page.get_by_role("button", name="儲存全部設定").click()
    expect(page.get_by_role("status")).to_have_text("已儲存全部設定")
    current = page.request.get(f"{live_url}/api/configuration?month={month}").json()["data"]
    assert current["configurationId"] != legacy["configurationId"]
    assert current["configuration"]["coverage"]["dailyDistinctMinimums"] is None
    page.get_by_role("button", name="執行排班").click()
    expect(page).to_have_url(re.compile(r"/runs/[0-9a-f-]+$"))
    run_url = page.url
    run_id = run_url.rsplit("/", 1)[-1]

    # Wait until terminal state
    expect(page.locator(".run-headline")).to_contain_text("已完成（COMPLETED）", timeout=20_000)
    expect(page.locator(".run-card")).to_contain_text("工作已達終態，已停止自動查詢。")

    # Confirm zero additional polling requests after reaching terminal state
    extra_polls: list[str] = []
    page.on("request", lambda req: extra_polls.append(req.url) if f"/api/runs/{run_id}" in req.url else None)
    page.wait_for_timeout(1200)
    assert extra_polls == [], f"Expected polling to stop at terminal state, saw {extra_polls}"

    # Return to settings, then reopen the same job from the schedule version list.
    page.get_by_role("link", name="返回排班設定").click()
    expect(page).to_have_url(re.compile(r"/settings\?month=2029-02$"))
    expect(page.get_by_role("heading", name="本月近期排班工作")).to_have_count(0)
    page.get_by_role("link", name="月班表與版本").click()
    page.get_by_label("查詢月份").fill(month)
    versions = page.get_by_role("region", name="同月排班版本")
    expect(versions).to_contain_text(run_id[:8])
    versions.get_by_role("link", name="前往工作進度頁查看詳情").click()
    expect(page).to_have_url(run_url)
    expect(page.locator(".run-headline")).to_contain_text("已證明最優（OPTIMAL）")

    # Simulate transient network failures when loading /runs/{runId}, verify recovery via automatic retry
    failures_left = {"n": 2}

    def flaky_get(route):
        if failures_left["n"] > 0:
            failures_left["n"] -= 1
            route.abort("failed")
            return
        route.continue_()

    page.route(f"**/api/runs/{run_id}", flaky_get)
    page.reload()
    expect(page.locator(".warning-banner")).to_contain_text("重試")
    expect(page.locator(".run-headline")).to_contain_text("已完成（COMPLETED）", timeout=10_000)
    expect(page.locator(".warning-banner")).to_be_hidden()
    page.unroute(f"**/api/runs/{run_id}", flaky_get)


def test_browser_distinguishes_infeasible_feasible_timeout_and_interrupted(page, live_url):
    """Tasks 2.2 & 2.3: real INFEASIBLE run + clear visual distinction for FEASIBLE, NO_SOLUTION_FOUND, INTERRUPTED."""
    # 1. Real INFEASIBLE run through browser
    month = "2029-03"
    _seed_config(page, live_url, _make_fast_browser_month_config(month=month, infeasible=True))
    page.goto(f"{live_url}/settings?month={month}")
    page.get_by_role("button", name="執行排班").click()
    expect(page).to_have_url(re.compile(r"/runs/[0-9a-f-]+$"))
    expect(page.locator(".run-headline")).to_contain_text("已完成（COMPLETED）", timeout=20_000)
    expect(page.locator(".run-headline")).to_contain_text("已證明無解（INFEASIBLE）")
    expect(page.locator(".run-card")).to_contain_text("尚未發布")
    expect(page.get_by_role("region", name="求解診斷明細")).to_be_visible()

    # 2. Verify RunStatus rendering for FEASIBLE, NO_SOLUTION_FOUND, and INTERRUPTED (with unpublished checkpoint)
    base_view = {
        "configurationId": str(uuid4()),
        "month": "2029-04",
        "mode": "COMFORT",
        "seed": 0,
        "budgetMs": 60000,
        "elapsedMs": 1250,
        "attemptNumber": 1,
        "objectiveStage": "LAYER_3_ratio_max",
        "createdAt": "2027-06-01T00:00:00+00:00",
        "startedAt": "2027-06-01T00:00:01+00:00",
        "finishedAt": "2027-06-01T00:00:02+00:00",
        "inputHash": "abc",
        "normalHash": "def",
        "finalHash": None,
        "finalizedAt": None,
        "resultId": None,
        "diagnostics": [],
        "missingRequestsConfirmation": None,
        "solution": None,
        "report": None,
    }
    cases = [
        (
            {
                **base_view,
                "runId": str(uuid4()),
                "jobState": "COMPLETED",
                "outcome": "SOLVED",
                "phase": "COMPLETED",
                "provenPrefixLength": 3,
                "stopReason": "TIME_LIMIT_REACHED",
                "solverInfo": {"status": "FEASIBLE"},
                "hasNormalCheckpoint": True,
                "hasFinalSolution": True,
                "error": None,
            },
            "合法可行解（FEASIBLE，未完全證明最優）",
            "3 / 19",
        ),
        (
            {
                **base_view,
                "runId": str(uuid4()),
                "jobState": "COMPLETED",
                "outcome": "NO_SOLUTION_FOUND",
                "phase": "COMPLETED",
                "provenPrefixLength": 0,
                "stopReason": "TIME_LIMIT_REACHED",
                "solverInfo": {"status": "NO_SOLUTION_FOUND"},
                "hasNormalCheckpoint": False,
                "hasFinalSolution": False,
                "error": None,
            },
            "限時內未取得解（NO_SOLUTION_FOUND）",
            "尚未發布",
        ),
        (
            {
                **base_view,
                "runId": str(uuid4()),
                "jobState": "INTERRUPTED",
                "outcome": None,
                "phase": "INTERRUPTED",
                "provenPrefixLength": 2,
                "stopReason": "SERVER_RESTARTED",
                "solverInfo": None,
                "hasNormalCheckpoint": True,
                "hasFinalSolution": False,
                "error": {"code": "RUN_INTERRUPTED", "message": "服務重啟，排班工作已中斷"},
            },
            "服務中斷（INTERRUPTED）",
            "僅保留正常班檢查點供診斷，尚未發布最終班表",
        ),
    ]

    def _make_handler(data: dict):
        body_text = json.dumps({"data": data})
        return lambda route: route.fulfill(status=200, content_type="application/json", body=body_text)

    for payload, expected_headline, expected_detail in cases:
        rid = payload["runId"]
        payload["statusUrl"] = f"/api/runs/{rid}"
        handler = _make_handler(payload)
        page.route(f"**/api/runs/{rid}", handler)
        page.goto(f"{live_url}/runs/{rid}")
        expect(page.locator(".run-headline")).to_contain_text(expected_headline)
        expect(page.locator(".run-card")).to_contain_text(expected_detail)
        page.unroute(f"**/api/runs/{rid}", handler)

    # 3. Healthy RUNNING run with normal checkpoint must NOT show diagnostic-only re-run warning banner
    running_id = str(uuid4())
    running_payload = {
        **base_view,
        "runId": running_id,
        "statusUrl": f"/api/runs/{running_id}",
        "jobState": "RUNNING",
        "outcome": None,
        "phase": "EXTRA",
        "provenPrefixLength": 19,
        "stopReason": None,
        "solverInfo": {"status": "OPTIMAL"},
        "hasNormalCheckpoint": True,
        "hasFinalSolution": False,
        "error": None,
    }
    running_handler = _make_handler(running_payload)
    page.route(f"**/api/runs/{running_id}", running_handler)
    page.goto(f"{live_url}/runs/{running_id}")
    expect(page.locator(".run-headline")).to_contain_text("計算中（RUNNING）")
    expect(page.locator(".warning-banner")).to_have_count(0)
    page.unroute(f"**/api/runs/{running_id}", running_handler)

    # 4. Invalid runId (422) stops polling immediately and displays non-retryable error
    invalid_polls: list[str] = []
    page.on("request", lambda req: invalid_polls.append(req.url) if "/api/runs/not-a-uuid" in req.url else None)
    page.goto(f"{live_url}/runs/not-a-uuid")
    expect(page.locator(".error-summary")).to_contain_text("無效的工作編號")
    count_at_error = len(invalid_polls)
    page.wait_for_timeout(1200)
    assert len(invalid_polls) == count_at_error, f"Expected polling to stop on 422, saw {invalid_polls}"

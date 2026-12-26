"""Playwright E2E acceptance tests for 4.2 render-version-reports (T20-21 & T23, UI-REQ-018, API-REQ-003/012).

Named alphabetically after test_configuration.py / test_staff.py and using isolated months 2029-10 / 2029-11.
"""

from __future__ import annotations

import json
import time
from uuid import uuid4

from playwright.sync_api import expect

from tests.browser.conftest import login_fresh_account
from tests.browser.test_version_schedules import _make_browser_schedule_config


def _save_and_publish_run(
    page,
    live_url: str,
    raw_cfg: dict,
    *,
    base_config_id: str | None = None,
    seed: int = 7,
) -> tuple[dict, dict]:
    save_resp = page.request.put(
        f"{live_url}/api/configuration",
        headers={"Idempotency-Key": f"save-rep-{uuid4()}", "Content-Type": "application/json", "Origin": live_url},
        data=json.dumps({"baseConfigurationId": base_config_id, "configuration": raw_cfg}),
    )
    assert save_resp.status == 200, save_resp.text()
    saved = save_resp.json()["data"]

    run_resp = page.request.post(
        f"{live_url}/api/runs",
        headers={"Idempotency-Key": f"run-rep-{uuid4()}", "Content-Type": "application/json", "Origin": live_url},
        data=json.dumps(
            {
                "configurationId": saved["configurationId"],
                "acceptMissingRequests": False,
                "confirmedMissingStaffIds": [],
                "seed": seed,
                "budgetMs": 15000,
            }
        ),
    )
    assert run_resp.status == 202, run_resp.text()
    run_id = run_resp.json()["data"]["runId"]

    deadline = time.monotonic() + 30.0
    detail = None
    while time.monotonic() < deadline:
        poll = page.request.get(f"{live_url}/api/runs/{run_id}")
        assert poll.status == 200
        detail = poll.json()["data"]
        if detail["jobState"] in ("COMPLETED", "FAILED", "INTERRUPTED"):
            break
        time.sleep(0.15)
    assert detail is not None
    assert detail["jobState"] == "COMPLETED", detail
    assert detail["outcome"] == "SOLVED", detail
    assert detail["hasFinalSolution"] is True
    return saved, detail


def test_browser_historical_version_html_report_and_print_pdf(page, live_url, live_db_path):
    login_fresh_account(page, live_url, live_db_path)
    month = "2029-10"
    cfg_alpha = _make_browser_schedule_config(
        month=month,
        staff1_name="林甲報告版",
        peds_color="#cc0000",
        staff1_leave_days=[{"date": "2029-10-01", "kind": "FULL_OFF", "offShiftIds": []}],
        mon_a_target=3,
    )
    saved_alpha, run_alpha = _save_and_publish_run(page, live_url, cfg_alpha, base_config_id=None, seed=41)
    emp_nums = {p["staffId"]: p["employeeNumber"] for p in saved_alpha["configuration"]["staff"]}

    cfg_beta = _make_browser_schedule_config(
        month=month,
        staff1_name="林乙報告新版",
        peds_color="#cc0000",
        staff1_leave_days=[],
        mon_a_target=2,
        employee_numbers=emp_nums,
    )
    _, run_beta = _save_and_publish_run(
        page, live_url, cfg_beta, base_config_id=saved_alpha["configurationId"], seed=42
    )

    # Stub window.print() in this context so ?print=1 auto-print can be verified cleanly without blocking headless UI
    page.context.add_init_script("window.__printCalls = 0; window.print = () => { window.__printCalls += 1; };")

    # Open schedules page for 2029-10 (defaults to newest Beta version)
    page.goto(f"{live_url}/schedules?month={month}")
    expect(page.get_by_role("heading", name=f"{month} 月班表")).to_be_visible()
    expect(page.locator("table.schedule-table thead")).to_contain_text("林乙報告新版")

    report_panel = page.get_by_role("region", name="本版報告與列印")
    expect(report_panel).to_be_visible()
    expect(report_panel.get_by_role("link", name="開啟本版網頁報告")).to_be_visible(timeout=20000)
    expect(report_panel.get_by_role("link", name="列印／另存 PDF")).to_be_visible(timeout=20000)
    expect(report_panel).to_contain_text(run_beta["resultId"][:8])

    # Switch to historical Alpha version (第 1 版)
    alpha_btn = page.locator(f'button[data-run-id="{run_alpha["runId"]}"]')
    alpha_btn.click()
    expect(page.locator("table.schedule-table thead")).to_contain_text("林甲報告版")
    expect(page.locator("table.schedule-table thead")).not_to_contain_text("林乙報告新版")
    expect(report_panel).to_contain_text(run_alpha["resultId"][:8])
    expect(report_panel.get_by_role("link", name="開啟本版網頁報告")).to_be_visible(timeout=20000)
    print_link = report_panel.get_by_role("link", name="列印／另存 PDF")
    expect(print_link).to_be_visible(timeout=20000)
    assert (print_link.get_attribute("href") or "").endswith("?print=1")

    # 1. Open Alpha HTML report in popup tab and verify full report sections, colors, and print media hiding .no-print
    with page.expect_popup() as popup_info:
        report_panel.get_by_role("link", name="開啟本版網頁報告").click()
    report_page = popup_info.value
    report_page.wait_for_load_state("load")
    try:
        body_text = report_page.locator("body").inner_text()
        assert f"{month} 月診所排班報告" in body_text
        assert "林甲報告版" in body_text
        assert "林乙報告新版" not in body_text
        assert run_alpha["resultId"] in body_text
        assert "個人工時、正常達成率與單節統計" in body_text
        assert "完整週班型目標" in body_text
        assert "週六最終分配" in body_text
        assert "待兼職補足剩餘名額" in body_text
        # Verify explicit red role color (#cc0000) rendered in HTML report
        red_spans = report_page.locator('span[style*="#cc0000"]')
        assert red_spans.count() > 0

        # Toolbar button visible on screen and triggers window.print() under CSP SHA-256 hash
        toolbar = report_page.locator(".print-toolbar.no-print")
        expect(toolbar).to_be_visible()
        assert report_page.evaluate("window.__printCalls") == 0
        report_page.locator("#print-report-btn").click()
        assert report_page.evaluate("window.__printCalls") == 1

        # Under @media print, .no-print toolbar is hidden
        report_page.emulate_media(media="print")
        expect(toolbar).to_be_hidden()
    finally:
        report_page.close()

    # 2. Click "列印／另存 PDF" -> opens ?print=1 popup and automatically invokes window.print() on load
    with page.expect_popup() as print_popup_info:
        print_link.click()
    print_page = print_popup_info.value
    print_page.wait_for_load_state("load")
    try:
        assert "?print=1" in print_page.url
        assert "林甲報告版" in print_page.locator("body").inner_text()
        assert print_page.evaluate("window.__printCalls") == 1
    finally:
        print_page.close()


def test_browser_report_failed_state_shows_alert_and_retry_recovers_without_new_run(page, live_url, live_db_path):
    login_fresh_account(page, live_url, live_db_path)
    month = "2029-11"
    cfg = _make_browser_schedule_config(
        month=month,
        staff1_name="林重試測試",
        peds_color="#cc0000",
        staff1_leave_days=[],
        mon_a_target=2,
    )
    _, run_info = _save_and_publish_run(page, live_url, cfg, base_config_id=None, seed=51)
    run_id = run_info["runId"]

    # Ensure report exists & is ready on backend first
    deadline = time.monotonic() + 20.0
    while time.monotonic() < deadline:
        rv = page.request.get(f"{live_url}/api/runs/{run_id}").json()["data"]
        if rv["report"] and rv["report"]["htmlState"] == "READY":
            break
        time.sleep(0.15)

    runs_before = page.request.get(f"{live_url}/api/runs?month={month}").json()["data"]["total"]

    # Intercept the first GET /api/runs/{run_id} to verify UI displays FAILED state + alert + retry button clearly
    intercepted = {"done": False}

    def _simulate_failed_once(route):
        if not intercepted["done"]:
            intercepted["done"] = True
            real_resp = route.fetch()
            payload = real_resp.json()
            payload["data"]["report"]["htmlState"] = "FAILED"
            payload["data"]["report"]["error"] = {"html": {"code": "HTML_RENDER_FAILED", "message": "模擬網頁報告失敗"}}
            route.fulfill(
                status=200,
                content_type="application/json",
                body=json.dumps(payload),
            )
            return
        route.continue_()

    page.route(f"**/api/runs/{run_id}", _simulate_failed_once)
    page.goto(f"{live_url}/schedules/{run_id}?month={month}")

    report_panel = page.get_by_role("region", name="本版報告與列印")
    expect(report_panel).to_contain_text("產生失敗（FAILED）")
    expect(report_panel.get_by_role("alert")).to_contain_text("模擬網頁報告失敗")
    retry_btn = report_panel.get_by_role("button", name="重試產生本版報告")
    expect(retry_btn).to_be_visible()

    # Click retry -> calls real POST /api/reports/{reportId}/retry -> recovers to READY without creating any new run!
    retry_btn.click()
    expect(report_panel.get_by_role("link", name="列印／另存 PDF")).to_be_visible(timeout=15000)
    expect(report_panel).to_contain_text("已就緒（READY）")

    runs_after = page.request.get(f"{live_url}/api/runs?month={month}").json()["data"]["total"]
    assert runs_after == runs_before

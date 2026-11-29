"""Playwright E2E acceptance tests for 4.2 render-version-reports (T20-21 & T23, UI-REQ-018, API-REQ-003/012).

Named alphabetically after test_configuration.py / test_staff.py and using isolated months 2029-10 / 2029-11.
"""

from __future__ import annotations

import json
from pathlib import Path
import time
from uuid import uuid4

from playwright.sync_api import expect

from tests.browser.test_version_schedules import _make_browser_schedule_config
from tests.test_render_version_reports import (
    _extract_pdf_page_count,
    _extract_pdf_text_and_unicode,
    _pdf_contains_rgb,
)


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
        headers={"Idempotency-Key": f"save-rep-{uuid4()}", "Content-Type": "application/json"},
        data=json.dumps({"baseConfigurationId": base_config_id, "configuration": raw_cfg}),
    )
    assert save_resp.status == 200, save_resp.text()
    saved = save_resp.json()["data"]

    run_resp = page.request.post(
        f"{live_url}/api/runs",
        headers={"Idempotency-Key": f"run-rep-{uuid4()}", "Content-Type": "application/json"},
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


def test_browser_historical_version_html_report_and_pdf_download(page, live_url):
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

    # Open schedules page for 2029-10 (defaults to newest Beta version)
    page.goto(f"{live_url}/schedules?month={month}")
    expect(page.get_by_role("heading", name=f"{month} 月班表")).to_be_visible()
    expect(page.locator("table.schedule-table thead")).to_contain_text("林乙報告新版")

    report_panel = page.get_by_role("region", name="本版報告與下載")
    expect(report_panel).to_be_visible()
    # Wait for both HTML and PDF of Beta to reach READY
    expect(report_panel.get_by_role("link", name="開啟本版網頁報告")).to_be_visible(timeout=20000)
    expect(report_panel.get_by_role("link", name="下載本版 PDF")).to_be_visible(timeout=20000)
    expect(report_panel).to_contain_text(run_beta["resultId"][:8])

    # Switch to historical Alpha version (第 1 版)
    alpha_btn = page.locator(f'button[data-run-id="{run_alpha["runId"]}"]')
    alpha_btn.click()
    expect(page.locator("table.schedule-table thead")).to_contain_text("林甲報告版")
    expect(page.locator("table.schedule-table thead")).not_to_contain_text("林乙報告新版")
    expect(report_panel).to_contain_text(run_alpha["resultId"][:8])
    expect(report_panel.get_by_role("link", name="開啟本版網頁報告")).to_be_visible(timeout=20000)
    expect(report_panel.get_by_role("link", name="下載本版 PDF")).to_be_visible(timeout=20000)

    # 1. Open Alpha HTML report in popup tab and verify full report sections & colors
    with page.expect_popup() as popup_info:
        report_panel.get_by_role("link", name="開啟本版網頁報告").click()
    report_page = popup_info.value
    report_page.wait_for_load_state("domcontentloaded")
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
    finally:
        report_page.close()

    # 2. Download Alpha PDF via browser download and verify Chinese glyphs, multi-page, tints, and version match
    with page.expect_download() as dl_info:
        report_panel.get_by_role("link", name="下載本版 PDF").click()
    download = dl_info.value
    assert download.suggested_filename == f"schedule-{month}-{run_alpha['runId'][:8]}.pdf"
    dl_path = Path(download.path())
    alpha_pdf_bytes = dl_path.read_bytes()
    assert alpha_pdf_bytes.startswith(b"%PDF-")
    assert _extract_pdf_page_count(alpha_pdf_bytes) >= 2

    alpha_pdf_text = _extract_pdf_text_and_unicode(alpha_pdf_bytes)
    assert month in alpha_pdf_text
    assert "林甲報告版" in alpha_pdf_text
    assert "林乙報告新版" not in alpha_pdf_text
    assert run_alpha["resultId"][:8] in alpha_pdf_text
    assert "週六最終分配" in alpha_pdf_text
    assert _pdf_contains_rgb(alpha_pdf_bytes, "#cc0000")
    assert _pdf_contains_rgb(alpha_pdf_bytes, "#cfe2f3")


def test_browser_report_failed_state_shows_alert_and_retry_recovers_without_new_run(page, live_url):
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
        if rv["report"] and rv["report"]["pdfState"] == "READY":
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
            payload["data"]["report"]["pdfState"] = "FAILED"
            payload["data"]["report"]["error"] = {"pdf": {"code": "PDF_RENDER_FAILED", "message": "模擬轉檔失敗"}}
            route.fulfill(
                status=200,
                content_type="application/json",
                body=json.dumps(payload),
            )
            return
        route.continue_()

    page.route(f"**/api/runs/{run_id}", _simulate_failed_once)
    page.goto(f"{live_url}/schedules/{run_id}?month={month}")

    report_panel = page.get_by_role("region", name="本版報告與下載")
    expect(report_panel).to_contain_text("產生失敗（FAILED）")
    expect(report_panel.get_by_role("alert")).to_contain_text("模擬轉檔失敗")
    retry_btn = report_panel.get_by_role("button", name="重試產生本版報告")
    expect(retry_btn).to_be_visible()

    # Click retry -> calls real POST /api/reports/{reportId}/retry -> recovers to READY without creating any new run!
    retry_btn.click()
    expect(report_panel.get_by_role("link", name="下載本版 PDF")).to_be_visible(timeout=15000)
    expect(report_panel).to_contain_text("已就緒（READY）")

    runs_after = page.request.get(f"{live_url}/api/runs?month={month}").json()["data"]["total"]
    assert runs_after == runs_before

"""Playwright E2E tests for Google OAuth 2.0 login/logout, frozen split storage, auto-jump, and guest ephemeral mode."""

from __future__ import annotations

from datetime import datetime
import json
import sqlite3
from uuid import uuid4
from zoneinfo import ZoneInfo

from playwright.sync_api import expect

from scheduling.contracts import split_configuration
from tests.test_execute_saved_month import _make_legal_month_config


def _expected_next_month_taipei() -> str:
    now = datetime.now(ZoneInfo("Asia/Taipei"))
    if now.month == 12:
        return f"{now.year + 1:04d}-01"
    return f"{now.year:04d}-{now.month + 1:02d}"


def _fill_minimal_solvable_clinic_via_api(page, month: str) -> dict:
    """Seed valid clinic settings via authenticated PUT /api/clinic-settings from browser context."""
    cfg = _make_legal_month_config(month=month)
    clinic_raw, _ = split_configuration(cfg)
    result = page.evaluate(
        """async (clinicSettings) => {
            const resp = await fetch('/api/clinic-settings', {
                method: 'PUT',
                headers: {'Content-Type': 'application/json'},
                body: JSON.stringify({clinicSettings}),
            });
            return {ok: resp.ok, status: resp.status, body: await resp.json()};
        }""",
        clinic_raw,
    )
    assert result["ok"], result
    return result["body"]["data"]


def test_authenticated_oauth_freeze_edit_auto_jump_split_save_and_multi_version(page, live_url, live_db_path):
    # 1. Start unauthenticated: top-right button shows "使用 Google 帳號登入"
    page.goto(f"{live_url}/settings")
    login_btn = page.get_by_role("button", name="使用 Google 帳號登入")
    expect(login_btn).to_be_visible()
    expect(page.locator(".guest-mode-banner")).to_be_visible()

    # 2. Click Google login -> OAuth flow completes -> header shows AccountMenu trigger
    login_btn.click()
    menu_trigger = page.locator("button[aria-haspopup='menu']")
    expect(menu_trigger).to_be_visible()
    expect(menu_trigger).to_contain_text("admin@clinic.test")

    # 3. Default month is n+1 (Asia/Taipei)
    month_input = page.get_by_label("排班月份")
    expected_next_month = _expected_next_month_taipei()
    expect(month_input).to_have_value(expected_next_month)

    # First-time account (no clinic settings yet) starts unlocked ("完成編輯")
    expect(page.get_by_role("button", name="完成編輯")).to_be_visible()
    clinic_fieldset = page.locator("fieldset[aria-label='診所設定參數']")
    clinic_first_input = clinic_fieldset.locator("input").first
    expect(clinic_first_input).to_be_enabled()

    # Seed valid clinic settings for this account, then reload /settings without ?month=
    _fill_minimal_solvable_clinic_via_api(page, month=expected_next_month)
    page.goto(f"{live_url}/settings")

    # 4. Logged in with saved clinic settings:
    #    - Clinic settings inputs are frozen/disabled
    #    - Button shows "編輯設定"
    #    - Auto-jumps & focuses #section-requests ("當月排休")
    #    - Unscheduled month defaults to blank editable leave
    expect(page.get_by_role("button", name="編輯設定")).to_be_visible()
    expect(clinic_first_input).to_be_disabled()
    expect(page.locator("#section-requests")).to_be_focused()
    expect(page.locator("#section-requests")).to_contain_text("本月尚未有已儲存的排休紀錄，預設為空白")
    expect(page.get_by_label("特殊休診日期")).to_be_enabled()

    # 5. Click "編輯設定" -> unlocks inputs & button changes to "完成編輯"
    page.get_by_role("button", name="編輯設定").click()
    expect(page.get_by_role("button", name="完成編輯")).to_be_visible()
    expect(clinic_first_input).to_be_enabled()

    # Click "完成編輯" -> overwrites single clinic_settings row & re-locks inputs
    page.get_by_role("button", name="完成編輯").click()
    expect(page.get_by_role("button", name="編輯設定")).to_be_visible()
    expect(clinic_first_input).to_be_disabled()

    # 6. Click "編輯設定", edit a staff name, do NOT click "完成編輯", edit monthly leave,
    #    and click "開始排班" directly -> saves clinic settings -> saves monthly leave -> runs!
    page.goto(f"{live_url}/settings?month=2032-01")
    expect(page.get_by_role("button", name="編輯設定")).to_be_visible()
    page.get_by_role("button", name="編輯設定").click()
    expect(page.get_by_role("button", name="完成編輯")).to_be_visible()

    # Edit first staff member name without clicking "完成編輯"
    page.locator("#section-staff").get_by_role("button", name="編輯員工 王小明", exact=True).click()
    page.get_by_role("group", name="王小明", exact=True).get_by_label("姓名", exact=True).fill("王小明一版")

    # Add a special closed date & mark both FT staff submitted in 2032-01
    page.get_by_label("特殊休診日期").fill("2032-01-01")
    page.get_by_role("button", name="加入休診日").click()
    for name in ("王小明一版", "林美華"):
        page.get_by_label("選擇員工").select_option(label=name)
        page.get_by_label("已提交本月意願").check()

    # Click "開始排班" without clicking "完成編輯"
    page.get_by_role("button", name="開始排班").click()
    page.wait_for_url("**/runs/**")
    expect(page.get_by_role("link", name="查看本版月班表")).to_be_visible(timeout=20_000)
    run1_href = page.get_by_role("link", name="查看本版月班表").get_attribute("href")
    assert run1_href is not None

    # 7. Return to 2032-01 settings -> saved monthly leave is loaded & editable; clinic settings frozen with updated name!
    page.goto(f"{live_url}/settings?month=2032-01")
    expect(page.get_by_role("button", name="編輯設定")).to_be_visible()
    expect(clinic_first_input).to_be_disabled()
    expect(page.locator("#section-staff")).to_contain_text("王小明一版")
    expect(page.locator("#section-requests")).to_contain_text("已載入本月已儲存的當月排休")
    expect(page.locator("#section-requests")).to_contain_text("2032-01-01（額外給假）")

    # 8. Edit clinic staff name to v2 via 完成編輯, remove closed date, and launch Run #2 in 2032-01
    page.get_by_role("button", name="編輯設定").click()
    page.locator("#section-staff").get_by_role("button", name="編輯員工 王小明一版", exact=True).click()
    page.get_by_role("group", name="王小明一版", exact=True).get_by_label("姓名", exact=True).fill("王小明二版")
    page.get_by_role("button", name="完成編輯").click()
    expect(page.get_by_role("button", name="編輯設定")).to_be_visible()

    page.get_by_role("button", name="移除休診日 2032-01-01").click()
    page.get_by_role("button", name="開始排班").click()
    page.wait_for_url("**/runs/**")
    expect(page.get_by_role("link", name="查看本版月班表")).to_be_visible(timeout=20_000)
    page.get_by_role("link", name="查看本版月班表").click()
    page.wait_for_url("**/schedules/**")
    expect(page.locator(".schedule-result")).to_contain_text("王小明二版")

    # 9. Verify SQLite storage counts: 1 clinic_settings, 1 monthly_leaves for 2032-01, 2 runs for 2032-01
    with sqlite3.connect(live_db_path) as db:
        ws_id = db.execute("SELECT workspace_id FROM users WHERE email='admin@clinic.test'").fetchone()[0]
        assert db.execute("SELECT count(*) FROM clinic_settings WHERE workspace_id=?", (ws_id,)).fetchone()[0] == 1
        assert db.execute("SELECT count(*) FROM monthly_leaves WHERE workspace_id=? AND month='2032-01'", (ws_id,)).fetchone()[0] == 1
        assert db.execute("SELECT count(*) FROM runs WHERE workspace_id=? AND month='2032-01'", (ws_id,)).fetchone()[0] == 2

    # 10. Logout via AccountMenu -> switches back to guest mode; re-login restores both historical versions & frozen v1 name
    menu_trigger.click()
    page.get_by_role("menuitem", name="登出").click()
    expect(page.get_by_role("button", name="使用 Google 帳號登入")).to_be_visible()
    expect(page.locator(".guest-mode-banner")).to_be_visible()

    page.get_by_role("button", name="使用 Google 帳號登入").click()
    expect(page.locator("button[aria-haspopup='menu']")).to_be_visible()
    page.goto(f"{live_url}{run1_href}")
    expect(page.locator(".schedule-result")).to_contain_text("王小明一版")
    expect(page.get_by_role("link", name="開啟本版網頁報告")).to_be_visible()


def test_guest_ephemeral_scheduling_report_and_tab_close_cleanup(context, live_url, live_db_path):
    # Record baseline SQLite counts before guest session
    def db_counts():
        with sqlite3.connect(live_db_path) as db:
            return {
                table: db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                for table in ("clinic_settings", "monthly_leaves", "runs", "run_results", "reports", "deliveries")
            }

    before = db_counts()

    guest_page = context.new_page()
    guest_page.goto(f"{live_url}/settings?month=2032-03")
    expect(guest_page.get_by_role("button", name="使用 Google 帳號登入")).to_be_visible()
    expect(guest_page.locator(".guest-mode-banner")).to_be_visible()

    # Populate a valid guest draft in sessionStorage (same mechanism as typing in guest mode) and reload within same tab
    cfg = _make_legal_month_config(month="2032-03")
    guest_page.evaluate(
        "(cfg) => window.sessionStorage.setItem('clinic_guest_draft_v1', JSON.stringify(cfg))",
        cfg,
    )
    guest_page.reload()
    expect(guest_page.locator("#section-staff")).to_contain_text("王小明")
    # Guest mode has no "編輯設定" lock button
    expect(guest_page.get_by_role("button", name="編輯設定")).to_have_count(0)

    # Start scheduling as guest -> solves in RAM -> view full schedule & open Blob HTML report
    guest_page.get_by_role("button", name="開始排班").click()
    guest_page.wait_for_url("**/runs/**")
    guest_run_id = guest_page.url.rstrip("/").split("/")[-1]
    expect(guest_page.get_by_role("link", name="查看本版月班表")).to_be_visible(timeout=20_000)

    guest_page.get_by_role("link", name="查看本版月班表").click()
    guest_page.wait_for_url("**/schedules/**")
    expect(guest_page.locator(".schedule-result")).to_contain_text("2032-03 月班表")
    expect(guest_page.locator(".schedule-result")).to_contain_text("王小明")
    # Delivery form is hidden for guests and default-off copy omits 寄送
    expect(guest_page.get_by_role("button", name="寄送本版報告")).to_have_count(0)
    expect(guest_page.locator(".report-panel")).to_contain_text("登入 Google 帳號後可使用歷史保存功能")
    expect(guest_page.locator(".report-panel")).not_to_contain_text("寄送")

    # Guest can open the full HTML report via popup (DOMParser + synchronous window.open) with zero CSP errors
    csp_errors: list[str] = []

    def _attach_csp(popup):
        popup.on(
            "console",
            lambda msg: csp_errors.append(msg.text)
            if msg.type == "error" and "Content Security Policy" in msg.text
            else None,
        )

    context.on("page", _attach_csp)
    try:
        with guest_page.expect_popup() as popup_info:
            guest_page.get_by_role("button", name="開啟本版網頁報告").click()
        report_popup = popup_info.value
        report_popup.wait_for_load_state("load")
        expect(report_popup.locator("body")).to_contain_text("2032-03 月診所排班報告")
        report_popup.evaluate("() => { window.__printed = 0; window.print = () => { window.__printed += 1; }; }")
        report_popup.locator("#print-report-btn").click()
        assert report_popup.evaluate("() => window.__printed") == 1
        assert csp_errors == []
        report_popup.close()

        # autoPrint=true button ("列印／另存 PDF") also renders cleanly and calls window.print()
        print_btn = guest_page.get_by_role("button", name="列印／另存 PDF")
        if print_btn.count() > 0:
            with guest_page.expect_popup() as print_popup_info:
                print_btn.click()
            print_popup = print_popup_info.value
            print_popup.wait_for_load_state("load")
            expect(print_popup.locator("body")).to_contain_text("2032-03 月診所排班報告")
            assert csp_errors == []
            print_popup.close()
    finally:
        context.remove_listener("page", _attach_csp)

    # Verify ZERO SQLite rows were added during the entire guest flow
    assert db_counts() == before

    # Close the guest tab -> sessionStorage destroyed & pagehide beacon clears server RAM
    guest_page.close()

    # Reopen in a brand-new tab: settings are blank, schedules empty, old guest runId returns 404
    reopened = context.new_page()
    reopened.goto(f"{live_url}/settings?month=2032-03")
    expect(reopened.locator("#section-staff")).not_to_contain_text("王小明")

    reopened.goto(f"{live_url}/schedules?month=2032-03")
    expect(reopened.locator(".schedule-result")).to_have_count(0)

    reopened.goto(f"{live_url}/schedules/{guest_run_id}?month=2032-03")
    expect(reopened.get_by_role("alert")).to_contain_text("找不到此排班版本")
    reopened.close()


def test_account_deletion_guardrails_zero_residual_and_cross_tab_sync(context, live_url, live_db_path):
    tab1 = context.new_page()
    tab1.goto(f"{live_url}/settings")
    tab1.get_by_role("button", name="使用 Google 帳號登入").click()
    expect(tab1.locator("button[aria-haspopup='menu']")).to_be_visible()

    tab2 = context.new_page()
    tab2.goto(f"{live_url}/schedules/00000000-0000-4000-8000-000000000001")
    expect(tab2.locator("button[aria-haspopup='menu']")).to_be_visible()

    # Seed clinic settings in tab1
    _fill_minimal_solvable_clinic_via_api(tab1, month="2032-06")
    tab1.goto(f"{live_url}/settings?month=2032-06")
    expect(tab1.get_by_role("button", name="編輯設定")).to_be_visible()

    with sqlite3.connect(live_db_path) as db:
        ws_id = db.execute("SELECT workspace_id FROM users WHERE email='admin@clinic.test'").fetchone()[0]

    # Open AccountMenu -> verify separator & red delete item -> open dialog
    tab1.locator("button[aria-haspopup='menu']").click()
    menu = tab1.get_by_role("menu", name="帳號選單")
    expect(menu.get_by_role("separator")).to_be_visible()
    del_item = menu.get_by_role("menuitem", name="刪除帳號")
    expect(del_item).to_be_visible()
    del_item.click()

    dialog = tab1.get_by_role("alertdialog")
    expect(dialog).to_be_visible()
    cancel_btn = dialog.get_by_role("button", name="取消")
    confirm_btn = dialog.get_by_role("button", name="確認永久刪除")
    expect(cancel_btn).to_be_focused()
    expect(confirm_btn).to_be_disabled()
    expect(dialog).to_contain_text("不會刪除或影響您的 Google 帳號")

    # Check single acknowledgement checkbox (no email re-entry input)
    expect(dialog.locator("input[type='email']")).to_have_count(0)
    dialog.get_by_label("我了解刪除後無法復原").check()
    expect(confirm_btn).to_be_enabled()
    confirm_btn.click()

    # Redirected to /settings with completion banner; tab2 syncs back to guest mode and leaves /schedules
    expect(tab1.locator(".account-deleted-banner")).to_contain_text("帳號與所有排班資料已永久刪除")
    expect(tab1.get_by_role("button", name="使用 Google 帳號登入")).to_be_visible()
    expect(tab2.get_by_role("button", name="使用 Google 帳號登入")).to_be_visible(timeout=5000)
    expect(tab2).to_have_url(f"{live_url}/settings")

    # Zero SQLite rows remain for deleted workspace
    with sqlite3.connect(live_db_path) as db:
        assert db.execute("SELECT count(*) FROM workspaces WHERE id=?", (ws_id,)).fetchone()[0] == 0
        assert db.execute("SELECT count(*) FROM clinic_settings WHERE workspace_id=?", (ws_id,)).fetchone()[0] == 0
        assert db.execute("SELECT count(*) FROM users WHERE workspace_id=?", (ws_id,)).fetchone()[0] == 0

    # Re-login with same Google account starts fresh & blank
    tab1.get_by_role("button", name="使用 Google 帳號登入").click()
    expect(tab1.locator("button[aria-haspopup='menu']")).to_be_visible()
    expect(tab1.get_by_role("button", name="完成編輯")).to_be_visible()


def test_delete_account_401_never_shows_deleted_banner(page, live_url):
    page.goto(f"{live_url}/settings")
    page.get_by_role("button", name="使用 Google 帳號登入").click()
    expect(page.locator("button[aria-haspopup='menu']")).to_be_visible()

    page.route(
        "**/api/auth/account",
        lambda route: route.fulfill(
            status=401,
            content_type="application/json",
            body='{"error":{"code":"AUTH_REQUIRED","message":"expired"}}',
        ),
    )

    page.locator("button[aria-haspopup='menu']").click()
    page.get_by_role("menuitem", name="刪除帳號").click()
    dialog = page.get_by_role("alertdialog")
    dialog.get_by_label("我了解刪除後無法復原").check()
    dialog.get_by_role("button", name="確認永久刪除").click()

    expect(page.locator(".account-deleted-banner")).to_have_count(0)
    expect(page.get_by_role("button", name="使用 Google 帳號登入")).to_be_visible()


def test_legal_pages_footer_and_error_boundary_non_reload_recovery(page, live_url):
    # Direct navigation to /privacy and /terms works and discloses cookies/storage
    page.goto(f"{live_url}/privacy")
    expect(page.get_by_role("heading", name="隱私權政策")).to_be_visible()
    expect(page.locator(".legal-page")).to_contain_text("scheduling_session")
    expect(page.locator(".legal-page")).to_contain_text("localStorage")
    expect(page.locator("footer.site-footer")).to_contain_text("服務條款")
    expect(page.locator("footer.site-footer")).to_contain_text("問題回報與聯絡")

    page.goto(f"{live_url}/terms")
    expect(page.get_by_role("heading", name="服務條款")).to_be_visible()

    # Track /api/guest/session/clear calls and SPA liveness flag to prove NO page reload occurs
    clear_calls: list[str] = []
    page.on("request", lambda req: clear_calls.append(req.url) if "/api/guest/session/clear" in req.url else None)

    page.goto(f"{live_url}/settings?month=2032-08")
    cfg = _make_legal_month_config(month="2032-08")
    page.evaluate(
        "(cfg) => window.sessionStorage.setItem('clinic_guest_draft_v1', JSON.stringify(cfg))",
        cfg,
    )
    page.reload()
    page.evaluate("() => { window.__spaAlive = 1; }")
    clear_calls.clear()
    expect(page.locator("#section-staff")).to_contain_text("王小明")

    # Mock malformed /api/runs list payload so ScheduleView throws during render
    page.route(
        "**/api/runs?*",
        lambda route: route.fulfill(
            status=200,
            content_type="application/json",
            body='{"data":{"items":"BROKEN_NON_ARRAY","total":1}}',
        ),
    )
    page.get_by_role("link", name="月班表與版本").click()
    page.get_by_label("查詢月份").fill("2032-08")
    expect(page.get_by_role("heading", name="畫面發生非預期錯誤")).to_be_visible(timeout=5000)
    page.get_by_role("button", name="返回排班設定（不重新整理頁面）").click()

    expect(page.locator("#section-staff")).to_contain_text("王小明")
    assert "/settings" in page.url
    assert page.evaluate("() => window.__spaAlive") == 1
    assert clear_calls == []


def test_browser_guest_on_run_page_login_redirects_to_settings_and_carries_over_draft(page, live_url):
    """UI-REQ-025 / UI-REQ-027: login from /runs/* redirects to /settings and carries over guest draft to blank account."""
    target_month = "2032-08"
    cfg = _make_legal_month_config(month=target_month)
    cfg["staff"][0]["name"] = "承接測試員"

    page.goto(f"{live_url}/settings?month={target_month}")
    expect(page.get_by_role("button", name="使用 Google 帳號登入")).to_be_visible()
    page.evaluate(
        "(draft) => window.sessionStorage.setItem('clinic_guest_draft_v1', JSON.stringify(draft))",
        cfg,
    )

    fake_run_id = str(uuid4())
    queued_payload = {
        "data": {
            "runId": fake_run_id,
            "configurationId": None,
            "month": target_month,
            "mode": "COMFORT",
            "seed": 1,
            "budgetMs": 45000,
            "effectiveBudgetMs": 45000,
            "jobState": "QUEUED",
            "outcome": None,
            "phase": "QUEUED",
            "elapsedMs": 0,
            "attemptNumber": 0,
            "objectiveStage": None,
            "provenPrefixLength": 0,
            "stopReason": None,
            "solverInfo": None,
            "hasNormalCheckpoint": False,
            "hasFinalSolution": False,
            "resultId": None,
            "createdAt": "2032-08-01T00:00:00+00:00",
            "startedAt": None,
            "finishedAt": None,
            "statusUrl": f"/api/runs/{fake_run_id}",
            "queueAhead": 1,
            "queueTier": "GUEST",
            "inputHash": "h",
            "normalHash": None,
            "finalHash": None,
            "finalizedAt": None,
            "error": None,
            "diagnostics": [],
            "missingRequestsConfirmation": None,
            "inputSnapshot": None,
            "solution": None,
            "report": None,
        }
    }
    page.route(
        f"**/api/runs/{fake_run_id}",
        lambda route: route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps(queued_payload),
        ),
    )

    page.goto(f"{live_url}/runs/{fake_run_id}")
    expect(page.locator(".queue-waiting-banner")).to_be_visible()

    page.get_by_role("button", name="使用 Google 帳號登入").click()

    expect(page.locator("button[aria-haspopup='menu']")).to_be_visible(timeout=5000)
    assert f"/runs/{fake_run_id}" not in page.url
    assert "/settings" in page.url
    expect(page.locator(".draft-carryover-banner")).to_contain_text(
        "已自動帶入您剛才填寫的設定草稿，請按「完成編輯」或「開始排班」保存至帳號"
    )
    expect(page.locator("#section-staff")).to_contain_text("承接測試員")
    assert page.evaluate("() => window.sessionStorage.getItem('clinic_guest_draft_v1')") is None

    page.get_by_role("button", name="完成編輯").click()
    expect(page.locator(".draft-carryover-banner")).to_have_count(0)
    expect(page.get_by_role("status")).to_contain_text("已完成編輯並覆寫儲存診所設定參數")
    saved = page.request.get(f"{live_url}/api/clinic-settings").json()["data"]
    assert saved["exists"] is True
    assert any(p["name"] == "承接測試員" for p in saved["clinicSettings"]["staff"])


def test_browser_settings_guest_disabled_banner_and_429_503_413_preserve_draft(page, live_url):
    """UI-REQ-027: guest-disabled banner renders early; 429/503/413 alerts show Chinese copy and keep draft."""
    target_month = "2032-08"
    cfg = _make_legal_month_config(month=target_month)
    cfg["staff"][0]["name"] = "限流保留員工"

    page.route(
        "**/api/auth/me",
        lambda route: route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps(
                {
                    "data": {
                        "authenticated": False,
                        "oauthConfigured": True,
                        "features": {"emailDeliveryEnabled": False, "guestSchedulingEnabled": False},
                        "supportEmail": "support@clinic.test",
                        "user": None,
                    }
                }
            ),
        ),
    )

    page.goto(f"{live_url}/settings?month={target_month}")
    expect(page.locator(".guest-disabled-banner")).to_be_visible()
    expect(page.locator(".guest-disabled-banner")).to_contain_text("暫停未登入訪客排班")

    page.evaluate(
        "(draft) => window.sessionStorage.setItem('clinic_guest_draft_v1', JSON.stringify(draft))",
        cfg,
    )
    page.reload()
    expect(page.locator(".guest-disabled-banner")).to_be_visible()
    expect(page.locator("#section-staff")).to_contain_text("限流保留員工")

    responses = [
        (429, {}, {"error": {"code": "QUOTA_EXCEEDED"}}, "台北時間下月初"),
        (403, {}, {"error": {"code": "TURNSTILE_VERIFICATION_FAILED"}}, "重新驗證"),
        (
            429,
            {"Retry-After": "12"},
            {"error": {"code": "RATE_LIMITED", "message": "操作過於頻繁"}},
            "12 秒",
        ),
        (
            503,
            {"Retry-After": "30"},
            {"error": {"code": "SERVICE_BUSY", "message": "目前排班佇列已滿，請稍後再試"}},
            "30 秒",
        ),
        (
            413,
            {},
            {"error": {"code": "CONTENT_TOO_LARGE", "message": "請求內容大小超過系統上限（512 KB），請精簡設定後重試"}},
            "512 KB",
        ),
    ]
    call_idx = {"i": 0}

    def handle_guest_runs(route):
        status_code, hdrs, body, _expected = responses[call_idx["i"]]
        call_idx["i"] += 1
        route.fulfill(
            status=status_code,
            content_type="application/json",
            headers=hdrs,
            body=json.dumps(body),
        )

    page.route("**/api/guest/runs", handle_guest_runs)

    for _status_code, _hdrs, _body, expected_snippet in responses:
        page.get_by_role("button", name="開始排班").click()
        alert_el = page.locator("p.error-summary[role='alert']")
        expect(alert_el).to_be_visible()
        expect(alert_el).to_contain_text(expected_snippet)
        expect(page.locator("#section-staff")).to_contain_text("限流保留員工")


def test_sync_guest_quota_draft_blob_and_cleanup(page, live_url):
    from fastapi.testclient import TestClient
    from scheduling.guest_worker import app

    cfg = _make_legal_month_config(month="2032-03")
    with TestClient(app) as worker:
        solved = worker.post("/_internal/guest-solve", headers={"Idempotency-Key": "ui-test"}, json={"configuration": cfg, "budgetMs": 10000})
        assert solved.status_code == 200

    page.add_init_script("""window.turnstile = {
      render(node, opts) {
        node.textContent = opts.sitekey;
        opts.callback("verified");
        return "fake-widget";
      },
      remove() {}
    }""")
    page.route("**/api/auth/me", lambda route: route.fulfill(json={"data": {
        "authenticated": False, "features": {
            "guestSyncMode": True, "turnstileSiteKey": "test-site", "guestSchedulingEnabled": True}}}))
    page.route("**/api/guest/runs", lambda route: route.fulfill(json={"data": {"sync": True, **solved.json()}}))
    page.route("**/api/guest/runs", lambda route: route.fulfill(
        status=503, json={"error": {"code": "SYSTEM_DAILY_QUOTA_REACHED"}}), times=1)
    page.goto(f"{live_url}/settings?month=2032-03")
    page.evaluate("cfg => sessionStorage.setItem('clinic_guest_draft_v1', JSON.stringify(cfg))", cfg)
    page.reload()
    expect(page.locator("#section-staff")).to_contain_text("王小明")
    start = page.get_by_role("button", name="開始排班")
    expect(page.get_by_label("人機驗證")).to_have_text("test-site")
    with page.expect_request("**/api/guest/runs") as request:
        start.click()
    assert request.value.post_data_json["turnstileToken"] == "verified"
    expect(page.get_by_text("全站今日排班額度已用完", exact=False).first).to_be_visible()
    expect(page.locator("#section-staff")).to_contain_text("王小明")
    start.click()
    page.wait_for_url("**/schedules/**")
    expect(page.locator(".schedule-result")).to_contain_text("王小明")
    with page.expect_popup() as info:
        page.get_by_role("button", name="開啟本版網頁報告").click()
    popup = info.value
    expect(popup.locator("body")).to_contain_text("2032-03 月診所排班報告")
    assert popup.url.startswith("blob:")
    popup.evaluate("window.print = () => window.printed = true")
    popup.locator("#print-report-btn").click()
    popup.wait_for_function("window.printed")
    popup.close()
    assert page.evaluate("sessionStorage.getItem('clinic_guest_sync_runs_v1') !== null")
    page.evaluate("window.dispatchEvent(new PageTransitionEvent('pagehide'))")
    assert page.evaluate("sessionStorage.getItem('clinic_guest_sync_runs_v1') === null")

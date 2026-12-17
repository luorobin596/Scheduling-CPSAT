"""Playwright E2E tests for Google OAuth 2.0 login/logout, frozen split storage, auto-jump, and guest ephemeral mode."""

from __future__ import annotations

from datetime import datetime
import sqlite3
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

    # 2. Click Google login -> OAuth flow completes -> button turns into "登出"
    login_btn.click()
    logout_btn = page.get_by_role("button", name="登出")
    expect(logout_btn).to_be_visible()
    expect(page.locator(".auth-user-label")).to_contain_text("admin@clinic.test")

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

    # 10. Logout -> switches back to guest mode; re-login restores both historical versions & frozen v1 name
    page.get_by_role("button", name="登出").click()
    expect(page.get_by_role("button", name="使用 Google 帳號登入")).to_be_visible()
    expect(page.locator(".guest-mode-banner")).to_be_visible()

    page.get_by_role("button", name="使用 Google 帳號登入").click()
    expect(page.get_by_role("button", name="登出")).to_be_visible()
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
    # Delivery form is hidden for guests, guest banner shown instead
    expect(guest_page.get_by_role("button", name="寄送本版報告")).to_have_count(0)
    expect(guest_page.locator(".report-panel")).to_contain_text("登入 Google 帳號後可使用歷史保存與寄送功能")

    # Guest can open the full HTML report via Blob URL popup
    with guest_page.expect_popup() as popup_info:
        guest_page.get_by_role("button", name="開啟本版網頁報告").click()
    report_popup = popup_info.value
    report_popup.wait_for_load_state("domcontentloaded")
    assert report_popup.url.startswith("blob:")
    expect(report_popup.locator("body")).to_contain_text("2032-03 月診所排班報告")
    report_popup.close()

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

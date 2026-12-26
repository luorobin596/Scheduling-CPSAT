"""Playwright E2E acceptance tests for 5.1 deliver-selected-report (T22 & T23, API-REQ-005, UI-REQ-006).

Named alphabetically after test_configuration.py / test_staff.py; tests real loopback SMTP wire
delivery, browser idempotent retry & explicit resend, unconfigured SMTP, and UNKNOWN reload safety.
"""

from __future__ import annotations

from email import policy as email_policy
from email.parser import BytesParser
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
from time import monotonic, sleep
from urllib.error import URLError
from urllib.request import urlopen

from playwright.sync_api import expect
import pytest

from tests.browser.conftest import login_fresh_account
from tests.browser.test_version_reports import _save_and_publish_run
from tests.browser.test_version_schedules import _make_browser_schedule_config
from tests.test_deliver_selected_report import LocalSmtpDouble


def _reserve_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.fixture()
def smtp_live_server(tmp_path):
    """Dedicated local uvicorn + loopback SMTP double so browser tests exercise real smtplib end-to-end."""
    root = Path(__file__).resolve().parents[2]
    data_dir = tmp_path / "smtp_app_data"
    data_dir.mkdir()
    port = _reserve_port()
    url = f"http://127.0.0.1:{port}"
    existing_pp = os.environ.get("PYTHONPATH", "")
    pp_parts = [str(root), str(root / "src")]
    if existing_pp:
        pp_parts.append(existing_pp)

    with LocalSmtpDouble() as smtp:
        env = {
            **os.environ,
            "SCHEDULING_DATA_DIR": str(data_dir),
            "SCHEDULING_EMAIL_DELIVERY_ENABLED": "1",
            "PYTHONPATH": os.pathsep.join(pp_parts),
            "SMTP_HOST": smtp.host,
            "SMTP_PORT": str(smtp.port),
            "SMTP_FROM": "clinic@example.test",
            "SMTP_SECURITY": "NONE",
        }
        proc = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "tests.browser.test_server:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
                "--log-level",
                "error",
            ],
            cwd=str(root),
            env=env,
        )
        try:
            deadline = monotonic() + 15
            while True:
                if proc.poll() is not None:
                    raise RuntimeError(f"SMTP test server exited prematurely with code {proc.returncode}")
                try:
                    with urlopen(f"{url}/api/auth/me", timeout=1) as resp:
                        if resp.status == 200:
                            break
                except (URLError, OSError):
                    pass
                if monotonic() > deadline:
                    raise RuntimeError("SMTP test server did not start in time")
                sleep(0.05)
            yield url, smtp, data_dir / "scheduling.sqlite3"
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)


@pytest.fixture()
def email_enabled_no_smtp_server(tmp_path):
    """Dedicated local uvicorn with email delivery enabled but SMTP env vars cleared."""
    root = Path(__file__).resolve().parents[2]
    data_dir = tmp_path / "email_no_smtp_data"
    data_dir.mkdir()
    port = _reserve_port()
    url = f"http://127.0.0.1:{port}"
    existing_pp = os.environ.get("PYTHONPATH", "")
    pp_parts = [str(root), str(root / "src")]
    if existing_pp:
        pp_parts.append(existing_pp)

    env = {
        k: v
        for k, v in os.environ.items()
        if k not in ("SMTP_HOST", "SMTP_PORT", "SMTP_USER", "SMTP_PASSWORD", "SMTP_FROM", "SMTP_SECURITY")
    }
    env.update(
        {
            "SCHEDULING_DATA_DIR": str(data_dir),
            "SCHEDULING_EMAIL_DELIVERY_ENABLED": "1",
            "PYTHONPATH": os.pathsep.join(pp_parts),
        }
    )
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "tests.browser.test_server:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--log-level",
            "error",
        ],
        cwd=str(root),
        env=env,
    )
    try:
        deadline = monotonic() + 15
        while True:
            if proc.poll() is not None:
                raise RuntimeError(f"Email-enabled no-SMTP server exited prematurely with code {proc.returncode}")
            try:
                with urlopen(f"{url}/api/auth/me", timeout=1) as resp:
                    if resp.status == 200:
                        break
            except (URLError, OSError):
                pass
            if monotonic() > deadline:
                raise RuntimeError("Email-enabled no-SMTP server did not start in time")
            sleep(0.05)
        yield url, data_dir / "scheduling.sqlite3"
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)


def test_browser_deliver_historical_version_idempotent_retry_and_explicit_resend(page, smtp_live_server):
    url, smtp, db_path = smtp_live_server
    login_fresh_account(page, url, db_path)
    month = "2029-12"

    cfg_alpha = _make_browser_schedule_config(
        month=month,
        staff1_name="林甲郵件舊版",
        peds_color="#cc0000",
        staff1_leave_days=[{"date": "2029-12-03", "kind": "FULL_OFF", "offShiftIds": []}],
        mon_a_target=3,
    )
    saved_alpha, run_alpha = _save_and_publish_run(page, url, cfg_alpha, base_config_id=None, seed=61)
    emp_nums = {p["staffId"]: p["employeeNumber"] for p in saved_alpha["configuration"]["staff"]}

    cfg_beta = _make_browser_schedule_config(
        month=month,
        staff1_name="林乙郵件新版",
        peds_color="#cc0000",
        staff1_leave_days=[],
        mon_a_target=2,
        employee_numbers=emp_nums,
    )
    _, run_beta = _save_and_publish_run(
        page, url, cfg_beta, base_config_id=saved_alpha["configurationId"], seed=62
    )

    # Open schedules page, switch to historical Alpha (第 1 版)
    page.goto(f"{url}/schedules?month={month}")
    expect(page.locator("table.schedule-table thead")).to_contain_text("林乙郵件新版")
    page.locator(f'button[data-run-id="{run_alpha["runId"]}"]').click()
    expect(page.locator("table.schedule-table thead")).to_contain_text("林甲郵件舊版")

    report_panel = page.get_by_role("region", name="本版報告與列印")
    expect(report_panel.get_by_role("link", name="列印／另存 PDF")).to_be_visible(timeout=20000)

    # Viewing HTML report must NOT create any delivery intents
    alpha_html_href = report_panel.get_by_role("link", name="開啟本版網頁報告").get_attribute("href")
    assert alpha_html_href is not None
    assert page.request.get(f"{url}{alpha_html_href}").status == 200
    expect(report_panel).to_contain_text("本版寄送紀錄（共 0 筆）")
    assert len(smtp.received) == 0

    # Intercept first POST /deliveries with transient 503 to verify browser reuses the exact same Idempotency-Key!
    captured_keys: list[str] = []
    fail_once = {"pending": True}

    def _intercept_delivery(route):
        if route.request.method == "POST":
            key = route.request.headers.get("idempotency-key", "")
            captured_keys.append(key)
            if fail_once["pending"]:
                fail_once["pending"] = False
                route.fulfill(
                    status=503,
                    content_type="application/json",
                    body=json.dumps({"error": {"code": "DATABASE_BUSY", "message": "資料庫忙碌，請重試"}}),
                )
                return
        route.continue_()

    page.route("**/api/reports/*/deliveries", _intercept_delivery)

    recipient_input = report_panel.get_by_label("收件人信箱")
    send_btn = report_panel.get_by_role("button", name="寄送本版報告")
    recipient_input.fill("chief@clinic.test")

    # 1st click hits simulated 503
    send_btn.click()
    expect(report_panel.get_by_role("alert")).to_contain_text("資料庫忙碌")
    assert len(captured_keys) == 1

    # 2nd click retries with the EXACT SAME Idempotency-Key -> succeeds & delivers ONCE
    send_btn.click()
    expect(report_panel).to_contain_text("已寄出（SENT）", timeout=15000)
    expect(report_panel).to_contain_text("本版寄送紀錄（共 1 筆）")
    assert len(captured_keys) == 2
    assert captured_keys[0] == captured_keys[1]
    assert len(smtp.received) == 1

    # Verify received email matches historical Alpha HTML table with ZERO PDF attachments
    parsed = BytesParser(policy=email_policy.default).parsebytes(smtp.received[0]["raw_bytes"])
    assert smtp.received[0]["rcpt_to"] == ["chief@clinic.test"]
    email_html = parsed.get_body(preferencelist=("html",)).get_content()
    assert "<table" in email_html
    assert "林甲郵件舊版" in email_html
    assert "林乙郵件新版" not in email_html
    assert run_alpha["resultId"] in email_html
    attachments = list(parsed.iter_attachments())
    assert attachments == []

    # 3rd explicit click after accepted send uses a NEW Idempotency-Key -> creates 2nd delivery intent
    send_btn.click()
    expect(report_panel).to_contain_text("本版寄送紀錄（共 2 筆）", timeout=15000)
    assert len(captured_keys) == 3
    assert captured_keys[2] != captured_keys[1]

    # Wait until 2nd email completes, then simulate mid-DATA disconnect -> UNKNOWN!
    deadline = monotonic() + 10.0
    while monotonic() < deadline and len(smtp.received) < 2:
        sleep(0.05)
    assert len(smtp.received) == 2

    smtp.mode = "drop_after_data"
    recipient_input.fill("unknown-case@clinic.test")
    send_btn.click()
    expect(report_panel).to_contain_text("結果不明（UNKNOWN）", timeout=15000)
    expect(report_panel).to_contain_text("系統不會自動補寄")
    assert len(smtp.received) == 3

    # Reload page on Alpha -> UNKNOWN record persists and reload NEVER auto-resends!
    page.reload()
    expect(report_panel).to_contain_text("結果不明（UNKNOWN）", timeout=15000)
    expect(report_panel).to_contain_text("本版寄送紀錄（共 3 筆）")
    sleep(0.2)
    assert len(smtp.received) == 3

    # Beta version still has 0 delivery intents
    page.locator(f'button[data-run-id="{run_beta["runId"]}"]').click()
    expect(report_panel).to_contain_text("本版寄送紀錄（共 0 筆）", timeout=10000)


def test_browser_unconfigured_smtp_keeps_schedule_and_print_usable(page, email_enabled_no_smtp_server):
    url, db_path = email_enabled_no_smtp_server
    login_fresh_account(page, url, db_path)
    month = "2030-01"
    cfg = _make_browser_schedule_config(
        month=month,
        staff1_name="林未設信箱",
        peds_color="#cc0000",
        staff1_leave_days=[],
        mon_a_target=2,
    )
    _, run_info = _save_and_publish_run(page, url, cfg, base_config_id=None, seed=71)

    page.goto(f"{url}/schedules/{run_info['runId']}?month={month}")
    report_panel = page.get_by_role("region", name="本版報告與列印")
    expect(report_panel.get_by_role("link", name="列印／另存 PDF")).to_be_visible(timeout=20000)

    report_panel.get_by_label("收件人信箱").fill("admin@clinic.test")
    report_panel.get_by_role("button", name="寄送本版報告").click()
    expect(report_panel.get_by_role("alert")).to_contain_text("尚未設定 SMTP")
    expect(report_panel).to_contain_text("本版寄送紀錄（共 0 筆）")

    # Schedule table and HTML/print links remain completely accessible
    expect(page.locator("table.schedule-table thead")).to_contain_text("林未設信箱")
    expect(report_panel.get_by_role("link", name="開啟本版網頁報告")).to_be_visible()
    expect(report_panel.get_by_role("link", name="列印／另存 PDF")).to_be_visible()


def test_browser_email_delivery_hidden_and_403_by_default(page, live_url, live_db_path):
    login_fresh_account(page, live_url, live_db_path)
    month = "2030-02"
    cfg = _make_browser_schedule_config(
        month=month,
        staff1_name="林預設關閉寄送",
        peds_color="#cc0000",
        staff1_leave_days=[],
        mon_a_target=2,
    )
    _, run_info = _save_and_publish_run(page, live_url, cfg, base_config_id=None, seed=72)

    page.goto(f"{live_url}/schedules/{run_info['runId']}?month={month}")
    report_panel = page.get_by_role("region", name="本版報告與列印")
    expect(report_panel.get_by_role("link", name="開啟本版網頁報告")).to_be_visible(timeout=20000)
    expect(report_panel.get_by_role("link", name="列印／另存 PDF")).to_be_visible()

    # Entire delivery panel is hidden when email delivery feature flag is off
    expect(report_panel.get_by_label("收件人信箱")).to_have_count(0)
    expect(report_panel.get_by_role("button", name="寄送本版報告")).to_have_count(0)

    # Direct API call deterministically returns 403 FEATURE_DISABLED
    rep_href = report_panel.get_by_role("link", name="開啟本版網頁報告").get_attribute("href")
    assert rep_href is not None
    report_id = rep_href.rstrip("/").split("/")[-1]
    resp = page.request.get(f"{live_url}/api/reports/{report_id}/deliveries")
    assert resp.status == 403
    assert resp.json()["error"]["code"] == "FEATURE_DISABLED"

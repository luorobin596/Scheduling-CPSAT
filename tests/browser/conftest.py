import os
from pathlib import Path
import socket
import subprocess
import sys
from time import monotonic, sleep
from urllib.error import URLError
from urllib.request import urlopen

import pytest


def _ensure_fresh_dist():
    root = Path(__file__).resolve().parents[2]
    dist_index = root / "web/dist/index.html"
    if not dist_index.exists():
        raise RuntimeError("web/dist/index.html is missing; run 'npm --prefix web run build' first")
    dist_mtime = dist_index.stat().st_mtime
    sources = [root / "web/index.html", *(root / "web/src").rglob("*")]
    newest = max((p.stat().st_mtime for p in sources if p.is_file()), default=0)
    if newest > dist_mtime + 1:
        raise RuntimeError("web/dist is older than web/src; run 'npm --prefix web run build' before browser tests")


def _reserve_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.fixture(scope="session")
def live_server_info(tmp_path_factory):
    _ensure_fresh_dist()
    root = Path(__file__).resolve().parents[2]
    data_dir = tmp_path_factory.mktemp("local")
    port = _reserve_port()
    url = f"http://127.0.0.1:{port}"
    existing_pp = os.environ.get("PYTHONPATH", "")
    pp_parts = [str(root), str(root / "src")]
    if existing_pp:
        pp_parts.append(existing_pp)
    env = {
        **os.environ,
        "SCHEDULING_DATA_DIR": str(data_dir),
        "PYTHONPATH": os.pathsep.join(pp_parts),
        "SCHEDULING_RL_AUTH_RUN_PER_MIN": "100",
        "SCHEDULING_RL_AUTH_RUN_PER_HOUR": "1000",
        "SCHEDULING_RL_GUEST_RUN_PER_10MIN": "100",
        "SCHEDULING_RL_GUEST_RUN_PER_HOUR": "1000",
        "SCHEDULING_RL_OAUTH_PER_MIN": "100",
        "SCHEDULING_RL_WRITE_PER_MIN": "1000",
        "SCHEDULING_RL_READ_AUTH_PER_MIN": "1000",
        "SCHEDULING_RL_READ_GUEST_PER_MIN": "1000",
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
            "--timeout-keep-alive",
            "65",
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
                raise RuntimeError(f"Local API exited prematurely with code {proc.returncode}")
            try:
                with urlopen(f"{url}/api/auth/me", timeout=1) as resp:
                    if resp.status == 200:
                        break
            except (URLError, OSError):
                pass
            if monotonic() > deadline:
                raise RuntimeError("Local API did not start in time")
            sleep(0.05)
        yield {"url": url, "db_path": data_dir / "scheduling.sqlite3"}
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)


@pytest.fixture(scope="session")
def live_url(live_server_info):
    return live_server_info["url"]


@pytest.fixture(scope="session")
def live_db_path(live_server_info):
    return live_server_info["db_path"]


@pytest.fixture(scope="session")
def browser_type_launch_args(browser_type_launch_args):
    launch_args = {
        **browser_type_launch_args,
        "args": [
            *browser_type_launch_args.get("args", []),
            "--disable-dev-shm-usage",
            "--disable-gpu",
        ],
    }
    if sys.platform == "linux":
        launch_args["chromium_sandbox"] = False
    return launch_args


@pytest.fixture(scope="session")
def _shared_browser_context(browser, browser_context_args):
    ctx = browser.new_context(**browser_context_args)
    try:
        yield ctx
    finally:
        ctx.close()


def _cleanup_account_workspaces(db_path: Path) -> None:
    """Remove per-test ACCOUNT workspace rows so deterministic test staff UUIDs never collide across tests."""
    import sqlite3

    if not db_path.exists():
        return
    with sqlite3.connect(db_path, timeout=30) as db:
        db.execute("PRAGMA foreign_keys = ON")
        acct_ids = [
            row[0]
            for row in db.execute("SELECT id FROM workspaces WHERE kind = 'ACCOUNT'").fetchall()
        ]
        if not acct_ids:
            return
        placeholders = ",".join("?" for _ in acct_ids)
        db.execute(
            f"DELETE FROM deliveries WHERE report_id IN (SELECT id FROM reports WHERE workspace_id IN ({placeholders}))",
            acct_ids,
        )
        db.execute(f"DELETE FROM reports WHERE workspace_id IN ({placeholders})", acct_ids)
        db.execute(
            f"DELETE FROM run_results WHERE run_id IN (SELECT id FROM runs WHERE workspace_id IN ({placeholders}))",
            acct_ids,
        )
        db.execute(f"DELETE FROM runs WHERE workspace_id IN ({placeholders})", acct_ids)
        db.execute(f"DELETE FROM configuration_heads WHERE workspace_id IN ({placeholders})", acct_ids)
        db.execute(f"DELETE FROM configuration_versions WHERE workspace_id IN ({placeholders})", acct_ids)
        db.execute(f"DELETE FROM clinic_settings WHERE workspace_id IN ({placeholders})", acct_ids)
        db.execute(f"DELETE FROM monthly_leaves WHERE workspace_id IN ({placeholders})", acct_ids)
        db.execute(f"DELETE FROM staff_registry WHERE workspace_id IN ({placeholders})", acct_ids)
        db.execute(f"DELETE FROM idempotency_requests WHERE workspace_id IN ({placeholders})", acct_ids)
        db.execute(
            f"DELETE FROM auth_sessions WHERE user_id IN (SELECT id FROM users WHERE workspace_id IN ({placeholders}))",
            acct_ids,
        )
        db.execute(f"DELETE FROM users WHERE workspace_id IN ({placeholders})", acct_ids)
        db.execute(f"DELETE FROM workspaces WHERE id IN ({placeholders})", acct_ids)


@pytest.fixture
def context(_shared_browser_context, live_db_path):
    try:
        yield _shared_browser_context
    finally:
        _shared_browser_context.unroute_all()
        _shared_browser_context.clear_cookies()
        for pg in list(_shared_browser_context.pages):
            pg.close()
        _cleanup_account_workspaces(live_db_path)


@pytest.fixture
def page(context):
    pg = context.new_page()
    try:
        yield pg
    finally:
        if not pg.is_closed():
            pg.close()


def login_fresh_account(context_or_page, live_url: str, live_db_path: Path, *, email: str | None = None) -> str:
    """Create a fresh isolated ACCOUNT workspace + SQLite session and attach its HttpOnly cookie to Playwright."""
    from datetime import UTC, datetime
    from urllib.parse import urlparse
    from uuid import uuid4

    from scheduling.auth import SESSION_COOKIE_NAME
    from scheduling.repository import Repository
    from tests.conftest import bind_session_for_workspace

    workspace_id = str(uuid4())
    repo = Repository(live_db_path)
    with repo.connect() as db:
        db.execute("INSERT INTO workspaces VALUES (?, 'ACCOUNT', ?)", (workspace_id, datetime.now(UTC).isoformat()))
    token = bind_session_for_workspace(
        live_db_path,
        workspace_id=workspace_id,
        email=email or f"clinic-{workspace_id[:8]}@example.test",
    )
    parsed = urlparse(live_url)
    ctx = context_or_page.context if hasattr(context_or_page, "context") else context_or_page
    ctx.add_cookies(
        [
            {
                "name": SESSION_COOKIE_NAME,
                "value": token,
                "domain": parsed.hostname or "127.0.0.1",
                "path": "/",
                "httpOnly": True,
                "sameSite": "Lax",
            }
        ]
    )
    return workspace_id


def seed_split_config(page, live_url: str, config: dict, *, save_leave: bool = False) -> dict:
    """Seed an authenticated account's clinic settings and optional monthly leave via split APIs."""
    from scheduling.contracts import split_configuration

    clinic_raw, leave_raw = split_configuration(config)
    resp = page.request.put(
        f"{live_url}/api/clinic-settings",
        headers={"Origin": live_url},
        data={"clinicSettings": clinic_raw},
    )
    assert resp.ok, resp.text()
    clinic_data = resp.json()["data"]
    if save_leave or leave_raw["closedDates"] or leave_raw["requests"]:
        leave_resp = page.request.put(
            f"{live_url}/api/monthly-leaves",
            headers={"Origin": live_url},
            data={"monthlyLeave": leave_raw},
        )
        assert leave_resp.ok, leave_resp.text()
    return clinic_data


def unlock_clinic_settings(page) -> None:
    """Wait for seeded clinic settings to load behind 編輯設定 and click it to unlock inputs."""
    from playwright.sync_api import expect

    edit_btn = page.get_by_role("button", name="編輯設定")
    expect(edit_btn).to_be_visible()
    edit_btn.click()
    expect(page.get_by_role("button", name="完成編輯")).to_be_visible()


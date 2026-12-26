from __future__ import annotations

from copy import deepcopy
from urllib.parse import parse_qs, urlparse
from uuid import uuid4

import httpx
import pytest

from scheduling.api import create_app
from scheduling.auth import (
    AuthService,
    FakeGoogleOAuthClient,
    GoogleUserInfo,
    OAUTH_TXN_COOKIE_NAME,
    OAuthError,
    SESSION_COOKIE_NAME,
    sanitize_return_to,
)
from scheduling.contracts import split_configuration
from scheduling.repository import LOCAL_WORKSPACE, Repository


def test_auth_unit_pkce_state_single_use_and_session_revocation(tmp_path):
    repo = Repository(tmp_path / "auth_unit.sqlite3")
    fake = FakeGoogleOAuthClient(
        {
            "code-alice": GoogleUserInfo(sub="sub-alice", email="alice@clinic.tw", name="Alice"),
        },
        default_code="code-alice",
    )
    auth = AuthService(repo, oauth_client=fake, session_secret="unit-test-secret-0123456789")
    assert not hasattr(auth, "_states")

    assert sanitize_return_to("/schedules?month=2027-01") == "/schedules?month=2027-01"
    assert sanitize_return_to("https://evil.example/phish") == "/settings"
    assert sanitize_return_to("//evil.example/phish") == "/settings"

    auth_url, state, txn_cookie = auth.begin_login(
        redirect_uri="http://test/api/auth/google/callback", return_to="/settings"
    )
    qs = parse_qs(urlparse(auth_url).query)
    assert qs["state"] == [state]
    assert qs["code"] == ["code-alice"]
    assert txn_cookie

    # Missing cookie or forged state is rejected
    with pytest.raises(OAuthError) as missing_cookie:
        auth.complete_login(state=state, code="code-alice", txn_cookie=None)
    assert missing_cookie.value.code == "INVALID_OAUTH_STATE"

    with pytest.raises(OAuthError) as forged:
        auth.complete_login(state="forged-state", code="code-alice", txn_cookie=txn_cookie)
    assert forged.value.code == "INVALID_OAUTH_STATE"

    # Valid completion creates user + ACCOUNT workspace + session
    user1, token1, return_to = auth.complete_login(state=state, code="code-alice", txn_cookie=txn_cookie)
    assert return_to == "/settings"
    assert user1["email"] == "alice@clinic.tw"
    resolved = auth.resolve_session(token1)
    assert resolved is not None
    assert resolved["workspaceId"] == user1["workspaceId"]

    # State + cookie replay is rejected
    with pytest.raises(OAuthError) as replayed:
        auth.complete_login(state=state, code="code-alice", txn_cookie=txn_cookie)
    assert replayed.value.code == "INVALID_OAUTH_STATE"

    # Raw token is never stored plaintext in auth_sessions
    with repo.connect() as db:
        row = db.execute("SELECT token_hash FROM auth_sessions WHERE id=?", (user1["sessionId"],)).fetchone()
        assert row is not None
        assert row["token_hash"] != token1
        ws = db.execute("SELECT kind FROM workspaces WHERE id=?", (user1["workspaceId"],)).fetchone()
        assert ws["kind"] == "ACCOUNT"

    # Logout revokes session immediately
    assert auth.revoke_session(token1) is True
    assert auth.resolve_session(token1) is None

    # Re-login with same Google sub maps back to exact same workspace
    _, state2, txn_cookie2 = auth.begin_login(redirect_uri="http://test/api/auth/google/callback")
    user2, token2, _ = auth.complete_login(state=state2, code="code-alice", txn_cookie=txn_cookie2)
    assert user2["workspaceId"] == user1["workspaceId"]
    assert user2["userId"] == user1["userId"]
    assert auth.resolve_session(token2) is not None


async def _login_client(client: httpx.AsyncClient, fake_oauth: FakeGoogleOAuthClient, code: str, user: GoogleUserInfo):
    fake_oauth.set_next_user(code, user)
    start = await client.get("/api/auth/google/login", follow_redirects=False)
    assert start.status_code == 302
    txn_hdr = start.headers.get("set-cookie", "")
    assert OAUTH_TXN_COOKIE_NAME in txn_hdr
    assert "httponly" in txn_hdr.lower()
    assert "samesite=lax" in txn_hdr.lower()
    loc = start.headers["location"]
    cb = await client.get(loc, follow_redirects=False)
    assert cb.status_code == 302
    return cb


@pytest.mark.anyio
async def test_auth_csrf_missing_forged_tampered_and_cross_browser_replay(tmp_path):
    fake_oauth = FakeGoogleOAuthClient()
    app = create_app(tmp_path / "auth_csrf.sqlite3", start_executor=False, oauth_client=fake_oauth)
    transport = httpx.ASGITransport(app=app)
    async with (
        httpx.AsyncClient(transport=transport, base_url="http://test", headers={"Origin": "http://test"}) as attacker,
        httpx.AsyncClient(transport=transport, base_url="http://test", headers={"Origin": "http://test"}) as victim,
    ):
        fake_oauth.set_next_user("code-attacker", GoogleUserInfo(sub="sub-atk", email="atk@evil.test", name="Atk"))
        start = await attacker.get("/api/auth/google/login", follow_redirects=False)
        assert start.status_code == 302
        callback_url = start.headers["location"]
        parsed = urlparse(callback_url)
        qs = parse_qs(parsed.query)

        # 1. Cross-browser replay: victim has NO oauth_txn cookie
        victim_cb = await victim.get(callback_url, follow_redirects=False)
        assert victim_cb.status_code == 400
        assert victim_cb.json()["error"]["code"] == "INVALID_OAUTH_STATE"
        assert OAUTH_TXN_COOKIE_NAME in victim_cb.headers.get("set-cookie", "")

        # 2. Forged state with valid attacker cookie
        forged_cb = await attacker.get(
            f"/api/auth/google/callback?code=code-attacker&state=forged-state",
            follow_redirects=False,
        )
        assert forged_cb.status_code == 400
        assert forged_cb.json()["error"]["code"] == "INVALID_OAUTH_STATE"

        # 3. Tampered oauth_txn cookie (flip one character)
        start2 = await attacker.get("/api/auth/google/login", follow_redirects=False)
        cb2_url = start2.headers["location"]
        orig_cookie = attacker.cookies.get(OAUTH_TXN_COOKIE_NAME)
        assert orig_cookie is not None
        flipped = ("A" if orig_cookie[-1] != "A" else "B")
        tampered = orig_cookie[:-1] + flipped
        attacker.cookies.set(OAUTH_TXN_COOKIE_NAME, tampered, path="/api/auth/google")
        tampered_cb = await attacker.get(cb2_url, follow_redirects=False)
        assert tampered_cb.status_code == 400
        assert tampered_cb.json()["error"]["code"] == "INVALID_OAUTH_STATE"

        # 4. Callback with HTTPS scheme sets Secure on oauth_txn, session, and logout delete_cookie
        async with httpx.AsyncClient(
            transport=transport, base_url="https://test", headers={"Origin": "https://test"}
        ) as https_client:
            hs = await https_client.get("/api/auth/google/login", follow_redirects=False)
            assert hs.status_code == 302
            assert "secure" in hs.headers.get("set-cookie", "").lower()
            hcb = await https_client.get(hs.headers["location"], follow_redirects=False)
            assert hcb.status_code == 302
            set_cookies = hcb.headers.get_list("set-cookie")
            assert any(SESSION_COOKIE_NAME in sc and "secure" in sc.lower() for sc in set_cookies)
            assert any(OAUTH_TXN_COOKIE_NAME in sc and "max-age=0" in sc.lower() for sc in set_cookies)

            hlogout = await https_client.post("/api/auth/logout")
            assert hlogout.status_code == 200
            del_hdr = hlogout.headers.get("set-cookie", "").lower()
            assert SESSION_COOKIE_NAME in del_hdr
            assert "secure" in del_hdr
            assert "httponly" in del_hdr
            assert "samesite=lax" in del_hdr


@pytest.mark.anyio
async def test_auth_api_login_logout_cookie_and_cross_account_isolation(tmp_path, artificial):
    fake_oauth = FakeGoogleOAuthClient()
    app = create_app(tmp_path / "auth_api.sqlite3", start_executor=False, oauth_client=fake_oauth)

    clinic_raw, _ = split_configuration(artificial)
    ft_ids = [s["staffId"] for s in clinic_raw["staff"] if s["employmentType"] == "FT"]

    transport = httpx.ASGITransport(app=app)
    async with (
        httpx.AsyncClient(transport=transport, base_url="http://test", headers={"Origin": "http://test"}) as client_a,
        httpx.AsyncClient(transport=transport, base_url="http://test", headers={"Origin": "http://test"}) as client_b,
    ):
        # Unauthenticated /api/auth/me
        me0 = await client_a.get("/api/auth/me")
        assert me0.status_code == 200
        assert me0.json()["data"]["authenticated"] is False
        assert me0.json()["data"]["oauthConfigured"] is True
        assert me0.json()["data"]["features"]["emailDeliveryEnabled"] is False

        # Unauthenticated access to protected endpoints returns 401
        assert (await client_a.get("/api/clinic-settings")).status_code == 401
        assert (await client_a.get("/api/monthly-leaves?month=2027-01")).status_code == 401

        # Login Account A
        cb_a = await _login_client(
            client_a,
            fake_oauth,
            "code-a",
            GoogleUserInfo(sub="sub-a", email="a@clinic.tw", name="診所甲"),
        )
        set_cookie = cb_a.headers.get("set-cookie", "")
        assert SESSION_COOKIE_NAME in set_cookie
        assert "httponly" in set_cookie.lower()
        assert "samesite=lax" in set_cookie.lower()

        me_a = await client_a.get("/api/auth/me")
        assert me_a.json()["data"]["authenticated"] is True
        assert me_a.json()["data"]["user"]["email"] == "a@clinic.tw"

        # Account A saves clinic settings, monthly leave, and creates a run
        save_c = await client_a.put("/api/clinic-settings", json={"clinicSettings": clinic_raw})
        assert save_c.status_code == 200
        saved_clinic_a = save_c.json()["data"]["clinicSettings"]
        save_l = await client_a.put(
            "/api/monthly-leaves",
            json={
                "monthlyLeave": {
                    "month": "2027-01",
                    "closedDates": ["2027-01-01"],
                    "requests": [{"staffId": sid, "submissionState": "SUBMITTED", "days": []} for sid in ft_ids],
                }
            },
        )
        assert save_l.status_code == 200
        run_a_resp = await client_a.post(
            "/api/runs",
            headers={"Idempotency-Key": "run-a-1"},
            json={"month": "2027-01"},
        )
        assert run_a_resp.status_code == 202
        run_a_id = run_a_resp.json()["data"]["runId"]

        # Login Account B
        await _login_client(
            client_b,
            fake_oauth,
            "code-b",
            GoogleUserInfo(sub="sub-b", email="b@clinic.tw", name="診所乙"),
        )
        me_b = await client_b.get("/api/auth/me")
        assert me_b.json()["data"]["user"]["workspaceId"] != me_a.json()["data"]["user"]["workspaceId"]

        # Account B cannot see Account A's clinic settings, leaves, or run (404 isolation)
        clinic_b = await client_b.get("/api/clinic-settings")
        assert clinic_b.status_code == 200
        assert clinic_b.json()["data"]["exists"] is False
        leave_b = await client_b.get("/api/monthly-leaves?month=2027-01")
        assert leave_b.status_code == 200
        assert leave_b.json()["data"]["exists"] is False
        assert (await client_b.get(f"/api/runs/{run_a_id}")).status_code == 404
        assert (await client_b.post(f"/api/runs/{run_a_id}/report")).status_code == 404
        runs_b = await client_b.get("/api/runs?month=2027-01")
        assert runs_b.json()["data"]["items"] == []

        # Account A logs out -> old cookie rejected immediately
        old_cookie = client_a.cookies.get(SESSION_COOKIE_NAME)
        logout_resp = await client_a.post("/api/auth/logout")
        assert logout_resp.status_code == 200
        assert (await client_a.get("/api/auth/me")).json()["data"]["authenticated"] is False
        async with httpx.AsyncClient(
            transport=transport,
            base_url="http://test",
            cookies={SESSION_COOKIE_NAME: old_cookie},
            headers={"Origin": "http://test"},
        ) as stale_client:
            assert (await stale_client.get("/api/clinic-settings")).status_code == 401

        # Account A logs back in -> clinic settings & run restored
        await _login_client(
            client_a,
            fake_oauth,
            "code-a-2",
            GoogleUserInfo(sub="sub-a", email="a@clinic.tw", name="診所甲"),
        )
        clinic_a_again = await client_a.get("/api/clinic-settings")
        assert clinic_a_again.json()["data"]["exists"] is True
        assert clinic_a_again.json()["data"]["clinicSettings"]["staff"][0]["name"] == saved_clinic_a["staff"][0]["name"]
        assert (await client_a.get(f"/api/runs/{run_a_id}")).status_code == 200
        deliv_resp = await client_a.get(f"/api/deliveries/{uuid4()}")
        assert deliv_resp.status_code == 403
        assert deliv_resp.json()["error"]["code"] == "FEATURE_DISABLED"


def _slow_progress_worker(payload, event_queue):
    import time

    for i in range(600):
        event_queue.put({"type": "progress", "progress": {"phase": "NORMAL", "step": i}})
        time.sleep(0.05)


@pytest.mark.anyio
async def test_delete_account_hard_deletes_13_tables_isolates_others_and_cancels_active_run(tmp_path):
    import os
    import time

    from scheduling.repository import Conflict
    from tests.test_browse_version_schedules import _make_schedule_month_config
    from tests.test_render_version_reports import _publish_solved_run

    db_path = tmp_path / "delete_account.sqlite3"
    fake_oauth = FakeGoogleOAuthClient()
    app = create_app(db_path, start_executor=True, oauth_client=fake_oauth, worker_target=_slow_progress_worker)

    cfg = _make_schedule_month_config(month="2028-05", staff1_name="待刪除員工", mon_a_target=2)
    clinic_raw, leave_raw = split_configuration(cfg)
    transport = httpx.ASGITransport(app=app)

    async with app.router.lifespan_context(app):
        async with (
            httpx.AsyncClient(transport=transport, base_url="http://test", headers={"Origin": "http://test"}) as ca,
            httpx.AsyncClient(transport=transport, base_url="http://test", headers={"Origin": "http://test"}) as cb,
        ):
            # Unauthenticated delete -> 401
            assert (await ca.delete("/api/auth/account")).status_code == 401

            # Login A and B
            await _login_client(ca, fake_oauth, "del-a", GoogleUserInfo(sub="sub-del-a", email="del-a@clinic.tw", name="A"))
            await _login_client(cb, fake_oauth, "del-b", GoogleUserInfo(sub="sub-del-b", email="del-b@clinic.tw", name="B"))
            me_a = (await ca.get("/api/auth/me")).json()["data"]["user"]
            me_b = (await cb.get("/api/auth/me")).json()["data"]["user"]
            ws_a, uid_a = me_a["workspaceId"], me_a["userId"]
            ws_b = me_b["workspaceId"]

            repo = Repository(db_path)
            # LOCAL workspace must never be deletable
            with pytest.raises(Conflict) as local_err:
                repo.delete_account_workspace(uid_a, LOCAL_WORKSPACE)
            assert local_err.value.code == "CANNOT_DELETE_LOCAL_WORKSPACE"

            # Populate ALL 13 tables for Account A, plus Account B & LOCAL rows (distinct staff UUIDs per workspace)
            import json as _json

            def _remap_staff_ids(obj):
                raw_text = _json.dumps(obj)
                for s in cfg["staff"]:
                    raw_text = raw_text.replace(s["staffId"], str(uuid4()))
                return _json.loads(raw_text)

            cfg_b = _remap_staff_ids(cfg)
            clinic_raw_b, _ = split_configuration(cfg_b)
            clinic_raw_local, _ = split_configuration(_remap_staff_ids(cfg))

            assert (await ca.put("/api/clinic-settings", json={"clinicSettings": clinic_raw})).status_code == 200
            assert (await ca.put("/api/monthly-leaves", json={"monthlyLeave": leave_raw})).status_code == 200
            assert (await cb.put("/api/clinic-settings", json={"clinicSettings": clinic_raw_b})).status_code == 200
            _, run_a_done = _publish_solved_run(repo, ws_a, cfg, seed=1)
            rep_a = app.state.report_service.ensure_report_for_run(ws_a, run_a_done["runId"])
            repo.create_delivery(ws_a, report_id=rep_a["reportId"], recipient="x@clinic.tw", key="deliv-a-1")
            _, run_b_done = _publish_solved_run(repo, ws_b, cfg_b, seed=2)
            app.state.report_service.ensure_report_for_run(ws_b, run_b_done["runId"])
            # Seed LOCAL row
            from scheduling.contracts import ClinicSettingsPayload

            assert (
                repo.upsert_clinic_settings(LOCAL_WORKSPACE, ClinicSettingsPayload.model_validate(clinic_raw_local))[
                    "clinicSettings"
                ]["mode"]
                == "COMFORT"
            )

            # Enqueue an active slow run (30s) for Account A and assert RUNNING with a live worker PID
            run_live_resp = await ca.post(
                "/api/runs",
                headers={"Idempotency-Key": "run-live-a"},
                json={"month": "2028-05"},
            )
            assert run_live_resp.status_code == 202
            run_live_id = run_live_resp.json()["data"]["runId"]
            worker_pid = None
            deadline = time.monotonic() + 10.0
            while time.monotonic() < deadline:
                cur = repo.get_run(ws_a, run_live_id)
                with app.state.executor._active_lock:
                    proc = app.state.executor._active_process
                    active_id = app.state.executor._active_run_id
                    if proc is not None and active_id == run_live_id and proc.pid:
                        worker_pid = proc.pid
                if cur and cur["jobState"] == "RUNNING" and worker_pid is not None:
                    break
                time.sleep(0.05)
            cur = repo.get_run(ws_a, run_live_id)
            assert cur is not None and cur["jobState"] == "RUNNING"
            assert worker_pid is not None

            old_token_a = ca.cookies.get(SESSION_COOKIE_NAME)
            del_started = time.monotonic()
            del_resp = await ca.delete("/api/auth/account")
            assert del_resp.status_code == 200
            assert del_resp.json()["data"] == {"deleted": True}
            del_cookie = del_resp.headers.get("set-cookie", "").lower()
            assert SESSION_COOKIE_NAME in del_cookie and "httponly" in del_cookie and "samesite=lax" in del_cookie

            # Real worker PID must be killed within 2s of DELETE /api/auth/account
            pid_alive = True
            kill_deadline = del_started + 2.0
            while time.monotonic() < kill_deadline:
                try:
                    os.kill(worker_pid, 0)
                except ProcessLookupError:
                    pid_alive = False
                    break
                with app.state.executor._active_lock:
                    proc = app.state.executor._active_process
                    active_id = app.state.executor._active_run_id
                if (proc is None or active_id != run_live_id or not proc.is_alive()):
                    pid_alive = False
                    break
                time.sleep(0.05)
            assert not pid_alive, f"Worker PID {worker_pid} still alive >2s after account deletion"

            # Verify ZERO rows remain for Account A across ALL 13 tables
            with repo.connect() as db:
                for table in (
                    "deliveries",
                    "reports",
                    "run_results",
                    "runs",
                    "monthly_leaves",
                    "clinic_settings",
                    "configuration_heads",
                    "configuration_versions",
                    "staff_registry",
                    "idempotency_requests",
                    "auth_sessions",
                ):
                    assert db.execute(f"SELECT count(*) FROM {table} WHERE workspace_id=?", (ws_a,)).fetchone()[0] == 0
                assert db.execute("SELECT count(*) FROM users WHERE id=? OR workspace_id=?", (uid_a, ws_a)).fetchone()[0] == 0
                assert db.execute("SELECT count(*) FROM workspaces WHERE id=?", (ws_a,)).fetchone()[0] == 0

                # Account B & LOCAL remain completely untouched
                assert db.execute("SELECT count(*) FROM workspaces WHERE id=?", (ws_b,)).fetchone()[0] == 1
                assert db.execute("SELECT count(*) FROM runs WHERE workspace_id=?", (ws_b,)).fetchone()[0] == 1
                assert db.execute("SELECT count(*) FROM clinic_settings WHERE workspace_id=?", (LOCAL_WORKSPACE,)).fetchone()[0] == 1

            # Old cookie is immediately rejected with 401
            async with httpx.AsyncClient(
                transport=transport,
                base_url="http://test",
                cookies={SESSION_COOKIE_NAME: old_token_a},
                headers={"Origin": "http://test"},
            ) as stale:
                assert (await stale.get("/api/clinic-settings")).status_code == 401

            # Re-logging in with the exact same Google sub starts as a brand-new blank account
            await _login_client(ca, fake_oauth, "del-a-relogin", GoogleUserInfo(sub="sub-del-a", email="del-a@clinic.tw", name="A"))
            me_a2 = (await ca.get("/api/auth/me")).json()["data"]["user"]
            assert me_a2["workspaceId"] != ws_a
            assert me_a2["userId"] != uid_a
            assert (await ca.get("/api/clinic-settings")).json()["data"]["exists"] is False
            assert (await ca.get("/api/runs?month=2028-05")).json()["data"]["items"] == []


def test_delivery_service_cancel_workspace_deliveries_prevents_send(tmp_path):
    import threading

    from scheduling.delivery_service import DeliveryService
    from tests.test_browse_version_schedules import _make_schedule_month_config
    from tests.test_render_version_reports import _publish_solved_run

    class BlockingSender:
        def __init__(self):
            self.is_configured = True
            self.from_address = "noreply@clinic.tw"
            self.entered = threading.Event()
            self.release = threading.Event()
            self.sent_count = 0

        def send(self, msg):
            self.sent_count += 1

    db_path = tmp_path / "deliv_cancel.sqlite3"
    repo = Repository(db_path)
    scope = repo.workspace()
    cfg = _make_schedule_month_config(month="2028-09", staff1_name="取消寄送測試", mon_a_target=2)
    _, run = _publish_solved_run(repo, scope, cfg, seed=3)
    from scheduling.report_service import ReportService

    rep_svc = ReportService(repo)
    rep = rep_svc.ensure_report_for_run(scope, run["runId"])

    sender = BlockingSender()
    svc = DeliveryService(repo, mail_sender=sender, max_workers=1)
    svc.start()
    try:
        # Hold the single worker thread with a gate so our delivery sits queued in the executor.
        gate = threading.Event()
        entered = threading.Event()

        def blocker():
            entered.set()
            gate.wait(timeout=5.0)

        svc._executor.submit(blocker)
        assert entered.wait(timeout=2.0)

        svc.create_and_dispatch(scope, rep["reportId"], recipient="mgr@clinic.tw", idempotency_key="cancel-q-1")
        cancelled = svc.cancel_workspace_deliveries(scope)
        assert cancelled == 1
        gate.set()
    finally:
        svc.stop()
    assert sender.sent_count == 0

    # Also test second cancellation check inside _execute_delivery immediately before SMTP send
    entered2 = threading.Event()
    proceed2 = threading.Event()
    orig_get_report = repo.get_report

    def intercepting_get_report(sc, rid, include_html=False):
        out = orig_get_report(sc, rid, include_html=include_html)
        if sc == scope and str(rid) == str(rep["reportId"]) and not entered2.is_set():
            entered2.set()
            proceed2.wait(timeout=5.0)
        return out

    repo.get_report = intercepting_get_report
    svc2 = DeliveryService(repo, mail_sender=sender, max_workers=1)
    svc2.start()
    try:
        deliv2 = repo.create_delivery(scope, report_id=rep["reportId"], recipient="mgr2@clinic.tw", key="cancel-q-2")
        fut = svc2._executor.submit(svc2._execute_delivery, scope, deliv2["deliveryId"], rep["reportId"], "mgr2@clinic.tw")
        with svc2._lock:
            svc2._futures_by_scope.setdefault(scope, {})[deliv2["deliveryId"]] = fut
        assert entered2.wait(timeout=3.0)
        svc2.cancel_workspace_deliveries(scope)
        proceed2.set()
        fut.result(timeout=5.0)
    finally:
        repo.get_report = orig_get_report
        svc2.stop()
    assert sender.sent_count == 0


def _one_progress_then_sleep(payload, event_queue):
    import time

    event_queue.put({"type": "progress", "progress": {"phase": "NORMAL", "step": 1}})
    time.sleep(30.0)


def test_runner_stops_on_update_run_progress_false(tmp_path):
    from scheduling.runner import RunExecutor
    from tests.test_browse_version_schedules import _make_schedule_month_config

    class DeletingRepo:
        def recover_runs_on_startup(self):
            return {"interruptedRunIds": [], "queuedRuns": []}

        def claim_next_queued_run(self):
            return None

        def update_run_progress(self, scope, run_id, *, progress):
            return False

        def transition_run_state(self, *args, **kwargs):
            raise AssertionError("deleted run must not transition state")

    cfg = _make_schedule_month_config(month="2028-10", staff1_name="進度中止測試", mon_a_target=2)
    executor = RunExecutor(DeletingRepo(), worker_target=_one_progress_then_sleep, poll_interval=0.02)
    import time

    t0 = time.monotonic()
    executor._execute_claimed_run(
        executor.repository,
        None,
        "ws-deleted",
        {"runId": str(uuid4()), "inputSnapshot": {"configuration": cfg}, "seed": 1, "budgetMs": 5000},
    )
    assert time.monotonic() - t0 < 3.0


def test_oauth_txn_hardening_email_verified_session_rotation_and_save_after_delete(tmp_path):
    import json as _json
    from unittest.mock import patch

    from scheduling.auth import HttpGoogleOAuthClient, _open_oauth_txn
    from scheduling.contracts import Configuration
    from scheduling.repository import NotFound
    from tests.test_browse_version_schedules import _make_schedule_month_config

    # 1. _open_oauth_txn rejects oversized or non-Base64URL tokens
    secret = b"secret-bytes-1234567890"
    assert _open_oauth_txn("a" * 2049, secret) is None
    assert _open_oauth_txn("abc+def/===", secret) is None

    # 2. HttpGoogleOAuthClient rejects unverified emails and hides raw exceptions
    client = HttpGoogleOAuthClient(client_id="cid", client_secret="sec", redirect_uri="https://app.clinic.tw/cb")

    class _FakeResp:
        def __init__(self, body: dict):
            self._raw = _json.dumps(body).encode("utf-8")

        def read(self):
            return self._raw

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    with patch(
        "scheduling.auth.urlopen",
        side_effect=[
            _FakeResp({"access_token": "tok"}),
            _FakeResp({"sub": "123", "email": "unverified@clinic.tw", "email_verified": False}),
        ],
    ):
        with pytest.raises(OAuthError) as unv:
            client.exchange_code(code="c", code_verifier="v", redirect_uri="https://app.clinic.tw/cb")
        assert unv.value.code == "OAUTH_EMAIL_NOT_VERIFIED"

    with patch("scheduling.auth.urlopen", side_effect=TimeoutError("internal-host-10.0.0.9")):
        with pytest.raises(OAuthError) as net_err:
            client.exchange_code(code="c", code_verifier="v", redirect_uri="https://app.clinic.tw/cb")
        assert "10.0.0.9" not in net_err.value.message

    # 3. Re-login revokes previous session token
    repo = Repository(tmp_path / "rotate.sqlite3")
    fake = FakeGoogleOAuthClient(
        {
            "c1": GoogleUserInfo(sub="sub-rot", email="rot@clinic.tw", name="Rot"),
            "c2": GoogleUserInfo(sub="sub-rot", email="rot@clinic.tw", name="Rot"),
        },
        default_code="c1",
    )
    auth = AuthService(repo, oauth_client=fake, session_secret="rotate-secret-0123456789")
    _, st1, txn1 = auth.begin_login(redirect_uri="http://t/cb", return_to="/settings")
    _, tok1, _ = auth.complete_login(state=st1, code="c1", txn_cookie=txn1)
    assert auth.resolve_session(tok1) is not None
    fake.default_code = "c2"
    _, st2, txn2 = auth.begin_login(redirect_uri="http://t/cb", return_to="/settings")
    _, tok2, _ = auth.complete_login(state=st2, code="c2", txn_cookie=txn2, revoke_token=tok1)
    assert auth.resolve_session(tok1) is None
    assert auth.resolve_session(tok2) is not None

    # 4. Repository.save() against a deleted workspace raises NotFound (not unhandled IntegrityError)
    cfg = _make_schedule_month_config(month="2028-11", staff1_name="不存在工作空間", mon_a_target=2)
    with pytest.raises(NotFound):
        repo.save(str(uuid4()), Configuration.model_validate(cfg), None, "k-missing-ws")


@pytest.mark.anyio
async def test_lifespan_recovers_deliveries_even_when_email_disabled(tmp_path):
    from tests.test_browse_version_schedules import _make_schedule_month_config
    from tests.test_render_version_reports import _publish_solved_run

    db_path = tmp_path / "recover_disabled.sqlite3"
    repo = Repository(db_path)
    scope = repo.workspace()
    cfg = _make_schedule_month_config(month="2028-12", staff1_name="重啟恢復", mon_a_target=2)
    _, run = _publish_solved_run(repo, scope, cfg, seed=5)
    from scheduling.report_service import ReportService

    rep = ReportService(repo).ensure_report_for_run(scope, run["runId"])
    deliv = repo.create_delivery(scope, report_id=rep["reportId"], recipient="x@clinic.tw", key="stale-q")
    assert deliv["state"] == "QUEUED"

    app = create_app(db_path, start_executor=False, email_delivery_enabled=False)
    async with app.router.lifespan_context(app):
        after = repo.get_delivery(scope, deliv["deliveryId"])
        assert after is not None and after["state"] == "FAILED"

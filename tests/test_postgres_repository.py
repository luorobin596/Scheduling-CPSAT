"""PostgreSQL repository contract, Canonical SHA-256 parity, retry boundary, 503 mapping, and event-driven RunExecutor tests."""

from __future__ import annotations

from copy import deepcopy
from datetime import UTC, datetime, timedelta
import os
import time
from unittest.mock import MagicMock
from uuid import uuid4

import httpx
import psycopg
from psycopg_pool import PoolTimeout
import pytest
from fastapi.testclient import TestClient

from scheduling.api import create_app
from scheduling.auth import AuthService, FakeGoogleOAuthClient, GoogleUserInfo, hash_session_token
from scheduling.config import load_config
from scheduling.contracts import ClinicSettingsPayload, Configuration, MonthlyLeavePayload, split_configuration
from scheduling.pg_repository import PostgresRepository, _conn_kwargs_for_url
from scheduling.report_service import ReportService
from scheduling.repository import Conflict, LOCAL_WORKSPACE, NotFound, Repository, create_repository, encoded
from scheduling.runner import RunExecutor
from tests.test_browse_version_schedules import _make_schedule_month_config
from tests.test_render_version_reports import _publish_solved_run

TEST_DATABASE_URL = (os.environ.get("TEST_DATABASE_URL") or "").strip()


def _require_pg_url() -> str:
    if not TEST_DATABASE_URL:
        pytest.skip("TEST_DATABASE_URL not set; skipping live PostgreSQL contract tests")
    return TEST_DATABASE_URL


def _reset_pg_tables(url: str) -> None:
    kwargs = _conn_kwargs_for_url(url)
    with psycopg.connect(url, autocommit=True, **kwargs) as conn:
        conn.execute(
            """DROP TABLE IF EXISTS
                deliveries, reports, run_results, runs,
                monthly_leaves, clinic_settings,
                configuration_heads, configuration_versions,
                staff_registry, idempotency_requests,
                auth_sessions, users, workspaces, schema_migrations
            CASCADE"""
        )


# ---------------------------------------------------------------------------
# Unit tests (always run without requiring external PostgreSQL)
# ---------------------------------------------------------------------------


def test_create_repository_factory_and_sslmode_defaults(tmp_path, monkeypatch):
    sqlite_path = tmp_path / "local.sqlite3"
    repo = create_repository(sqlite_path)
    assert isinstance(repo, Repository)
    assert sqlite_path.exists()

    # SSL mode defaults to require unless explicitly specified in URL
    assert _conn_kwargs_for_url("postgresql://user:pass@ep-cool.neon.tech/neondb")["sslmode"] == "require"
    assert "sslmode" not in _conn_kwargs_for_url("postgresql://u:p@localhost:5432/db?sslmode=disable")
    assert _conn_kwargs_for_url("postgresql://user:pass@ep-cool.neon.tech/neondb")["prepare_threshold"] is None
    assert _conn_kwargs_for_url("postgresql://user:pass@ep-cool.neon.tech/neondb")["connect_timeout"] == 10

    # create_repository delegates to PostgresRepository when given postgresql:// URL
    captured: list[tuple[str, str | None]] = []

    class _StubPgRepo:
        def __init__(self, url: str, *, direct_url: str | None = None):
            captured.append((url, direct_url))

    monkeypatch.setattr("scheduling.pg_repository.PostgresRepository", _StubPgRepo)
    res = create_repository(
        database_url="postgresql://pooled/db",
        database_url_direct="postgresql://direct/db",
    )
    assert isinstance(res, _StubPgRepo)
    assert captured == [("postgresql://pooled/db", "postgresql://direct/db")]


def test_pg_cold_start_retry_boundary_never_retries_after_commit():
    """Cold-start retry recovers connection/pre-mutation errors but NEVER retries once write transaction runs."""
    repo = object.__new__(PostgresRepository)
    repo._backoff_schedule = (0.0, 0.0)

    # 1. Read recovers after 2 transient OperationalErrors during cold start
    read_attempts = 0
    fake_pool = MagicMock()

    class _GoodConn:
        def transaction(self):
            class _Tx:
                def __enter__(self_inner):
                    return self_inner

                def __exit__(self_inner, *args):
                    return False

            return _Tx()

        def execute(self, sql, params=None):
            return MagicMock()

        def rollback(self):
            return None

    class _FlakyPoolCtx:
        def __init__(self, fail_times: int):
            self.fail_times = fail_times
            self.calls = 0

        def __call__(self):
            self.calls += 1
            if self.calls <= self.fail_times:
                raise psycopg.OperationalError("cold start waking up")
            ctx = MagicMock()
            ctx.__enter__.return_value = _GoodConn()
            ctx.__exit__.return_value = False
            return ctx

    flaky_read = _FlakyPoolCtx(fail_times=2)
    fake_pool.connection.side_effect = flaky_read
    repo._pool = fake_pool

    def _read_fn(conn):
        nonlocal read_attempts
        read_attempts += 1
        return "ok-after-wake"

    assert repo._run_read(_read_fn) == "ok-after-wake"
    assert flaky_read.calls == 3
    assert read_attempts == 1

    # 2. Write retries pre-mutation SELECT 1 wake-up, then runs fn once
    wake_calls = 0

    class _WakeOnceConn(_GoodConn):
        def execute(self, sql, params=None):
            nonlocal wake_calls
            wake_calls += 1
            if wake_calls == 1:
                raise psycopg.OperationalError("stale pooled socket before BEGIN")
            return MagicMock()

    def _make_wake_ctx():
        ctx = MagicMock()
        ctx.__enter__.return_value = _WakeOnceConn()
        ctx.__exit__.return_value = False
        return ctx

    fake_pool.connection.side_effect = _make_wake_ctx
    write_fn_calls = 0

    def _write_ok(conn):
        nonlocal write_fn_calls
        write_fn_calls += 1
        return "committed"

    assert repo._run_write(_write_ok) == "committed"
    assert wake_calls == 2
    assert write_fn_calls == 1

    # 3. Write MUST NOT retry when COMMIT fails with OperationalError (prevents duplicate non-idempotent commit)
    commit_fn_calls = 0

    class _FailOnCommitConn(_GoodConn):
        def execute(self, sql, params=None):
            return MagicMock()

        def transaction(self):
            class _FailCommitTx:
                def __enter__(self_inner):
                    return self_inner

                def __exit__(self_inner, exc_type, exc, tb):
                    if exc_type is None:
                        raise psycopg.OperationalError("connection dropped during COMMIT")
                    return False

            return _FailCommitTx()

    def _make_fail_commit_ctx():
        ctx = MagicMock()
        ctx.__enter__.return_value = _FailOnCommitConn()
        ctx.__exit__.return_value = False
        return ctx

    fake_pool.connection.side_effect = _make_fail_commit_ctx

    def _write_once(conn):
        nonlocal commit_fn_calls
        commit_fn_calls += 1
        return "should-not-retry"

    with pytest.raises(psycopg.OperationalError, match="COMMIT"):
        repo._run_write(_write_once)
    assert commit_fn_calls == 1


def test_api_psycopg_transient_and_pool_timeout_return_503_database_busy(tmp_path):
    app = create_app(tmp_path / "err503.sqlite3", start_executor=False)

    @app.get("/_test/pg-op-err")
    def _pg_op_err():
        raise psycopg.OperationalError("connection to postgres://secret:pw@neon.tech failed")

    @app.get("/_test/pg-pool-timeout")
    def _pg_pool_timeout():
        raise PoolTimeout("couldn't get a connection after 30.00 sec")

    app.router.routes.insert(0, app.router.routes.pop())
    app.router.routes.insert(0, app.router.routes.pop())

    with TestClient(app, raise_server_exceptions=False) as client:
        for path in ("/_test/pg-op-err", "/_test/pg-pool-timeout"):
            r = client.get(path)
            assert r.status_code == 503
            assert r.headers.get("retry-after") == "2"
            body = r.json()["error"]
            assert body["code"] == "DATABASE_BUSY"
            assert "secret:pw" not in r.text
            assert "neon.tech" not in r.text


def _short_publish_worker(payload, event_queue):
    import time

    from scheduling.worker import solve_run_worker

    # Sleep briefly so stop(drain_timeout=...) arrives while this worker is actively running.
    time.sleep(0.35)
    solve_run_worker(payload, event_queue)


def _hang_worker(payload, event_queue):
    import time

    time.sleep(30.0)


def test_runner_idle_zero_db_queries_and_graceful_drain_stop(tmp_path):
    """API-REQ-015: Pure event-driven RunExecutor performs 0 DB queries while idle and drains active solve on stop()."""
    db_path = tmp_path / "idle_drain.sqlite3"
    repo = Repository(db_path)

    claim_calls = 0
    orig_claim = repo.claim_next_queued_run

    def counting_claim():
        nonlocal claim_calls
        claim_calls += 1
        return orig_claim()

    repo.claim_next_queued_run = counting_claim  # type: ignore[method-assign]

    # 1. Idle period MUST execute zero periodic DB queries after initial empty startup check
    executor_idle = RunExecutor(repo, worker_target=_short_publish_worker, poll_interval=0.02)
    executor_idle.start()
    try:
        # Allow initial startup claim check to settle into _wake_event.wait()
        time.sleep(0.1)
        baseline_calls = claim_calls
        assert baseline_calls == 1
        # Wait 0.45s (would have caused ~22 polls under old 20ms/50ms polling) -> must remain 0 new queries!
        time.sleep(0.45)
        assert claim_calls == baseline_calls
    finally:
        t0 = time.monotonic()
        executor_idle.stop(drain_timeout=65.0)
        # Idle stop must return immediately (not wait 65s)
        assert time.monotonic() - t0 < 1.0

    # 2. Graceful drain waits for in-flight solve to finish & publish, and does NOT claim a second queued run
    scope = repo.workspace()
    cfg = _make_schedule_month_config(month="2029-03", staff1_name="優雅停機測試", mon_a_target=2)
    saved = repo.save(scope, Configuration.model_validate(cfg), None, "drain-cfg-1")
    run1 = repo.create_run(scope, configuration_id=saved["configurationId"], key="drain-run-1", seed=1, budget_ms=10_000)
    run2 = repo.create_run(scope, configuration_id=saved["configurationId"], key="drain-run-2", seed=2, budget_ms=10_000)

    executor_drain = RunExecutor(repo, worker_target=_short_publish_worker, poll_interval=0.02)
    executor_drain.start()
    try:
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            cur = repo.get_run(scope, run1["runId"])
            if cur and cur["jobState"] == "RUNNING":
                break
            time.sleep(0.02)
        assert repo.get_run(scope, run1["runId"])["jobState"] == "RUNNING"

        # Request graceful stop while run1 is actively solving: run1 completes & publishes, run2 stays QUEUED!
        executor_drain.stop(drain_timeout=15.0)
    finally:
        executor_drain.stop(drain_timeout=1.0)

    after1 = repo.get_run(scope, run1["runId"])
    after2 = repo.get_run(scope, run2["runId"])
    assert after1 is not None and after1["jobState"] == "COMPLETED" and after1["hasFinalSolution"] is True
    assert after2 is not None and after2["jobState"] == "QUEUED"

    # 3. When an active worker exceeds drain_timeout, stop() force-terminates it promptly
    db_path2 = tmp_path / "drain_timeout.sqlite3"
    repo2 = Repository(db_path2)
    scope2 = repo2.workspace()
    saved2 = repo2.save(scope2, Configuration.model_validate(cfg), None, "hang-cfg")
    run_hang = repo2.create_run(scope2, configuration_id=saved2["configurationId"], key="hang-run", seed=1, budget_ms=30_000)
    executor_hang = RunExecutor(repo2, worker_target=_hang_worker, poll_interval=0.02)
    executor_hang.start()
    try:
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            cur = repo2.get_run(scope2, run_hang["runId"])
            if cur and cur["jobState"] == "RUNNING":
                break
            time.sleep(0.02)
        t_stop = time.monotonic()
        executor_hang.stop(drain_timeout=0.3)
        assert time.monotonic() - t_stop < 4.0
    finally:
        executor_hang.stop(drain_timeout=0.2)


# ---------------------------------------------------------------------------
# Live PostgreSQL contract & Canonical SHA-256 bit-for-bit parity tests
# ---------------------------------------------------------------------------


def test_postgres_full_contract_and_canonical_sha256_parity(tmp_path):
    url = _require_pg_url()
    _reset_pg_tables(url)

    pg_repo = PostgresRepository(url, direct_url=url)
    sqlite_path = tmp_path / "parity.sqlite3"
    sqlite_repo = Repository(sqlite_path)

    try:
        # 1. Ping & idempotent migration re-run
        assert pg_repo.ping() is True
        pg_repo._apply_migrations()

        # 2. Auth contract parity: upsert user, resolve session, revoke & rotate
        auth_pg = AuthService(pg_repo, oauth_client=FakeGoogleOAuthClient(), session_secret="pg-secret-0123456789")
        u_a, tok_a = auth_pg._upsert_user_and_create_session(
            GoogleUserInfo(sub="pg-sub-a", email="a@clinic.tw", name="診所甲")
        )
        u_b, tok_b = auth_pg._upsert_user_and_create_session(
            GoogleUserInfo(sub="pg-sub-b", email="b@clinic.tw", name="診所乙")
        )
        ws_a, uid_a = u_a["workspaceId"], u_a["userId"]
        ws_b = u_b["workspaceId"]
        assert auth_pg.resolve_session(tok_a)["workspaceId"] == ws_a
        assert auth_pg.resolve_session(tok_b)["workspaceId"] == ws_b

        # Re-login rotates old token
        _, tok_a2 = auth_pg._upsert_user_and_create_session(
            GoogleUserInfo(sub="pg-sub-a", email="a@clinic.tw", name="診所甲新名"),
            revoke_token=tok_a,
        )
        assert auth_pg.resolve_session(tok_a) is None
        assert auth_pg.resolve_session(tok_a2)["name"] == "診所甲新名"

        # 3. Canonical SHA-256 bit-for-bit parity between SQLite and PostgreSQL
        cfg_raw = _make_schedule_month_config(month="2029-05", staff1_name="等價驗證員", mon_a_target=2)
        clinic_raw, leave_raw = split_configuration(cfg_raw)

        # Split storage upsert & overwrite
        pg_clinic = pg_repo.upsert_clinic_settings(ws_a, ClinicSettingsPayload.model_validate(clinic_raw))
        sq_clinic = sqlite_repo.upsert_clinic_settings(
            sqlite_repo.workspace(), ClinicSettingsPayload.model_validate(deepcopy(clinic_raw))
        )
        assert pg_clinic["contentHash"] == sq_clinic["contentHash"]
        assert encoded(pg_clinic["clinicSettings"]) == encoded(sq_clinic["clinicSettings"])

        pg_leave = pg_repo.upsert_monthly_leave(ws_a, MonthlyLeavePayload.model_validate(leave_raw))
        sq_leave = sqlite_repo.upsert_monthly_leave(
            sqlite_repo.workspace(), MonthlyLeavePayload.model_validate(deepcopy(leave_raw))
        )
        assert pg_leave["contentHash"] == sq_leave["contentHash"]

        # Legacy save + publish solved run on BOTH SQLite and PostgreSQL using identical remapped staff IDs (fresh workspaces)
        import json as _json

        cfg_base = _make_schedule_month_config(month="2029-06", staff1_name="雜湊比對員", mon_a_target=2)
        # Cross-workspace staff UUID reuse must be rejected with STAFF_IDENTITY_CONFLICT
        with pytest.raises(Conflict) as staff_err:
            pg_repo.save(ws_b, Configuration.model_validate(deepcopy(cfg_base)), None, "cross-ws-staff")
        assert staff_err.value.code == "STAFF_IDENTITY_CONFLICT"

        raw_text = _json.dumps(cfg_base)
        for s in cfg_base["staff"]:
            raw_text = raw_text.replace(s["staffId"], str(uuid4()))
        cfg_clean = _json.loads(raw_text)

        sqlite_parity_repo = Repository(tmp_path / "parity2.sqlite3")
        _, pg_pub = _publish_solved_run(pg_repo, ws_b, deepcopy(cfg_clean), seed=42)
        _, sq_pub = _publish_solved_run(sqlite_parity_repo, sqlite_parity_repo.workspace(), deepcopy(cfg_clean), seed=42)

        assert pg_pub["normalHash"] == sq_pub["normalHash"]
        assert pg_pub["finalHash"] == sq_pub["finalHash"]
        assert encoded(pg_pub["normalSnapshot"]) == encoded(sq_pub["normalSnapshot"])
        assert encoded(pg_pub["finalSnapshot"]) == encoded(sq_pub["finalSnapshot"])
        assert pg_pub["createdAt"].endswith("+00:00")

        # 4. Single active run per workspace partial unique index -> ACTIVE_RUN_EXISTS (replay still succeeds)
        run_a1 = pg_repo.create_run_from_split_storage(ws_a, month="2029-05", key="pg-split-1", seed=1)
        run_a1_replay = pg_repo.create_run_from_split_storage(ws_a, month="2029-05", key="pg-split-1", seed=1)
        assert run_a1_replay["runId"] == run_a1["runId"]

        with pytest.raises(Conflict) as active_err:
            pg_repo.create_run_from_split_storage(ws_a, month="2029-05", key="pg-split-2", seed=2)
        assert active_err.value.code == "ACTIVE_RUN_EXISTS"

        # 5. Claim, progress, startup recovery
        claimed = pg_repo.claim_next_queued_run()
        assert claimed is not None and claimed[0] == ws_a and claimed[1]["runId"] == run_a1["runId"]
        assert pg_repo.update_run_progress(ws_a, run_a1["runId"], progress={"phase": "NORMAL", "step": 7}) is True
        rec_runs = pg_repo.recover_runs_on_startup()
        assert run_a1["runId"] in rec_runs["interruptedRunIds"]
        assert pg_repo.get_run(ws_a, run_a1["runId"])["jobState"] == "INTERRUPTED"

        # 6. Reports & deliveries monotonic seq ordering + startup recovery
        pg_rep_svc = ReportService(pg_repo)
        sq_rep_svc = ReportService(sqlite_parity_repo)
        pg_rep = pg_rep_svc.ensure_report_for_run(ws_b, pg_pub["runId"])
        sq_rep = sq_rep_svc.ensure_report_for_run(sqlite_parity_repo.workspace(), sq_pub["runId"])
        assert pg_rep["htmlState"] == "READY"
        assert pg_rep["data"]["hoursSummary"] == sq_rep["data"]["hoursSummary"]
        assert pg_rep["data"]["weeklyTargets"] == sq_rep["data"]["weeklyTargets"]

        d1 = pg_repo.create_delivery(ws_b, report_id=pg_rep["reportId"], recipient="one@clinic.tw", key="d-1")
        d2 = pg_repo.create_delivery(ws_b, report_id=pg_rep["reportId"], recipient="two@clinic.tw", key="d-2")
        d3 = pg_repo.create_delivery(ws_b, report_id=pg_rep["reportId"], recipient="three@clinic.tw", key="d-3")
        listed = pg_repo.list_deliveries(ws_b, pg_rep["reportId"])
        assert [item["deliveryId"] for item in listed] == [d1["deliveryId"], d2["deliveryId"], d3["deliveryId"]]

        # Idempotency conflict check
        with pytest.raises(Conflict) as idem_err:
            pg_repo.create_delivery(ws_b, report_id=pg_rep["reportId"], recipient="other@clinic.tw", key="d-1")
        assert idem_err.value.code == "IDEMPOTENCY_CONFLICT"

        # Transition delivery & startup recovery
        pg_repo.transition_delivery_state(ws_b, d1["deliveryId"], expected_states=("QUEUED",), new_state="SENDING")
        rec_deliv = pg_repo.recover_deliveries_on_startup()
        assert d1["deliveryId"] in rec_deliv["unknownDeliveryIds"]
        assert d2["deliveryId"] in rec_deliv["failedDeliveryIds"]

        # 7. Account hard deletion removes ALL rows for ws_a and leaves ws_b & LOCAL untouched
        with pytest.raises(Conflict) as local_del:
            pg_repo.delete_account_workspace(uid_a, LOCAL_WORKSPACE)
        assert local_del.value.code == "CANNOT_DELETE_LOCAL_WORKSPACE"

        pg_repo.delete_account_workspace(uid_a, ws_a)
        assert auth_pg.resolve_session(tok_a2) is None
        assert pg_repo.get_clinic_settings(ws_a) is None
        assert pg_repo.get_run(ws_a, run_a1["runId"]) is None
        # ws_b untouched
        assert pg_repo.get_run(ws_b, pg_pub["runId"]) is not None
        assert pg_repo.get_report(ws_b, pg_rep["reportId"]) is not None
    finally:
        pg_repo.close()


@pytest.mark.anyio
async def test_postgres_api_restart_persistence_and_zero_sqlite_file(tmp_path):
    url = _require_pg_url()
    _reset_pg_tables(url)

    data_dir = tmp_path / "should_stay_empty"
    cfg = load_config(
        {
            "SCHEDULING_DATA_DIR": str(data_dir),
            "DATABASE_URL": url,
            "DATABASE_URL_DIRECT": url,
        }
    )
    fake_oauth = FakeGoogleOAuthClient(
        {"code-pg": GoogleUserInfo(sub="pg-api-sub", email="pg@clinic.tw", name="PG診所")},
        default_code="code-pg",
    )
    app1 = create_app(start_executor=True, oauth_client=fake_oauth, config=cfg)
    raw_cfg = _make_schedule_month_config(month="2029-07", staff1_name="雲端測試員", mon_a_target=2)
    clinic_raw, leave_raw = split_configuration(raw_cfg)

    async with app1.router.lifespan_context(app1):
        transport1 = httpx.ASGITransport(app=app1)
        async with httpx.AsyncClient(transport=transport1, base_url="http://test", headers={"Origin": "http://test"}) as c1:
            assert (await c1.get("/healthz")).status_code == 200
            r_ready = await c1.get("/readyz?deep=1")
            assert r_ready.status_code == 200
            assert r_ready.json()["checks"] == {"executor": "ok", "database": "ok"}

            start = await c1.get("/api/auth/google/login", follow_redirects=False)
            cb = await c1.get(start.headers["location"], follow_redirects=False)
            assert cb.status_code == 302
            assert (await c1.put("/api/clinic-settings", json={"clinicSettings": clinic_raw})).status_code == 200
            assert (await c1.put("/api/monthly-leaves", json={"monthlyLeave": leave_raw})).status_code == 200
            run_resp = await c1.post("/api/runs", headers={"Idempotency-Key": "pg-api-run"}, json={"month": "2029-07"})
            assert run_resp.status_code == 202
            run_id = run_resp.json()["data"]["runId"]

            deadline = time.monotonic() + 20.0
            while time.monotonic() < deadline:
                rv = (await c1.get(f"/api/runs/{run_id}")).json()["data"]
                if rv["jobState"] == "COMPLETED":
                    break
                time.sleep(0.05)
            assert rv["jobState"] == "COMPLETED" and rv["hasFinalSolution"] is True
            session_cookie = c1.cookies.get("scheduling_session")

    # Zero SQLite file created!
    assert not (data_dir / "scheduling.sqlite3").exists()

    # Restart with a brand-new app instance pointing to the same Postgres DB -> full data persists!
    app2 = create_app(start_executor=False, oauth_client=fake_oauth, config=cfg)
    async with app2.router.lifespan_context(app2):
        transport2 = httpx.ASGITransport(app=app2)
        async with httpx.AsyncClient(
            transport=transport2,
            base_url="http://test",
            cookies={"scheduling_session": session_cookie},
            headers={"Origin": "http://test"},
        ) as c2:
            me = (await c2.get("/api/auth/me")).json()["data"]
            assert me["authenticated"] is True
            assert me["user"]["email"] == "pg@clinic.tw"
            saved_clinic = (await c2.get("/api/clinic-settings")).json()["data"]
            assert saved_clinic["exists"] is True
            assert saved_clinic["clinicSettings"]["staff"][0]["name"] == "雲端測試員"
            rv2 = (await c2.get(f"/api/runs/{run_id}")).json()["data"]
            assert rv2["jobState"] == "COMPLETED"
            assert rv2["report"]["htmlState"] == "READY"

"""PostgreSQL repository contract, Canonical SHA-256 parity, retry boundary, 503 mapping, and event-driven RunExecutor tests."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import UTC, datetime, timedelta
import json
import os
from pathlib import Path
import stat
import subprocess
import threading
import time
from unittest.mock import MagicMock
from uuid import uuid4

import httpx
import psycopg
from psycopg_pool import PoolClosed, PoolTimeout
import pytest
from fastapi.testclient import TestClient

from scheduling.api import create_app
from scheduling.auth import AuthService, FakeGoogleOAuthClient, GoogleUserInfo, hash_session_token
from scheduling.config import load_config
from scheduling.contracts import ClinicSettingsPayload, Configuration, MonthlyLeavePayload, split_configuration
from scheduling.pg_repository import (
    PostgresRepository,
    _conn_kwargs_for_url,
    is_retryable_pg_connection_error,
    is_transient_pg_api_error,
)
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
                guest_request_claims, daily_usage_counters, solver_dispatch_state, deliveries, reports, run_results, runs,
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

    # SSL mode defaults to require unless explicitly specified in query (not password/userinfo!)
    neon_kwargs = _conn_kwargs_for_url("postgresql://user:sslmode=disable@ep-cool.neon.tech/neondb")
    assert neon_kwargs["sslmode"] == "require"
    assert neon_kwargs["prepare_threshold"] is None
    assert neon_kwargs["connect_timeout"] == 10
    assert neon_kwargs["keepalives"] == 1
    assert neon_kwargs["keepalives_idle"] == 30
    assert neon_kwargs["keepalives_interval"] == 10
    assert neon_kwargs["keepalives_count"] == 3
    assert neon_kwargs["options"] == "-c timezone=UTC"

    # Case-insensitive query key matching for sslmode & preserving existing options
    assert "sslmode" not in _conn_kwargs_for_url("postgresql://u:p@localhost:5432/db?sslmode=disable")
    assert "sslmode" not in _conn_kwargs_for_url("postgresql://u:p@localhost:5432/db?SSLMODE=verify-full")
    opts_kwargs = _conn_kwargs_for_url(
        "postgresql://u:p@ep-cool.neon.tech/neondb?options=endpoint%3Dep-1"
    )
    assert opts_kwargs["options"] == "endpoint=ep-1 -c timezone=UTC"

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


def _make_pg_error(exc_cls, msg: str, sqlstate: str | None = None):
    err = exc_cls(msg)
    if sqlstate is not None:
        err.sqlstate = sqlstate  # type: ignore[attr-defined]
    return err


def test_pg_cold_start_retry_boundary_never_retries_after_commit():
    """Single-loop retry recovers strictly connection-layer errors before mutation; never PoolTimeout/auth/COMMIT."""
    assert is_retryable_pg_connection_error(_make_pg_error(psycopg.OperationalError, "drop", None)) is True
    assert is_retryable_pg_connection_error(_make_pg_error(psycopg.OperationalError, "reset", "08006")) is True
    assert is_retryable_pg_connection_error(_make_pg_error(psycopg.OperationalError, "starting", "57P03")) is True
    assert is_retryable_pg_connection_error(_make_pg_error(psycopg.OperationalError, "bad pw", "28P01")) is False
    assert is_retryable_pg_connection_error(PoolTimeout("pool full")) is False
    assert is_retryable_pg_connection_error(PoolClosed("pool closed")) is False

    assert is_transient_pg_api_error(PoolTimeout("pool full")) is True
    assert is_transient_pg_api_error(PoolClosed("pool closed")) is True
    assert is_transient_pg_api_error(_make_pg_error(psycopg.OperationalError, "too many", "53300")) is True
    assert is_transient_pg_api_error(_make_pg_error(psycopg.OperationalError, "auth", "28P01")) is False
    assert is_transient_pg_api_error(_make_pg_error(psycopg.ProgrammingError, "syntax", "42601")) is False

    repo = object.__new__(PostgresRepository)
    repo._backoff_schedule = (0.0, 0.0)

    class _GoodConn:
        def __init__(self):
            self.executed: list[str] = []

        def transaction(self):
            class _Tx:
                def __enter__(self_inner):
                    return self_inner

                def __exit__(self_inner, *args):
                    return False

            return _Tx()

        def execute(self, sql, params=None):
            self.executed.append(str(sql))
            return MagicMock()

    # 1. Read recovers after 08006 and 57P03 during cold start and uses single-RTT set_config
    good_read_conn = _GoodConn()
    read_calls = 0
    read_errors = [
        _make_pg_error(psycopg.OperationalError, "conn reset", "08006"),
        _make_pg_error(psycopg.OperationalError, "cannot connect now", "57P03"),
    ]
    fake_pool = MagicMock()

    def _flaky_read_ctx():
        nonlocal read_calls
        read_calls += 1
        if read_calls <= len(read_errors):
            raise read_errors[read_calls - 1]
        ctx = MagicMock()
        ctx.__enter__.return_value = good_read_conn
        ctx.__exit__.return_value = False
        return ctx

    fake_pool.connection.side_effect = _flaky_read_ctx
    repo._pool = fake_pool

    read_fn_calls = 0

    def _read_fn(conn):
        nonlocal read_fn_calls
        read_fn_calls += 1
        return "ok-after-wake"

    assert repo._run_read(_read_fn, repeatable_read=True) == "ok-after-wake"
    assert read_calls == 3
    assert read_fn_calls == 1
    assert any("REPEATABLE READ READ ONLY" in q for q in good_read_conn.executed)
    assert any("set_config('lock_timeout', '5s', true)" in q for q in good_read_conn.executed)
    assert all("SELECT 1" not in q for q in good_read_conn.executed)

    # 2. Write retries pre-mutation set_config connection error (sqlstate=None), then runs fn once
    set_config_calls = 0

    class _WakeOnceConn(_GoodConn):
        def execute(self, sql, params=None):
            nonlocal set_config_calls
            set_config_calls += 1
            if set_config_calls == 1:
                raise _make_pg_error(psycopg.OperationalError, "stale socket before set_config", None)
            return super().execute(sql, params)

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
    assert set_config_calls == 2
    assert write_fn_calls == 1

    # 3. Write MUST NOT retry PoolTimeout, PoolClosed, or permanent auth error (28P01)
    for non_retryable in (
        PoolTimeout("pool exhausted"),
        PoolClosed("pool closed"),
        _make_pg_error(psycopg.OperationalError, "password failed", "28P01"),
    ):
        attempts = 0

        def _fail_once(err=non_retryable):
            nonlocal attempts
            attempts += 1
            raise err

        fake_pool.connection.side_effect = _fail_once
        with pytest.raises(type(non_retryable)):
            repo._run_write(lambda conn: "never")
        assert attempts == 1

    # 4. Write MUST NOT retry once entered_mutation=True (fn body fails with 08006)
    mut_calls = 0

    def _good_ctx():
        ctx = MagicMock()
        ctx.__enter__.return_value = _GoodConn()
        ctx.__exit__.return_value = False
        return ctx

    fake_pool.connection.side_effect = _good_ctx

    def _fail_inside_fn(conn):
        nonlocal mut_calls
        mut_calls += 1
        raise _make_pg_error(psycopg.OperationalError, "dropped mid-tx", "08006")

    with pytest.raises(psycopg.OperationalError, match="mid-tx"):
        repo._run_write(_fail_inside_fn)
    assert mut_calls == 1

    # 5. Write MUST NOT retry when COMMIT fails with OperationalError
    commit_fn_calls = 0

    class _FailOnCommitConn(_GoodConn):
        def transaction(self):
            class _FailCommitTx:
                def __enter__(self_inner):
                    return self_inner

                def __exit__(self_inner, exc_type, exc, tb):
                    if exc_type is None:
                        raise _make_pg_error(psycopg.OperationalError, "connection dropped during COMMIT", "08006")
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
        raise PoolTimeout("couldn't get a connection after 5.00 sec")

    @app.get("/_test/pg-pool-closed")
    def _pg_pool_closed():
        raise PoolClosed("pool is closed")

    @app.get("/_test/pg-auth-err")
    def _pg_auth_err():
        raise _make_pg_error(
            psycopg.OperationalError,
            "password authentication failed for postgres://secret:pw@neon.tech",
            "28P01",
        )

    @app.get("/_test/pg-prog-err")
    def _pg_prog_err():
        raise _make_pg_error(psycopg.ProgrammingError, "column secret_col does not exist", "42703")

    for _ in range(5):
        app.router.routes.insert(0, app.router.routes.pop())

    with TestClient(app, raise_server_exceptions=False) as client:
        for path in ("/_test/pg-op-err", "/_test/pg-pool-timeout", "/_test/pg-pool-closed"):
            r = client.get(path)
            assert r.status_code == 503
            assert r.headers.get("retry-after") == "2"
            assert r.headers.get("cache-control") == "no-store"
            body = r.json()["error"]
            assert body["code"] == "DATABASE_BUSY"
            assert "secret:pw" not in r.text
            assert "neon.tech" not in r.text

        for path in ("/_test/pg-auth-err", "/_test/pg-prog-err"):
            r = client.get(path)
            assert r.status_code == 500
            assert r.headers.get("cache-control") == "no-store"
            assert r.json()["error"]["code"] == "INTERNAL_ERROR"
            assert "secret:pw" not in r.text
            assert "secret_col" not in r.text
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

    scope_b = str(uuid4())
    with repo.connect() as db:
        db.execute("INSERT INTO workspaces VALUES (?, 'ACCOUNT', ?)", (scope_b, datetime.now(UTC).isoformat()))
    saved_b = repo.save(scope_b, Configuration.model_validate(_fresh_staff_config(cfg)), None, "drain-cfg-2")
    run2 = repo.create_run(scope_b, configuration_id=saved_b["configurationId"], key="drain-run-2", seed=2, budget_ms=10_000)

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
    after2 = repo.get_run(scope_b, run2["runId"])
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


# ---------------------------------------------------------------------------
# Issue #29: Draining 503, Runner backoff/cleanup, Backup script & PG16 concurrency
# ---------------------------------------------------------------------------


def test_api_returns_503_service_draining_when_executor_draining(tmp_path, monkeypatch):
    fake_oauth = FakeGoogleOAuthClient(
        {"code-drain": GoogleUserInfo(sub="drain-sub", email="drain@clinic.tw", name="排空測試")},
        default_code="code-drain",
    )
    app = create_app(tmp_path / "draining_auth.sqlite3", start_executor=False, oauth_client=fake_oauth)
    cfg_raw = _make_schedule_month_config(month="2029-09", staff1_name="排空人員", mon_a_target=2)

    with TestClient(app) as client:
        monkeypatch.setattr(app.state.executor, "is_draining", lambda: True)

        # Guest run endpoint rejects with 503 SERVICE_DRAINING + Retry-After: 5
        r_guest = client.post(
            "/api/guest/runs",
            headers={"Idempotency-Key": "drain-guest"},
            json={"configuration": cfg_raw},
        )
        assert r_guest.status_code == 503
        assert r_guest.headers.get("retry-after") == "5"
        assert r_guest.headers.get("cache-control") == "no-store"
        assert r_guest.json()["error"]["code"] == "SERVICE_DRAINING"

        # Authenticated run endpoint rejects with 503 SERVICE_DRAINING + Retry-After: 5
        login = client.get("/api/auth/google/login", follow_redirects=False)
        assert client.get(login.headers["location"], follow_redirects=False).status_code == 302
        r_auth = client.post(
            "/api/runs",
            headers={"Idempotency-Key": "drain-auth", "Origin": "http://testserver"},
            json={"month": "2029-09"},
        )
        assert r_auth.status_code == 503
        assert r_auth.headers.get("retry-after") == "5"
        assert r_auth.headers.get("cache-control") == "no-store"
        assert r_auth.json()["error"]["code"] == "SERVICE_DRAINING"


def _emit_progress_then_sleep_worker(payload, event_queue):
    import time

    event_queue.put({"type": "progress", "progress": {"phase": "NORMAL", "step": 1}})
    time.sleep(30.0)


def _progress_then_solve_worker(payload, event_queue):
    from scheduling.worker import solve_run_worker

    event_queue.put({"type": "progress", "progress": {"phase": "NORMAL", "step": 1}})
    solve_run_worker(payload, event_queue)


def test_runner_claim_backoff_transient_progress_and_worker_cleanup(tmp_path):
    # 1. Exponential backoff on _claim_next() failure + immediate stop wakeup
    repo1 = Repository(tmp_path / "backoff.sqlite3")
    attempts = 0
    orig_claim = repo1.claim_next_queued_run

    def _failing_claim():
        nonlocal attempts
        attempts += 1
        raise PoolTimeout("db temporarily unavailable")

    repo1.claim_next_queued_run = _failing_claim  # type: ignore[method-assign]
    ex_backoff = RunExecutor(
        repo1,
        worker_target=_progress_then_solve_worker,
        claim_failure_backoffs=(0.05, 0.1, 30.0),
    )
    ex_backoff.start()
    try:
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and attempts < 3:
            time.sleep(0.01)
        assert attempts >= 3
        t_stop = time.monotonic()
        ex_backoff.stop(drain_timeout=1.0)
        # Must wake immediately from the 30.0s backoff sleep
        assert time.monotonic() - t_stop < 1.0
    finally:
        repo1.claim_next_queued_run = orig_claim  # type: ignore[method-assign]
        ex_backoff.stop(drain_timeout=0.5)

    # 2. Transient DB error during progress event does NOT abort solve
    repo2 = Repository(tmp_path / "transient_prog.sqlite3")
    scope2 = repo2.workspace()
    cfg = _make_schedule_month_config(month="2029-10", staff1_name="容錯進度", mon_a_target=2)
    saved2 = repo2.save(scope2, Configuration.model_validate(cfg), None, "tp-cfg")
    run2 = repo2.create_run(scope2, configuration_id=saved2["configurationId"], key="tp-run", seed=1, budget_ms=10_000)

    prog_calls = 0
    orig_prog = repo2.update_run_progress

    def _flaky_progress(sc, rid, *, progress):
        nonlocal prog_calls
        prog_calls += 1
        if prog_calls == 1:
            raise _make_pg_error(psycopg.OperationalError, "transient blip", "08006")
        return orig_prog(sc, rid, progress=progress)

    repo2.update_run_progress = _flaky_progress  # type: ignore[method-assign]
    ex_prog = RunExecutor(repo2, worker_target=_progress_then_solve_worker, poll_interval=0.02)
    ex_prog.start()
    try:
        deadline = time.monotonic() + 15.0
        while time.monotonic() < deadline:
            cur = repo2.get_run(scope2, run2["runId"])
            if cur and cur["jobState"] == "COMPLETED":
                break
            time.sleep(0.05)
        cur = repo2.get_run(scope2, run2["runId"])
        assert cur is not None and cur["jobState"] == "COMPLETED" and cur["hasFinalSolution"] is True
        assert prog_calls >= 1
    finally:
        ex_prog.stop(drain_timeout=1.0)

    # 3. Unexpected exception during _execute_claimed_run terminates live worker process in finally
    repo3 = Repository(tmp_path / "cleanup.sqlite3")
    scope3 = repo3.workspace()
    saved3 = repo3.save(scope3, Configuration.model_validate(cfg), None, "cl-cfg")
    run3 = repo3.create_run(scope3, configuration_id=saved3["configurationId"], key="cl-run", seed=1, budget_ms=30_000)

    def _fatal_progress(sc, rid, *, progress):
        raise RuntimeError("boom non-transient")

    repo3.update_run_progress = _fatal_progress  # type: ignore[method-assign]
    ex_clean = RunExecutor(repo3, worker_target=_emit_progress_then_sleep_worker, poll_interval=0.02)
    claimed = repo3.claim_next_queued_run()
    assert claimed is not None
    with pytest.raises(RuntimeError, match="boom non-transient"):
        ex_clean._execute_claimed_run(repo3, None, claimed[0], claimed[1])
    assert ex_clean._active_process is None


def test_backup_pg_to_r2_script_validation_pgpass_and_utc_pruning(tmp_path):
    script = Path(__file__).resolve().parents[1] / "scripts" / "backup_pg_to_r2.sh"
    bin_dir = tmp_path / "mock_bin"
    bin_dir.mkdir()
    log_file = tmp_path / "calls.log"
    webhook_log = tmp_path / "webhook.log"
    heartbeat_log = tmp_path / "heartbeat.log"

    def _write_exec(name: str, body: str) -> None:
        p = bin_dir / name
        p.write_text("#!/usr/bin/env bash\n" + body, encoding="utf-8")
        p.chmod(0o755)

    # Build 9 backup pairs (18 objects) + 1 non-matching object: oldest 2 pairs (>40 days) must be pruned, latest 7 kept
    now = datetime.now(UTC)
    objs = []
    for i in range(9):
        # All 9 backup pairs are >30d old so we verify unconditional preservation of the latest 7 pairs.
        ts = (now - timedelta(days=40 + i)).strftime("%Y-%m-%dT%H:%M:%SZ")
        base = f"pg-daily/scheduling_2026110{9 - i}T000000Z.dump.age"
        objs.append({"Key": base, "LastModified": ts})
        objs.append({"Key": base + ".sha256", "LastModified": ts})
    objs.append({"Key": "pg-daily/manual_keep.txt", "LastModified": "2020-01-01T00:00:00Z"})
    list_json = json.dumps({"Contents": objs})

    _write_exec(
        "pg_dump",
        f"""
set -euo pipefail
mode="$(stat -c '%a' "$PGPASSFILE")"
echo "pg_dump argv=$* pgpass_mode=$mode pguser=${{PGUSER:-}} pgsslmode=${{PGSSLMODE:-}}" >> "{log_file}"
out=""
for a in "$@"; do
  case "$a" in --file=*) out="${{a#--file=}}" ;; esac
done
printf 'FAKE_PG_DUMP' > "$out"
""",
    )
    _write_exec("pg_restore", "exit 0\n")
    _write_exec(
        "age",
        """
set -euo pipefail
out=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    -o) out="$2"; shift 2 ;;
    -r) shift 2 ;;
    *) shift ;;
  esac
done
printf 'ENC_DATA' > "$out"
""",
    )
    _write_exec(
        "aws",
        f"""
set -euo pipefail
echo "aws $*" >> "{log_file}"
if [[ "$1 $2" == "s3api list-objects-v2" ]]; then
  cat <<'JSON'
{list_json}
JSON
fi
""",
    )
    _write_exec(
        "curl",
        f"""
set -euo pipefail
if [[ "$*" == *"webhook.invalid"* ]]; then
  echo "webhook $*" >> "{webhook_log}"
elif [[ "$*" == *"heartbeat.invalid"* ]]; then
  echo "heartbeat $*" >> "{heartbeat_log}"
fi
""",
    )

    base_env = {
        **os.environ,
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "DATABASE_URL_DIRECT": "postgresql://bak_user:top_secret_pw@ep-direct.neon.tech:5432/neondb?sslmode=require",
        "R2_ENDPOINT_URL": "https://acct.r2.cloudflarestorage.com",
        "R2_BUCKET": "clinic-backups",
        "R2_PREFIX": "/pg-daily/",
        "BACKUP_AGE_RECIPIENT": "age1testrecipient",
        "BACKUP_ALERT_WEBHOOK_URL": "https://webhook.invalid/alert",
        "BACKUP_HEARTBEAT_URL": "https://heartbeat.invalid/ok",
    }

    # 1. Reject invalid BACKUP_RETENTION_DAYS ("0", " ", "6") and fire webhook
    for bad_days in ("0", " ", "6"):
        webhook_log.unlink(missing_ok=True)
        res = subprocess.run(["bash", str(script)], env={**base_env, "BACKUP_RETENTION_DAYS": bad_days}, capture_output=True, text=True)
        assert res.returncode != 0
        assert webhook_log.exists()

    # 2. Reject -pooler. endpoint
    webhook_log.unlink(missing_ok=True)
    res_pooler = subprocess.run(
        ["bash", str(script)],
        env={**base_env, "DATABASE_URL_DIRECT": "postgresql://u:pw@ep-cool-pooler.neon.tech/neondb"},
        capture_output=True,
        text=True,
    )
    assert res_pooler.returncode != 0
    assert "-pooler." in res_pooler.stderr
    assert webhook_log.exists()

    # 3. Happy path: 0600 .pgpass, zero credentials in argv, heartbeat pinged, only oldest 2 pairs deleted (7 latest & non-matching kept)
    webhook_log.unlink(missing_ok=True)
    log_file.unlink(missing_ok=True)
    res_ok = subprocess.run(["bash", str(script)], env={**base_env, "BACKUP_RETENTION_DAYS": "30"}, capture_output=True, text=True)
    assert res_ok.returncode == 0, res_ok.stderr
    assert not webhook_log.exists()
    assert heartbeat_log.exists()

    calls = log_file.read_text(encoding="utf-8")
    assert "pgpass_mode=600" in calls
    assert "top_secret_pw" not in calls
    assert "bak_user:" not in calls
    assert "pguser=bak_user" in calls

    deleted_lines = [line for line in calls.splitlines() if "s3api delete-object" in line]
    assert len(deleted_lines) == 4  # oldest 2 pairs (i=7,8 => 20261102 and 20261101)
    assert all("20261102" in l or "20261101" in l for l in deleted_lines)
    assert all("manual_keep.txt" not in l for l in deleted_lines)
    assert all(f"2026110{d}" not in l for d in range(3, 10) for l in deleted_lines)


def _fresh_staff_config(cfg: dict) -> dict:
    raw_text = json.dumps(cfg)
    for person in cfg["staff"]:
        raw_text = raw_text.replace(person["staffId"], str(uuid4()))
    return json.loads(raw_text)


def test_postgres_concurrency_and_lock_order():
    url = _require_pg_url()
    _reset_pg_tables(url)
    pg_repo = PostgresRepository(url, direct_url=url, max_size=10)
    try:
        auth_pg = AuthService(pg_repo, oauth_client=FakeGoogleOAuthClient(), session_secret="conc-secret-0123456789")
        u_a, _ = auth_pg._upsert_user_and_create_session(GoogleUserInfo(sub="conc-a", email="ca@clinic.tw", name="A"))
        ws_a = u_a["workspaceId"]

        base_cfg = _make_schedule_month_config(month="2029-11", staff1_name="併發測試", mon_a_target=2)
        clinic_raw, leave_raw = split_configuration(base_cfg)
        pg_repo.upsert_clinic_settings(ws_a, ClinicSettingsPayload.model_validate(clinic_raw))
        pg_repo.upsert_monthly_leave(ws_a, MonthlyLeavePayload.model_validate(leave_raw))

        # 1a. Same-key concurrent create_run_from_split_storage returns identical runId
        def _create_same_key(_i):
            return pg_repo.create_run_from_split_storage(ws_a, month="2029-11", key="same-key-race", seed=1)["runId"]

        with ThreadPoolExecutor(max_workers=2) as pool:
            ids = list(pool.map(_create_same_key, range(2)))
        assert ids[0] == ids[1]

        # Complete/fail the first run so we can test distinct-key race cleanly
        pg_repo.transition_run_state(
            ws_a, ids[0], expected_states=("QUEUED",), new_state="FAILED", outcome="INTERNAL_ERROR"
        )

        # 1b. Distinct-key concurrent create_run_from_split_storage: 1 succeeds, 1 raises ACTIVE_RUN_EXISTS w/ activeRunId
        def _create_distinct(idx):
            try:
                return ("ok", pg_repo.create_run_from_split_storage(ws_a, month="2029-11", key=f"dist-{idx}", seed=idx)["runId"])
            except Conflict as exc:
                return ("conflict", exc.code, (exc.details or {}).get("activeRunId"))

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(_create_distinct, range(2)))
        oks = [r for r in results if r[0] == "ok"]
        conflicts = [r for r in results if r[0] == "conflict"]
        assert len(oks) == 1 and len(conflicts) == 1
        assert conflicts[0][1] == "ACTIVE_RUN_EXISTS"
        assert conflicts[0][2] == oks[0][1]

        # 2. Cross-workspace reverse-order _allocate_staff (0 40P01 deadlocks)
        u_b, _ = auth_pg._upsert_user_and_create_session(GoogleUserInfo(sub="conc-b", email="cb@clinic.tw", name="B"))
        u_c, _ = auth_pg._upsert_user_and_create_session(GoogleUserInfo(sub="conc-c", email="cc@clinic.tw", name="C"))
        ws_b, ws_c = u_b["workspaceId"], u_c["workspaceId"]
        shared_cfg = _fresh_staff_config(base_cfg)
        rev_cfg = deepcopy(shared_cfg)
        rev_cfg["staff"] = list(reversed(rev_cfg["staff"]))

        def _save_staff(pair):
            ws, cfg_dict, key = pair
            try:
                pg_repo.save(ws, Configuration.model_validate(cfg_dict), None, key)
                return "ok"
            except Conflict as exc:
                return exc.code

        with ThreadPoolExecutor(max_workers=2) as pool:
            staff_outcomes = list(pool.map(_save_staff, [(ws_b, shared_cfg, "s-fwd"), (ws_c, rev_cfg, "s-rev")]))
        assert sorted(staff_outcomes) == ["STAFF_IDENTITY_CONFLICT", "ok"]

        # 3. Concurrent delete_account_workspace vs save / clinic_settings / monthly_leave / session / create_report (0 deadlocks)
        for rnd in range(3):
            u_d, _ = auth_pg._upsert_user_and_create_session(
                GoogleUserInfo(sub=f"conc-del-{rnd}", email=f"del{rnd}@clinic.tw", name=f"D{rnd}")
            )
            ws_d, uid_d = u_d["workspaceId"], u_d["userId"]
            d_cfg = _fresh_staff_config(base_cfg)
            d_clinic, d_leave = split_configuration(d_cfg)
            _, pub_d = _publish_solved_run(pg_repo, ws_d, deepcopy(d_cfg), seed=1)
            barrier = threading.Barrier(6)

            def _run_op(op_name):
                barrier.wait(timeout=5.0)
                try:
                    if op_name == "delete":
                        pg_repo.delete_account_workspace(uid_d, ws_d)
                    elif op_name == "save":
                        pg_repo.save(ws_d, Configuration.model_validate(_fresh_staff_config(d_cfg)), None, f"del-s-{rnd}")
                    elif op_name == "clinic":
                        pg_repo.upsert_clinic_settings(ws_d, ClinicSettingsPayload.model_validate(d_clinic))
                    elif op_name == "leave":
                        pg_repo.upsert_monthly_leave(ws_d, MonthlyLeavePayload.model_validate(d_leave))
                    elif op_name == "session":
                        auth_pg._upsert_user_and_create_session(
                            GoogleUserInfo(sub=f"conc-del-{rnd}", email=f"del{rnd}@clinic.tw", name=f"D{rnd}-new")
                        )
                    elif op_name == "report":
                        pg_repo.create_report(ws_d, result_id=pub_d["resultId"], data={"round": rnd})
                    return "ok"
                except (Conflict, NotFound):
                    return "handled"

            with ThreadPoolExecutor(max_workers=6) as pool:
                outcomes = list(pool.map(_run_op, ["delete", "save", "clinic", "leave", "session", "report"]))
            assert all(o in ("ok", "handled") for o in outcomes)
    finally:
        pg_repo.close()


def test_postgres_same_timestamp_deliveries_seq_and_startup_recovery_scoping():
    url = _require_pg_url()
    _reset_pg_tables(url)
    pg_repo = PostgresRepository(url, direct_url=url)
    try:
        ws = pg_repo.workspace()
        cfg = _fresh_staff_config(_make_schedule_month_config(month="2029-12", staff1_name="排序復原", mon_a_target=2))
        _, pub = _publish_solved_run(pg_repo, ws, deepcopy(cfg), seed=3)
        rep_target = pg_repo.create_report(ws, result_id=pub["resultId"], data={"r": 1}, template_version="report-1")
        rep_ready = pg_repo.create_report(ws, result_id=pub["resultId"], data={"r": 2}, template_version="report-2")
        pg_repo.update_report_artifact(ws, rep_target["reportId"], artifact="html", state="BUILDING")
        pg_repo.update_report_artifact(ws, rep_ready["reportId"], artifact="html", state="READY", content="<html/>")

        rec_rep = pg_repo.recover_reports_on_startup()
        assert rec_rep["resetHtmlReportIds"] == [rep_target["reportId"]]
        assert rec_rep["resetPdfReportIds"] == []
        assert pg_repo.get_report(ws, rep_target["reportId"])["htmlState"] == "PENDING"
        assert pg_repo.get_report(ws, rep_ready["reportId"])["htmlState"] == "READY"

        # Same created_at strict seq ordering on PostgreSQL 16
        d1 = pg_repo.create_delivery(ws, report_id=rep_ready["reportId"], recipient="a@clinic.tw", key="seq-1")
        d2 = pg_repo.create_delivery(ws, report_id=rep_ready["reportId"], recipient="b@clinic.tw", key="seq-2")
        d3 = pg_repo.create_delivery(ws, report_id=rep_ready["reportId"], recipient="c@clinic.tw", key="seq-3")
        d_sent = pg_repo.create_delivery(ws, report_id=rep_ready["reportId"], recipient="d@clinic.tw", key="seq-4")
        same_ts = datetime(2026, 12, 25, 10, 0, 0, tzinfo=UTC)
        with psycopg.connect(url, autocommit=True, **_conn_kwargs_for_url(url)) as conn:
            conn.execute(
                "UPDATE deliveries SET created_at = %s WHERE id = ANY(%s)",
                (same_ts, [d1["deliveryId"], d2["deliveryId"], d3["deliveryId"], d_sent["deliveryId"]]),
            )

        listed = pg_repo.list_deliveries(ws, rep_ready["reportId"])
        assert [item["deliveryId"] for item in listed] == [
            d1["deliveryId"],
            d2["deliveryId"],
            d3["deliveryId"],
            d_sent["deliveryId"],
        ]

        # Recovery only mutates SENDING/QUEUED rows; already SENT/FAILED rows stay untouched
        pg_repo.transition_delivery_state(ws, d1["deliveryId"], expected_states=("QUEUED",), new_state="SENDING")
        pg_repo.transition_delivery_state(ws, d_sent["deliveryId"], expected_states=("QUEUED",), new_state="SENDING")
        pg_repo.transition_delivery_state(ws, d_sent["deliveryId"], expected_states=("SENDING",), new_state="SENT")
        pg_repo.transition_delivery_state(ws, d3["deliveryId"], expected_states=("QUEUED",), new_state="FAILED")

        rec_deliv = pg_repo.recover_deliveries_on_startup()
        assert rec_deliv["unknownDeliveryIds"] == [d1["deliveryId"]]
        assert rec_deliv["failedDeliveryIds"] == [d2["deliveryId"]]
        assert pg_repo.get_delivery(ws, d_sent["deliveryId"])["state"] == "SENT"
        assert pg_repo.get_delivery(ws, d3["deliveryId"])["state"] == "FAILED"
    finally:
        pg_repo.close()


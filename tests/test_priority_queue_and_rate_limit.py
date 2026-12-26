"""Comprehensive tests for Change C: atomic active-run lock, scale limits, hard-timeout watchdog, guest heartbeat eviction, priority queue, ASGI 512 KB cap, and tiered sliding-window rate limits."""

from __future__ import annotations

from copy import deepcopy
from datetime import UTC, datetime
import json
import os
from pathlib import Path
import re
import sqlite3
import time
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient

from scheduling.api import create_app
from scheduling.auth import SESSION_COOKIE_NAME
from scheduling.config import load_config
from scheduling.contracts import (
    Configuration,
    MAX_FIXED_ASSIGNMENTS_COUNT,
    MAX_ROLE_COUNT,
    MAX_SHIFT_COUNT,
    MAX_STAFF_COUNT,
)
from scheduling.ephemeral import EphemeralGuestStore
from scheduling.pg_repository import PostgresRepository
from scheduling.rate_limit import InMemorySlidingWindowRateLimiter, RateLimitRule, check_limits
from scheduling.repository import Conflict, MIGRATIONS, Repository
from scheduling.runner import RunExecutor
from tests.conftest import authenticated_client, bind_session_for_workspace
from tests.test_browse_version_schedules import _make_schedule_month_config
from tests.test_postgres_repository import _reset_pg_tables

TEST_DATABASE_URL = (os.environ.get("TEST_DATABASE_URL") or "").strip()


class _FakeClock:
    def __init__(self, start: float = 100.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def _remap_staff_ids(cfg: dict) -> dict:
    raw = json.dumps(cfg)
    for person in cfg["staff"]:
        raw = raw.replace(person["staffId"], str(uuid4()))
    return json.loads(raw)


def _hung_forever_worker(_payload, _event_queue):
    import time

    time.sleep(30.0)


def _instant_solve_worker(payload, event_queue):
    from scheduling.worker import solve_run_worker

    solve_run_worker(payload, event_queue)


# ---------------------------------------------------------------------------
# Task 1.1: Guards (schema_v6 atomic active lock, scale limits, watchdog, W=1)
# ---------------------------------------------------------------------------


def test_guard_sqlite_v5_to_v6_migration_and_atomic_active_lock(tmp_path: Path):
    db_path = tmp_path / "legacy_v5.sqlite3"
    sched_dir = Path(__file__).resolve().parents[1] / "src" / "scheduling"
    with sqlite3.connect(db_path) as db:
        db.execute("PRAGMA foreign_keys=ON")
        for sql_name in ("schema.sql", "schema_v2.sql", "schema_v3.sql", "schema_v4.sql", "schema_v5.sql"):
            db.executescript((sched_dir / sql_name).read_text(encoding="utf-8"))
        assert db.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0] == 5

    repo = Repository(db_path)
    with sqlite3.connect(db_path) as db:
        assert db.execute("SELECT version FROM schema_migrations ORDER BY version").fetchall() == [
            (v,) for v, _ in MIGRATIONS
        ]
        idx_names = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='index'")}
        assert "runs_one_active_per_workspace" in idx_names

    scope = repo.workspace()
    cfg = _make_schedule_month_config(month="2030-01", staff1_name="單鎖測試", mon_a_target=2)
    saved = repo.save(scope, Configuration.model_validate(cfg), None, "guard-cfg")

    r1 = repo.create_run(scope, configuration_id=saved["configurationId"], key="guard-r1", seed=1, budget_ms=10_000)
    # Same Idempotency-Key replays cleanly even while r1 is active
    r1_replay = repo.create_run(scope, configuration_id=saved["configurationId"], key="guard-r1", seed=1, budget_ms=10_000)
    assert r1_replay["runId"] == r1["runId"]

    # New key on same workspace rejected with ACTIVE_RUN_EXISTS + activeRunId
    with pytest.raises(Conflict) as exc_info:
        repo.create_run(scope, configuration_id=saved["configurationId"], key="guard-r2", seed=2, budget_ms=10_000)
    assert exc_info.value.code == "ACTIVE_RUN_EXISTS"
    assert exc_info.value.details == {"activeRunId": r1["runId"]}

    # Direct SQL insert bypassing repository check is STILL blocked by partial unique index
    with sqlite3.connect(db_path) as db:
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(
                """INSERT INTO runs(
                    id, workspace_id, configuration_id, month, mode,
                    input_json, input_hash, seed, budget_ms,
                    job_state, outcome, progress_json,
                    created_at, started_at, finished_at, error_json
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    str(uuid4()),
                    scope,
                    saved["configurationId"],
                    "2030-01",
                    "COMFORT",
                    "{}",
                    "h",
                    1,
                    10000,
                    "RUNNING",
                    None,
                    "{}",
                    datetime.now(UTC).isoformat(),
                    None,
                    None,
                    None,
                ),
            )

    # API surfaces 409 ACTIVE_RUN_EXISTS with Chinese message
    app = create_app(db_path, start_executor=False)
    with authenticated_client(app) as client:
        resp = client.post(
            "/api/runs",
            headers={"Idempotency-Key": "guard-r2-api"},
            json={"configurationId": saved["configurationId"], "seed": 2},
        )
        assert resp.status_code == 409
        assert resp.json()["error"]["code"] == "ACTIVE_RUN_EXISTS"
        assert resp.json()["error"]["details"][0]["activeRunId"] == r1["runId"]


def test_guard_input_scale_limits(artificial):
    # 31 staff -> rejected
    too_many_staff = deepcopy(artificial)
    base_person = deepcopy(too_many_staff["staff"][0])
    too_many_staff["staff"] = [
        {**deepcopy(base_person), "staffId": str(uuid4()), "name": f"員{i}"}
        for i in range(MAX_STAFF_COUNT + 1)
    ]
    with pytest.raises(ValueError, match=str(MAX_STAFF_COUNT)):
        Configuration.model_validate(too_many_staff)

    # 11 roles -> rejected
    too_many_roles = deepcopy(artificial)
    base_role = deepcopy(too_many_roles["roles"][0])
    too_many_roles["roles"] = [
        {**deepcopy(base_role), "roleId": str(uuid4()), "name": f"職{i}"}
        for i in range(MAX_ROLE_COUNT + 1)
    ]
    with pytest.raises(ValueError, match=str(MAX_ROLE_COUNT)):
        Configuration.model_validate(too_many_roles)

    # 9 shifts -> rejected
    too_many_shifts = deepcopy(artificial)
    base_shift = deepcopy(too_many_shifts["shifts"][0])
    too_many_shifts["shifts"] = [
        {**deepcopy(base_shift), "shiftId": str(uuid4()), "name": f"班{i}"}
        for i in range(MAX_SHIFT_COUNT + 1)
    ]
    with pytest.raises(ValueError, match=str(MAX_SHIFT_COUNT)):
        Configuration.model_validate(too_many_shifts)

    # 101 fixed assignments -> rejected
    too_many_fixed = deepcopy(artificial)
    shift_id = too_many_fixed["shifts"][0]["shiftId"]
    role_id = too_many_fixed["roles"][0]["roleId"]
    staff_id = too_many_fixed["staff"][0]["staffId"]
    too_many_fixed["fixedAssignments"] = [
        {
            "templateId": str(uuid4()),
            "weekday": 1,
            "shiftId": shift_id,
            "roleId": role_id,
            "staffId": staff_id,
            "allowSubstitution": False,
        }
        for _ in range(MAX_FIXED_ASSIGNMENTS_COUNT + 1)
    ]
    with pytest.raises(ValueError, match=str(MAX_FIXED_ASSIGNMENTS_COUNT)):
        Configuration.model_validate(too_many_fixed)


def test_guard_runner_hard_timeout_watchdog_frees_executor(tmp_path: Path):
    repo = Repository(tmp_path / "watchdog.sqlite3")
    scope_a = repo.workspace()
    cfg = _make_schedule_month_config(month="2030-02", staff1_name="看門狗甲", mon_a_target=2)
    saved_a = repo.save(scope_a, Configuration.model_validate(cfg), None, "wd-cfg-a")
    run_hung = repo.create_run(scope_a, configuration_id=saved_a["configurationId"], key="wd-hung", seed=1, budget_ms=200)

    ex = RunExecutor(
        repo,
        worker_target=_hung_forever_worker,
        poll_interval=0.02,
        hard_timeout_grace_seconds=0.3,
    )
    ex.start()
    try:
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            cur = repo.get_run(scope_a, run_hung["runId"])
            if cur and cur["jobState"] in ("COMPLETED", "FAILED", "INTERRUPTED"):
                break
            time.sleep(0.03)
        cur = repo.get_run(scope_a, run_hung["runId"])
        assert cur is not None
        assert cur["jobState"] == "FAILED"
        assert cur["outcome"] == "INTERNAL_ERROR"
        assert cur["error"]["code"] == "WORKER_HARD_TIMEOUT"
        assert cur["progress"]["stopReason"] == "WORKER_HARD_TIMEOUT"
        assert ex.is_alive() is True
    finally:
        ex.stop(drain_timeout=1.0)

    # Executor can immediately process a subsequent run after killing the hung worker
    scope_b = str(uuid4())
    with repo.connect() as db:
        db.execute("INSERT INTO workspaces VALUES (?, 'ACCOUNT', ?)", (scope_b, datetime.now(UTC).isoformat()))
    saved_b = repo.save(scope_b, Configuration.model_validate(_remap_staff_ids(cfg)), None, "wd-cfg-b")
    run_next = repo.create_run(scope_b, configuration_id=saved_b["configurationId"], key="wd-next", seed=2, budget_ms=10_000)

    ex2 = RunExecutor(repo, worker_target=_instant_solve_worker, poll_interval=0.02)
    ex2.start()
    try:
        deadline = time.monotonic() + 15.0
        while time.monotonic() < deadline:
            cur = repo.get_run(scope_b, run_next["runId"])
            if cur and cur["jobState"] == "COMPLETED":
                break
            time.sleep(0.05)
        cur = repo.get_run(scope_b, run_next["runId"])
        assert cur is not None and cur["jobState"] == "COMPLETED" and cur["hasFinalSolution"] is True
    finally:
        ex2.stop(drain_timeout=1.0)


def test_guard_num_search_workers_invariant_equals_one():
    src_dir = Path(__file__).resolve().parents[1] / "src" / "scheduling"
    for filename in ("solver.py", "normal.py"):
        text = (src_dir / filename).read_text(encoding="utf-8")
        solver_creations = len(re.findall(r"cp_model\.CpSolver\(\)", text))
        worker_assignments = re.findall(r"num_search_workers\s*=\s*(\d+)", text)
        assert solver_creations >= 1
        assert len(worker_assignments) == solver_creations
        assert all(val == "1" for val in worker_assignments)


# ---------------------------------------------------------------------------
# Task 1.2: Priority queue, guest heartbeat/max-wait/IP cap, flags, budgetMs
# ---------------------------------------------------------------------------


def test_queue_guest_heartbeat_max_wait_and_ip_limit():
    clock = _FakeClock()
    store = EphemeralGuestStore(
        queue_heartbeat_seconds=30.0,
        queue_max_wait_seconds=300.0,
        clock=clock,
    )
    cfg = Configuration.model_validate(_make_schedule_month_config(month="2030-03", staff1_name="心跳測試", mon_a_target=2))
    sid1, sid2, sid3 = str(uuid4()), str(uuid4()), str(uuid4())

    r1 = store.create_guest_run(sid1, configuration_model=cfg, key="g1", client_ip="203.0.113.10")
    # Same IP with a rotated guest session id is blocked while r1 is active
    with pytest.raises(Conflict) as ip_err:
        store.create_guest_run(sid2, configuration_model=cfg, key="g2", client_ip="203.0.113.10")
    assert ip_err.value.code == "GUEST_CONCURRENT_RUN_LIMIT"

    # Polling refreshes heartbeat so r1 stays alive across 20s ticks
    clock.advance(20.0)
    assert store.get_run(sid1, r1["runId"]) is not None
    clock.advance(20.0)
    assert store.get_run(sid1, r1["runId"]) is not None

    # After 31s without polling -> ghost QUEUED evicted, freeing IP & queue
    clock.advance(31.0)
    assert store.count_queued_runs() == 0
    assert store.get_run(sid1, r1["runId"]) is None
    assert store.was_queued_run_expired(sid1, r1["runId"]) is True

    # Same IP can now enqueue cleanly again
    r2 = store.create_guest_run(sid2, configuration_model=cfg, key="g2-ok", client_ip="203.0.113.10")
    # Continuous polling still cannot exceed max_wait (300s)
    for _ in range(16):
        clock.advance(20.0)
        fetched = store.get_run(sid2, r2["runId"])
        if fetched is None:
            break
    assert store.count_queued_runs() == 0
    assert store.was_queued_run_expired(sid2, r2["runId"]) is True

    # Queue depth cap rejects with SERVICE_BUSY
    store.create_guest_run(sid3, configuration_model=cfg, key="g3", client_ip="203.0.113.11", max_queued=1)
    with pytest.raises(Conflict) as busy_err:
        store.create_guest_run(str(uuid4()), configuration_model=cfg, key="g4", client_ip="203.0.113.12", max_queued=1)
    assert busy_err.value.code == "SERVICE_BUSY"


def test_queue_priority_queue_ahead_flags_and_budget_alignment(tmp_path: Path):
    cfg_app = load_config(
        {
            "SCHEDULING_MAX_AUTH_QUEUE": "1",
            "SCHEDULING_MAX_GUEST_QUEUE": "1",
            "SCHEDULING_MAX_AUTH_BUDGET_MS": "90000",
            "SCHEDULING_MAX_GUEST_BUDGET_MS": "60000",
        }
    )
    app = create_app(tmp_path / "prio.sqlite3", start_executor=False, config=cfg_app)
    base_cfg = _make_schedule_month_config(month="2030-04", staff1_name="優先測試", mon_a_target=2)
    guest_sid = str(uuid4())
    guest_sid_2 = str(uuid4())

    with TestClient(app) as client:
        me_guest = client.get("/api/auth/me").json()["data"]
        assert me_guest["features"]["guestSchedulingEnabled"] is True

        # budgetMs > 60000 rejected for guest with 422 INVALID_BUDGET
        r_bad_budget = client.post(
            "/api/guest/runs",
            headers={"Idempotency-Key": "gb-bad", "X-Guest-Session-Id": guest_sid},
            json={"configuration": base_cfg, "budgetMs": 60_001},
        )
        assert r_bad_budget.status_code == 422
        assert r_bad_budget.json()["error"]["code"] == "INVALID_BUDGET"

        # 1. Guest enqueues FIRST
        r_guest = client.post(
            "/api/guest/runs",
            headers={"Idempotency-Key": "g-first", "X-Guest-Session-Id": guest_sid},
            json={"configuration": base_cfg},
        )
        assert r_guest.status_code == 202
        assert r_guest.json()["data"]["effectiveBudgetMs"] == 45_000
        guest_run_id = r_guest.json()["data"]["runId"]

        # Guest queue cap (1) -> SERVICE_BUSY for another IP/session (simulate via header or direct)
        r_guest_full = client.post(
            "/api/guest/runs",
            headers={"Idempotency-Key": "g-full", "X-Guest-Session-Id": guest_sid_2},
            json={"configuration": _remap_staff_ids(base_cfg)},
        )
        # Same client IP hits 409 GUEST_CONCURRENT_RUN_LIMIT first
        assert r_guest_full.status_code == 409
        assert r_guest_full.json()["error"]["code"] == "GUEST_CONCURRENT_RUN_LIMIT"

        # 2. Authenticated clinic enqueues SECOND (after guest)
        repo: Repository = app.state.repository
        cfg_auth = _remap_staff_ids(base_cfg)
        token_a = bind_session_for_workspace(repo.path, email="a@clinic.tw")
        client.cookies.set(SESSION_COOKIE_NAME, token_a)
        client.headers["Origin"] = "http://testserver"
        saved_a = client.put(
            "/api/configuration",
            headers={"Idempotency-Key": "cfg-a"},
            json={"baseConfigurationId": None, "configuration": cfg_auth},
        )
        assert saved_a.status_code == 200
        cfg_id_a = saved_a.json()["data"]["configurationId"]

        # Auth budgetMs > 90000 rejected with 422 INVALID_BUDGET
        r_auth_bad = client.post(
            "/api/runs",
            headers={"Idempotency-Key": "a-bad"},
            json={"configurationId": cfg_id_a, "budgetMs": 120_000},
        )
        assert r_auth_bad.status_code == 422
        assert r_auth_bad.json()["error"]["code"] == "INVALID_BUDGET"

        # Auth budgetMs = 90000 succeeds and echoes effectiveBudgetMs
        r_auth = client.post(
            "/api/runs",
            headers={"Idempotency-Key": "a-first"},
            json={"configurationId": cfg_id_a, "budgetMs": 90_000},
        )
        assert r_auth.status_code == 202
        assert r_auth.json()["data"]["effectiveBudgetMs"] == 90_000
        auth_run_id = r_auth.json()["data"]["runId"]

        # Queue ahead: authenticated = 0 (first in line!), guest = 1 (behind authenticated!)
        auth_view = client.get(f"/api/runs/{auth_run_id}").json()["data"]
        assert auth_view["jobState"] == "QUEUED"
        assert auth_view["queueAhead"] == 0
        assert auth_view["queueTier"] == "AUTHENTICATED"

        client.cookies.clear()
        guest_view = client.get(f"/api/runs/{guest_run_id}", headers={"X-Guest-Session-Id": guest_sid}).json()["data"]
        assert guest_view["jobState"] == "QUEUED"
        assert guest_view["queueAhead"] == 1
        assert guest_view["queueTier"] == "GUEST"

        # Auth queue cap (1) -> SERVICE_BUSY for second clinic workspace; replay on clinic A still 202!
        ws_b = str(uuid4())
        with repo.connect() as db:
            db.execute("INSERT INTO workspaces VALUES (?, 'ACCOUNT', ?)", (ws_b, datetime.now(UTC).isoformat()))
        token_b = bind_session_for_workspace(repo.path, workspace_id=ws_b, email="b@clinic.tw")
        client.cookies.set(SESSION_COOKIE_NAME, token_b)
        saved_b = client.put(
            "/api/configuration",
            headers={"Idempotency-Key": "cfg-b"},
            json={"baseConfigurationId": None, "configuration": _remap_staff_ids(base_cfg)},
        )
        r_auth_busy = client.post(
            "/api/runs",
            headers={"Idempotency-Key": "b-busy"},
            json={"configurationId": saved_b.json()["data"]["configurationId"]},
        )
        assert r_auth_busy.status_code == 503
        assert r_auth_busy.json()["error"]["code"] == "SERVICE_BUSY"
        assert r_auth_busy.headers.get("retry-after") == "15"

        # Replay on clinic A succeeds even though queue is full
        client.cookies.set(SESSION_COOKIE_NAME, token_a)
        r_auth_replay = client.post(
            "/api/runs",
            headers={"Idempotency-Key": "a-first"},
            json={"configurationId": cfg_id_a, "budgetMs": 90_000},
        )
        assert r_auth_replay.status_code == 202
        assert r_auth_replay.json()["data"]["runId"] == auth_run_id

        # 3. Priority claim picks AUTHENTICATED strictly ahead of older GUEST run
        claimed = app.state.executor._claim_next()
        assert claimed is not None
        assert claimed[3]["runId"] == auth_run_id
        # Once RUNNING, queueAhead becomes None
        auth_running_view = client.get(f"/api/runs/{auth_run_id}").json()["data"]
        assert auth_running_view["jobState"] == "RUNNING"
        assert auth_running_view["queueAhead"] is None


def test_queue_guest_scheduling_disabled_switch(tmp_path: Path):
    cfg = load_config({"GUEST_SCHEDULING_ENABLED": "0"})
    app = create_app(tmp_path / "guest_off.sqlite3", start_executor=False, config=cfg)
    base_cfg = _make_schedule_month_config(month="2030-05", staff1_name="降載測試", mon_a_target=2)

    with TestClient(app) as client:
        me = client.get("/api/auth/me").json()["data"]
        assert me["features"]["guestSchedulingEnabled"] is False

        r_guest = client.post(
            "/api/guest/runs",
            headers={"Idempotency-Key": "g-off", "X-Guest-Session-Id": str(uuid4())},
            json={"configuration": base_cfg},
        )
        assert r_guest.status_code == 503
        assert r_guest.json()["error"]["code"] == "GUEST_SCHEDULING_DISABLED"
        assert r_guest.headers.get("retry-after") == "60"

        # Authenticated scheduling remains unaffected
        token = bind_session_for_workspace(app.state.repository.path, email="ok@clinic.tw")
        client.cookies.set(SESSION_COOKIE_NAME, token)
        client.headers["Origin"] = "http://testserver"
        saved = client.put(
            "/api/configuration",
            headers={"Idempotency-Key": "cfg-ok"},
            json={"baseConfigurationId": None, "configuration": base_cfg},
        )
        r_auth = client.post(
            "/api/runs",
            headers={"Idempotency-Key": "a-ok"},
            json={"configurationId": saved.json()["data"]["configurationId"]},
        )
        assert r_auth.status_code == 202


def test_queue_guest_expired_poll_returns_404_code(tmp_path: Path):
    cfg = load_config({"SCHEDULING_GUEST_QUEUE_HEARTBEAT_SEC": "0.1"})
    app = create_app(tmp_path / "guest_exp.sqlite3", start_executor=False, config=cfg)
    base_cfg = _make_schedule_month_config(month="2030-06", staff1_name="逾時測試", mon_a_target=2)
    guest_sid = str(uuid4())

    with TestClient(app) as client:
        r = client.post(
            "/api/guest/runs",
            headers={"Idempotency-Key": "g-exp", "X-Guest-Session-Id": guest_sid},
            json={"configuration": base_cfg},
        )
        assert r.status_code == 202
        run_id = r.json()["data"]["runId"]
        time.sleep(0.2)
        poll = client.get(f"/api/runs/{run_id}", headers={"X-Guest-Session-Id": guest_sid})
        assert poll.status_code == 404
        assert poll.json()["error"]["code"] == "GUEST_QUEUE_EXPIRED"


# ---------------------------------------------------------------------------
# Task 2.1: Sliding-window rate limiter, 512 KB ASGI cap, replay/409/422 exclusions
# ---------------------------------------------------------------------------


def test_rate_limit_sliding_window_only_records_allowed_and_bounds_keys():
    clock = _FakeClock()
    limiter = InMemorySlidingWindowRateLimiter(max_keys=3, clock=clock)

    assert limiter.check("b", "k1", 2, 10.0).allowed is True
    assert limiter.check("b", "k1", 2, 10.0).allowed is True
    # Rejected request must NOT record a timestamp or extend window
    denied = limiter.check("b", "k1", 2, 10.0)
    assert denied.allowed is False
    assert denied.retry_after_seconds == 10

    clock.advance(5.0)
    assert limiter.check("b", "k1", 2, 10.0).allowed is False
    clock.advance(5.1)
    assert limiter.check("b", "k1", 2, 10.0).allowed is True

    # Two-pass check_limits never consumes rule 1 when rule 2 denies
    assert limiter.check("tight", "u1", 1, 60.0).allowed is True
    res = check_limits(
        limiter,
        [RateLimitRule("loose", "u1", 5, 60.0), RateLimitRule("tight", "u1", 1, 60.0)],
        consume=True,
    )
    assert res.allowed is False
    assert limiter.check("loose", "u1", 5, 60.0, consume=False).remaining == 5

    # max_keys LRU cap prevents OOM
    for i in range(10):
        limiter.check("cap", f"ip-{i}", 5, 60.0)
    assert limiter.key_count() == 3


@pytest.mark.anyio
async def test_rate_limit_asgi_body_size_cap_content_length_and_chunked(tmp_path: Path):
    cfg = load_config({"SCHEDULING_MAX_BODY_BYTES": "1024"})
    app = create_app(tmp_path / "body_cap.sqlite3", start_executor=False, config=cfg)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
        headers={"Origin": "http://testserver"},
    ) as client:
        # 1. Explicit Content-Length > limit -> 413 CONTENT_TOO_LARGE
        r_big = await client.post(
            "/api/guest/runs",
            headers={"Idempotency-Key": "big-1", "X-Guest-Session-Id": str(uuid4())},
            content=b'{"x":"' + b"a" * 2048 + b'"}',
        )
        assert r_big.status_code == 413
        assert r_big.json()["error"]["code"] == "CONTENT_TOO_LARGE"

        # 2. Chunked stream without Content-Length exceeding limit -> 413 CONTENT_TOO_LARGE
        async def chunked_body():
            yield b'{"x":"'
            for _ in range(10):
                yield b"b" * 200
            yield b'"}'

        r_chunked = await client.post(
            "/api/guest/runs",
            headers={"Idempotency-Key": "big-2", "X-Guest-Session-Id": str(uuid4())},
            content=chunked_body(),
        )
        assert r_chunked.status_code == 413
        assert r_chunked.json()["error"]["code"] == "CONTENT_TOO_LARGE"


def test_rate_limit_guest_ip_excludes_422_409_replay_and_health_exempt(tmp_path: Path):
    clock = _FakeClock()
    limiter = InMemorySlidingWindowRateLimiter(max_keys=100, clock=clock)
    cfg = load_config(
        {
            "SCHEDULING_RL_GUEST_RUN_PER_10MIN": "2",
            "SCHEDULING_RL_GUEST_RUN_PER_HOUR": "10",
            "SCHEDULING_RL_AUTH_RUN_PER_MIN": "1",
            "SCHEDULING_RL_READ_GUEST_PER_MIN": "300",
        }
    )
    app = create_app(tmp_path / "rl.sqlite3", start_executor=False, rate_limiter=limiter, config=cfg)
    valid_cfg = _make_schedule_month_config(month="2030-07", staff1_name="限流測試", mon_a_target=2)
    missing_cfg = deepcopy(valid_cfg)
    missing_cfg["requests"] = []

    with TestClient(app) as client:
        sid = str(uuid4())
        # Two 422 validation errors do NOT deduct core quota
        for i in range(2):
            r422 = client.post(
                "/api/guest/runs",
                headers={"Idempotency-Key": f"bad-{i}", "X-Guest-Session-Id": sid},
                json={"configuration": {"bad": True}},
            )
            assert r422.status_code == 422

        # One 409 missing-requests confirmation does NOT deduct core quota
        r409 = client.post(
            "/api/guest/runs",
            headers={"Idempotency-Key": "miss-1", "X-Guest-Session-Id": sid},
            json={"configuration": missing_cfg},
        )
        assert r409.status_code == 409
        assert r409.json()["error"]["code"] == "MISSING_REQUESTS_CONFIRMATION_REQUIRED"

        # Two genuine 202 runs succeed (rotating X-Guest-Session-Id after clearing first)
        r_ok1 = client.post(
            "/api/guest/runs",
            headers={"Idempotency-Key": "ok-1", "X-Guest-Session-Id": sid},
            json={"configuration": valid_cfg},
        )
        assert r_ok1.status_code == 202
        # Replay of ok-1 does NOT consume second slot
        r_rep1 = client.post(
            "/api/guest/runs",
            headers={"Idempotency-Key": "ok-1", "X-Guest-Session-Id": sid},
            json={"configuration": valid_cfg},
        )
        assert r_rep1.status_code == 202
        assert r_rep1.json()["data"]["runId"] == r_ok1.json()["data"]["runId"]

        # Clear session so IP is free, then use a brand-new X-Guest-Session-Id
        sid2 = str(uuid4())
        client.post("/api/guest/session/clear", headers={"X-Guest-Session-Id": sid})
        r_ok2 = client.post(
            "/api/guest/runs",
            headers={"Idempotency-Key": "ok-2", "X-Guest-Session-Id": sid2},
            json={"configuration": valid_cfg},
        )
        assert r_ok2.status_code == 202

        # Replay of ok-2 STILL succeeds even though quota is now full (2/2)
        r_rep2 = client.post(
            "/api/guest/runs",
            headers={"Idempotency-Key": "ok-2", "X-Guest-Session-Id": sid2},
            json={"configuration": valid_cfg},
        )
        assert r_rep2.status_code == 202

        # Rotating to sid3 hits 429 RATE_LIMITED by client IP!
        client.post("/api/guest/session/clear", headers={"X-Guest-Session-Id": sid2})
        r_429 = client.post(
            "/api/guest/runs",
            headers={"Idempotency-Key": "ok-3", "X-Guest-Session-Id": str(uuid4())},
            json={"configuration": valid_cfg},
        )
        assert r_429.status_code == 429
        assert r_429.json()["error"]["code"] == "RATE_LIMITED"
        assert int(r_429.headers["retry-after"]) >= 1

        # Authenticated clinic is unaffected by guest IP limit
        token = bind_session_for_workspace(app.state.repository.path, email="clinic@ok.tw")
        client.cookies.set(SESSION_COOKIE_NAME, token)
        client.headers["Origin"] = "http://testserver"
        saved = client.put(
            "/api/configuration",
            headers={"Idempotency-Key": "cfg-a"},
            json={"baseConfigurationId": None, "configuration": valid_cfg},
        )
        r_auth = client.post(
            "/api/runs",
            headers={"Idempotency-Key": "auth-1"},
            json={"configurationId": saved.json()["data"]["configurationId"]},
        )
        assert r_auth.status_code == 202

        # Health probes are exempt from rate limiting
        for _ in range(10):
            assert client.get("/healthz").status_code == 200
            assert client.get("/readyz").status_code == 200


# ---------------------------------------------------------------------------
# Live PostgreSQL 16 queue helper parity check
# ---------------------------------------------------------------------------


def test_queue_postgres_helpers_and_service_busy_parity():
    if not TEST_DATABASE_URL:
        pytest.skip("TEST_DATABASE_URL not set; skipping live PostgreSQL queue parity test")
    _reset_pg_tables(TEST_DATABASE_URL)
    pg_repo = PostgresRepository(TEST_DATABASE_URL, direct_url=TEST_DATABASE_URL)
    try:
        ws_a = pg_repo.workspace()
        ws_b = str(uuid4())
        ws_c = str(uuid4())
        now = datetime.now(UTC)
        with pg_repo._pool.connection() as conn:
            conn.execute("INSERT INTO workspaces (id, kind, created_at) VALUES (%s, 'ACCOUNT', %s)", (ws_b, now))
            conn.execute("INSERT INTO workspaces (id, kind, created_at) VALUES (%s, 'ACCOUNT', %s)", (ws_c, now))

        base_cfg = _make_schedule_month_config(month="2030-08", staff1_name="PG佇列", mon_a_target=2)
        saved_a = pg_repo.save(ws_a, Configuration.model_validate(base_cfg), None, "pgq-a")
        saved_b = pg_repo.save(ws_b, Configuration.model_validate(_remap_staff_ids(base_cfg)), None, "pgq-b")
        saved_c = pg_repo.save(ws_c, Configuration.model_validate(_remap_staff_ids(base_cfg)), None, "pgq-c")

        replay_flags: list[bool] = []
        r1 = pg_repo.create_run(
            ws_a, configuration_id=saved_a["configurationId"], key="k1", max_queued=2, replay_tracker=replay_flags
        )
        assert replay_flags == [False]
        r1_rep = pg_repo.create_run(
            ws_a, configuration_id=saved_a["configurationId"], key="k1", max_queued=2, replay_tracker=replay_flags
        )
        assert replay_flags == [True]
        r2 = pg_repo.create_run(
            ws_b, configuration_id=saved_b["configurationId"], key="k2", max_queued=2, replay_tracker=replay_flags
        )
        assert replay_flags == [False]
        assert r1_rep["runId"] == r1["runId"]
        assert pg_repo.has_run_idempotency(ws_a, "run_create", "k1") is True
        assert pg_repo.has_run_idempotency(ws_a, "run_create", "missing") is False
        assert pg_repo.count_queued_runs() == 2
        assert pg_repo.get_queued_position(ws_a, r1["runId"]) == 0
        assert pg_repo.get_queued_position(ws_b, r2["runId"]) == 1

        with pytest.raises(Conflict) as busy:
            pg_repo.create_run(ws_c, configuration_id=saved_c["configurationId"], key="k3", max_queued=2)
        assert busy.value.code == "SERVICE_BUSY"
    finally:
        pg_repo.close()

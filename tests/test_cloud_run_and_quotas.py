from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from scheduling.api import create_app
from scheduling.auth import SESSION_COOKIE_NAME
from scheduling.cloud_run import FakeJobDispatcher
from scheduling.config import load_config
from scheduling.contracts import Configuration
from scheduling.guest_worker import app as guest_app
from scheduling.job_worker import drain
from scheduling.repository import Conflict, Repository, create_repository
from scheduling.turnstile import FakeTurnstileVerifier
from tests.conftest import bind_session_for_workspace
from tests.test_execute_saved_month import _make_legal_month_config
from tests.test_postgres_repository import _require_pg_url, _reset_pg_tables
from tests.test_priority_queue_and_rate_limit import _remap_staff_ids


def save(repo, scope):
    cfg = Configuration.model_validate(_remap_staff_ids(_make_legal_month_config()))
    return repo.save(scope, cfg, None, str(uuid4()))["configurationId"]


@pytest.mark.parametrize("postgres", [False, True])
def test_quota_and_lease_contract(postgres, tmp_path):
    if postgres:
        url = _require_pg_url()
        _reset_pg_tables(url)
        repo = create_repository(database_url=url, database_url_direct=url)
    else:
        repo = Repository(tmp_path / "quota.db")
    try:
        scope = repo.workspace()
        cid = save(repo, scope)
        cfg = replace(load_config({}), max_runs_per_workspace_day=1)

        def create(key, limits=cfg):
            return repo.create_run(scope, configuration_id=cid, key=key, budget_ms=5000,
                                   seed=1, quota_config=limits)["runId"]

        rid = create("first")
        assert create("first") == rid
        repo.claim_next_queued_run()
        assert repo.touch_run_heartbeat(scope, rid)
        assert not repo.reclaim_stale_running_runs()
        old = datetime.now(UTC) - timedelta(minutes=3)
        repo._write_quota(lambda db: repo._sql(db, "UPDATE runs SET heartbeat_at=?", old))
        assert repo.reclaim_stale_running_runs() == 1
        assert repo.get_run(scope, rid)["error"]["code"] == "WORKER_LEASE_EXPIRED"
        rid = create("second")
        repo.claim_next_queued_run()
        repo.transition_run_state(scope, rid, expected_states=["RUNNING"], new_state="COMPLETED",
                                  outcome="INFEASIBLE")
        assert create("second") == rid
        with pytest.raises(Conflict, match="QUOTA_EXCEEDED"):
            create("third")
        with pytest.raises(Conflict, match="QUOTA_EXCEEDED"):
            create("fourth", replace(cfg, max_runs_per_workspace_day=10, max_runs_per_workspace_month=1))
        with pytest.raises(Conflict, match="SYSTEM_DAILY_QUOTA_REACHED"):
            create("fifth", replace(cfg, max_runs_per_workspace_day=10, global_max_auth_runs_per_day=2))
        with ThreadPoolExecutor(4) as pool:
            days = list(pool.map(repo.reserve_guest_quota, [2] * 6))
        assert days.count(None) == 4
        day = next(d for d in days if d)
        repo.release_guest_quota(day)
        assert repo.reserve_guest_quota(2) == day
        def claim(_):
            try:
                return repo.reserve_guest_quota(4, "same-request")
            except Conflict as exc:
                assert exc.code == "GUEST_REQUEST_ALREADY_SUBMITTED"
                return None
        with ThreadPoolExecutor(4) as pool:
            assert list(pool.map(claim, range(4))).count(day) == 1
    finally:
        if postgres:
            repo.close()


def test_dispatch_replay_repair_and_startup(tmp_path):
    cfg = replace(load_config({}), executor_mode="cloud_run_job", global_max_auth_runs_per_day=1)
    jobs = FakeJobDispatcher(False)
    path = tmp_path / "app.db"
    app = create_app(path, config=cfg, dispatcher=jobs)
    with TestClient(app) as client:
        assert app.state.executor is None
        assert client.get("/readyz").status_code == 200
        repo = app.state.repository
        scope = repo.workspace()
        client.cookies.set(SESSION_COOKIE_NAME, bind_session_for_workspace(path))
        client.headers["Origin"] = "http://testserver"
        body = {"configurationId": save(repo, scope)}
        def submit(key):
            return client.post("/api/runs", headers={"Idempotency-Key": key}, json=body)
        result = submit("first")
        assert result.status_code == 202, result.text
        assert submit("first").status_code == 202
        assert jobs.calls == 1
        rid = result.json()["data"]["runId"]
        old = (datetime.now(UTC) - timedelta(seconds=20)).isoformat()
        with repo.connect() as db:
            db.execute("UPDATE runs SET created_at=?", (old,))
            db.execute("UPDATE solver_dispatch_state SET last_dispatched_at=?", (old,))
        jobs.success = True
        assert client.get(f"/api/runs/{rid}").status_code == 200
        assert client.get(f"/api/runs/{rid}").status_code == 200
        assert jobs.calls == 2
        repo.claim_next_queued_run()
        with TestClient(create_app(path, config=cfg)):
            assert repo.get_run(scope, rid)["jobState"] == "RUNNING"
        repo.transition_run_state(scope, rid, expected_states=["RUNNING"], new_state="COMPLETED",
                                  outcome="INFEASIBLE")
        assert submit("over").json()["error"]["code"] == "SYSTEM_DAILY_QUOTA_REACHED"


def test_job_worker_bounded_drain(tmp_path):
    repo = Repository(tmp_path / "job.db")
    rows = []
    for scope in [repo.workspace(), str(uuid4())]:
        with repo.connect() as db:
            db.execute("INSERT OR IGNORE INTO workspaces VALUES (?, 'ACCOUNT', ?)", (scope, datetime.now(UTC).isoformat()))
        receipt = repo.create_run(scope, configuration_id=save(repo, scope), key="job", seed=0, budget_ms=10000)
        rows.append((scope, receipt["runId"]))
    assert drain(repo, soft_budget_sec=0) == 0
    assert drain(repo) == 2
    for scope, rid in rows:
        final = repo.get_run(scope, rid)
        assert final["hasFinalSolution"], final["error"]
        assert repo.get_report_by_result(scope, final["resultId"])["hasHtml"]


def test_guest_turnstile_refund_and_sync(tmp_path):
    cfg = replace(load_config({}), guest_worker_url="https://guest.example", turnstile_site_key="site",
                  turnstile_secret_key="secret", global_max_guest_runs_per_day=1)
    verifier = FakeTurnstileVerifier(False)
    calls = []
    def forward(url, body, request_key):
        assert "turnstileToken" not in body
        calls.append(url)
        if len(calls) == 1:
            raise TimeoutError()
        with TestClient(guest_app) as worker:
            response = worker.post("/_internal/guest-solve", headers={"Idempotency-Key": request_key}, json=body)
            assert response.headers["cache-control"] == "no-store"
            return response.json()

    app = create_app(tmp_path / "guest.db", config=cfg, guest_forwarder=forward, turnstile_verifier=verifier)
    with TestClient(app) as client:
        me = client.get("/api/auth/me")
        assert me.json()["data"]["features"]["guestSyncMode"]
        assert "challenges.cloudflare.com" in client.get("/").headers["content-security-policy"]
        def submit(budget=10000):
            return client.post("/api/guest/runs", headers={"Idempotency-Key": str(uuid4()),
                "X-Guest-Session-Id": str(uuid4())}, json={"configuration": _make_legal_month_config(),
                "budgetMs": budget, "turnstileToken": "test"})
        assert submit(45001).status_code == 422
        assert submit().status_code == 403
        assert not calls
        verifier.success = True
        assert submit().headers["retry-after"] == "30"
        result = submit()
        assert result.status_code == 200, result.text
        assert result.json()["data"]["runView"]["hasFinalSolution"]
        assert result.json()["data"]["reportHtml"]
        assert submit().json()["error"]["code"] == "SYSTEM_DAILY_QUOTA_REACHED"
        with app.state.repository.connect() as db:
            assert db.execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 0
            assert db.execute("SELECT guest_runs FROM daily_usage_counters").fetchone()[0] == 1


def test_dispatch_limit_and_job_worker_failure_recovery(tmp_path):
    repo = Repository(tmp_path / "claim.db")
    scope = repo.workspace()
    cid = save(repo, scope)
    rid = repo.create_run(scope, configuration_id=cid, key="queued", seed=0, budget_ms=5000)["runId"]
    with ThreadPoolExecutor(4) as pool:
        assert sum(pool.map(repo.reserve_dispatch, [2] * 4)) == 2
    assert drain(repo, worker_target=_exit_without_result) == 1
    failed = repo.get_run(scope, rid)
    assert failed["jobState"] == "FAILED"
    assert failed["outcome"] == "INTERNAL_ERROR"
    assert repo.create_run(scope, configuration_id=cid, key="retry", seed=1, budget_ms=5000)


def _exit_without_result(payload, event_queue):
    return


def test_guest_service_isolation():
    import subprocess
    import sys

    subprocess.run([sys.executable, "-c", """
import sys
from scheduling.guest_worker import app
assert {r.path for r in app.routes} == {'/healthz', '/_internal/guest-solve'}
assert not {'sqlite3', 'psycopg', 'scheduling.repository', 'scheduling.pg_repository'} & sys.modules.keys()
"""], check=True)


def test_dispatch_metadata_and_guest_identity(monkeypatch):
    import httpx
    from scheduling.cloud_run import CloudRunJobDispatcher, forward_guest

    requests = []
    def get(url, **kwargs):
        assert kwargs["headers"]["Metadata-Flavor"] == "Google"
        request = httpx.Request("GET", url)
        if url.endswith("/identity"):
            assert kwargs["params"] == {"audience": "https://guest.test"}
            return httpx.Response(200, request=request, text="id")
        assert url.endswith("/token")
        return httpx.Response(200, request=request, json={"access_token": "oauth"})

    def post(url, **kwargs):
        if url.endswith("guest-solve"):
            assert kwargs["headers"]["Idempotency-Key"] == "key"
        requests.append((url, kwargs["headers"]["Authorization"]))
        return httpx.Response(200, request=httpx.Request("POST", url), json={"ok": True})

    monkeypatch.setattr(httpx, "get", get)
    monkeypatch.setattr(httpx, "post", post)
    assert CloudRunJobDispatcher(load_config({"SCHEDULING_CLOUD_RUN_PROJECT": "clinic"})).dispatch_solver_job()
    assert forward_guest("https://guest.test", {}, "key") == {"ok": True}
    assert requests == [
        ("https://run.googleapis.com/v2/projects/clinic/locations/asia-east1/jobs/clinic-solver:run", "Bearer oauth"),
        ("https://guest.test/_internal/guest-solve", "Bearer id"),
    ]


@pytest.mark.parametrize("key", ["SITE", "SECRET"])
def test_partial_turnstile_fails_closed(key):
    with pytest.raises(ValueError, match="TURNSTILE"):
        load_config({"SCHEDULING_GUEST_WORKER_URL": "https://guest.test",
                     f"CLOUDFLARE_TURNSTILE_{key}_KEY": "configured"})


def test_sync_guest_retry_across_instances_and_timeout(tmp_path):
    cfg = replace(load_config({}), guest_worker_url="https://guest.test", rl_guest_run_per_10min=20)
    path = tmp_path / "retry.db"
    calls = []

    def forward(url, payload, key):
        calls.append(key)
        if len(calls) == 2:
            raise TimeoutError()
        return {"runView": {"runId": "result"}, "reportHtml": "private"}

    headers = {"Idempotency-Key": "original", "X-Guest-Session-Id": str(uuid4())}
    body = {"configuration": _make_legal_month_config()}
    app = create_app(path, config=cfg, guest_forwarder=forward)
    with TestClient(app) as client:
        def post(**extra):
            return client.post("/api/guest/runs", headers=headers, json={**body, **extra})

        first = post()
        assert first.status_code == 200 and first.headers["cache-control"] == "no-store"
        replay = post(turnstileToken="changed")
        assert replay.content == first.content and replay.headers["cache-control"] == "no-store"
        assert post(seed=1).json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"
        with TestClient(create_app(path, config=cfg, guest_forwarder=forward)) as other:
            res = other.post("/api/guest/runs", headers=headers, json=body)
            assert res.status_code == 409 and res.json()["error"]["code"] == "GUEST_REQUEST_ALREADY_SUBMITTED"
        client.post("/api/guest/session/clear", headers=headers)
        assert post().status_code == 409
        headers["Idempotency-Key"] = "timeout"
        assert post().status_code == 503
        assert post().status_code == 409
        assert len(set(calls)) == len(calls) == 2
        with app.state.repository.connect() as db:
            assert db.execute("SELECT guest_runs FROM daily_usage_counters").fetchone()[0] == 1
            assert {r[0] for r in db.execute("SELECT request_digest FROM guest_request_claims")} == set(calls)


@pytest.mark.parametrize("bound", ["count", "time"])
def test_job_worker_dispatches_successor_without_browser(tmp_path, bound, monkeypatch):
    repo = Repository(tmp_path / "successor.db")
    jobs = FakeJobDispatcher()
    second = str(uuid4())
    with repo.connect() as db:
        db.execute("INSERT INTO workspaces VALUES (?, 'ACCOUNT', ?)", (second, datetime.now(UTC).isoformat()))
    for scope in (repo.workspace(), second):
        repo.create_run(scope, configuration_id=save(repo, scope), key="job", seed=0, budget_ms=10000)
    if bound == "time":
        ticks = iter([0, 1, 181])
        monkeypatch.setattr("scheduling.job_worker.monotonic", lambda: next(ticks, 182))
    limits = {"max_runs_per_job": 1} if bound == "count" else {"soft_budget_sec": 180}
    assert drain(repo, dispatcher=jobs, worker_target=_exit_without_result, **limits) == 1
    assert jobs.calls == 1 and repo.count_queued_runs() == 1
    assert drain(repo, dispatcher=jobs, worker_target=_exit_without_result, max_runs_per_job=1) == 1
    assert jobs.calls == 1 and repo.count_queued_runs() == 0

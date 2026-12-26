from __future__ import annotations

import asyncio
from copy import deepcopy
import sqlite3
from uuid import uuid4

import httpx
import pytest

from scheduling.api import create_app
from scheduling.contracts import Configuration
from scheduling.ephemeral import EphemeralGuestStore
from scheduling.repository import Conflict, Repository
from scheduling.runner import RunExecutor


def _minimal_guest_config(artificial: dict, *, month: str = "2027-01") -> dict:
    del artificial
    from tests.test_execute_saved_month import _make_legal_month_config

    return _make_legal_month_config(month=month)


def test_guest_store_isolation_ttl_and_clear(artificial):
    now = [100.0]
    store = EphemeralGuestStore(ttl_seconds=60.0, max_sessions=2, clock=lambda: now[0])
    cfg = Configuration.model_validate(_minimal_guest_config(artificial))

    sid_a = str(uuid4())
    sid_b = str(uuid4())
    sid_c = str(uuid4())

    run_a = store.create_guest_run(sid_a, configuration_model=cfg, key="k1")
    # Concurrent active run limit per guest session
    with pytest.raises(Conflict) as exc_info:
        store.create_guest_run(sid_a, configuration_model=cfg, key="k2")
    assert exc_info.value.code == "GUEST_CONCURRENT_RUN_LIMIT"

    # Isolation between guest sessions
    assert store.get_run(sid_a, run_a["runId"]) is not None
    assert store.get_run(sid_b, run_a["runId"]) is None

    # Mark run_a terminal so TTL & LRU eviction can reclaim it
    claimed = store.claim_next_queued_run()
    assert claimed is not None
    store.transition_run_state(
        sid_a,
        run_a["runId"],
        expected_states=("RUNNING",),
        new_state="COMPLETED",
        outcome="NO_SOLUTION_FOUND",
    )

    now[0] += 10.0
    run_b = store.create_guest_run(sid_b, configuration_model=cfg, key="kb1")
    assert store.session_count() == 2

    # Max sessions = 2 evicts oldest idle session (sid_a) when sid_c enters
    now[0] += 10.0
    store.create_guest_run(sid_c, configuration_model=cfg, key="kc1")
    assert store.get_run(sid_a, run_a["runId"]) is None
    assert store.get_run(sid_b, run_b["runId"]) is not None

    # Clear session removes immediately and returns active run IDs
    active = store.clear_session(sid_b)
    assert run_b["runId"] in active
    assert store.get_run(sid_b, run_b["runId"]) is None

    # TTL eviction after idle
    claimed_c = store.claim_next_queued_run()
    assert claimed_c is not None
    store.transition_run_state(
        sid_c,
        claimed_c[1]["runId"],
        expected_states=("RUNNING",),
        new_state="COMPLETED",
        outcome="NO_SOLUTION_FOUND",
    )
    now[0] += 61.0
    assert store.prune_expired() == 1
    assert store.session_count() == 0


def test_guest_runner_zero_sqlite_writes(tmp_path, artificial):
    db_path = tmp_path / "guest_zero.sqlite3"
    repo = Repository(db_path)
    guest_store = EphemeralGuestStore()
    executor = RunExecutor(repo, ephemeral_store=guest_store)
    executor.start()
    try:
        sid = str(uuid4())
        cfg = Configuration.model_validate(_minimal_guest_config(artificial, month="2027-01"))
        run = guest_store.create_guest_run(sid, configuration_model=cfg, key="guest-solve-1", budget_ms=15_000)
        executor.notify()

        import time
        deadline = time.monotonic() + 20.0
        final_run = None
        while time.monotonic() < deadline:
            final_run = guest_store.get_run(sid, run["runId"])
            if final_run and final_run["jobState"] in ("COMPLETED", "FAILED", "INTERRUPTED"):
                break
            time.sleep(0.05)

        assert final_run is not None
        assert final_run["jobState"] == "COMPLETED"
        assert final_run["outcome"] == "SOLVED"
        assert final_run["hasFinalSolution"] is True
    finally:
        executor.stop()

    # Verify ZERO rows written to any SQLite persistence table
    with sqlite3.connect(db_path) as db:
        for table in ("clinic_settings", "monthly_leaves", "configuration_versions", "runs", "run_results", "reports", "deliveries"):
            assert db.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0


@pytest.mark.anyio
async def test_guest_api_full_flow_clear_and_delivery_denied(tmp_path, artificial):
    db_path = tmp_path / "guest_api.sqlite3"
    app = create_app(db_path, start_executor=True)
    cfg = _minimal_guest_config(artificial, month="2027-01")
    guest_sid = str(uuid4())
    other_guest_sid = str(uuid4())

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            # Missing requests confirmation still works for guests
            cfg_missing = deepcopy(cfg)
            cfg_missing["requests"] = []
            resp_missing = await client.post(
                "/api/guest/runs",
                headers={"Idempotency-Key": "g-miss-1", "X-Guest-Session-Id": guest_sid},
                json={"configuration": cfg_missing, "budgetMs": 15_000},
            )
            assert resp_missing.status_code == 409
            assert resp_missing.json()["error"]["code"] == "MISSING_REQUESTS_CONFIRMATION_REQUIRED"

            # Launch guest run with submitted requests
            resp = await client.post(
                "/api/guest/runs",
                headers={"Idempotency-Key": "g-ok-1", "X-Guest-Session-Id": guest_sid},
                json={"configuration": cfg, "budgetMs": 15_000},
            )
            assert resp.status_code == 202
            run_id = resp.json()["data"]["runId"]

            # Poll until solved
            run_view = None
            for _ in range(200):
                poll = await client.get(f"/api/runs/{run_id}", headers={"X-Guest-Session-Id": guest_sid})
                assert poll.status_code == 200
                run_view = poll.json()["data"]
                if run_view["jobState"] in ("COMPLETED", "FAILED", "INTERRUPTED"):
                    break
                await asyncio.sleep(0.05)

            assert run_view is not None
            assert run_view["outcome"] == "SOLVED"
            assert run_view["hasFinalSolution"] is True

            # Report is auto-built in RAM and readable by this guest session
            rep_resp = await client.post(f"/api/runs/{run_id}/report", headers={"X-Guest-Session-Id": guest_sid})
            assert rep_resp.status_code == 200
            report_id = rep_resp.json()["data"]["reportId"]
            html_resp = await client.get(f"/api/reports/{report_id}", headers={"X-Guest-Session-Id": guest_sid})
            assert html_resp.status_code == 200
            assert "2027-01 月診所排班報告" in html_resp.text

            # Another guest session cannot access run or report
            assert (
                await client.get(f"/api/runs/{run_id}", headers={"X-Guest-Session-Id": other_guest_sid})
            ).status_code == 404
            assert (
                await client.get(f"/api/reports/{report_id}", headers={"X-Guest-Session-Id": other_guest_sid})
            ).status_code == 404

            # Under default-off email delivery, FEATURE_DISABLED is checked FIRST (403)
            deliv = await client.post(
                f"/api/reports/{report_id}/deliveries",
                headers={"Idempotency-Key": "g-deliv-1", "X-Guest-Session-Id": guest_sid},
                json={"recipient": "test@example.com"},
            )
            assert deliv.status_code == 403
            assert deliv.json()["error"]["code"] == "FEATURE_DISABLED"

            # Clear via JSON body (simulating navigator.sendBeacon on tab close)
            cleared = await client.post("/api/guest/session/clear", json={"guestSessionId": guest_sid})
            assert cleared.status_code == 200
            assert (await client.get(f"/api/runs/{run_id}", headers={"X-Guest-Session-Id": guest_sid})).status_code == 404
            assert (await client.get(f"/api/reports/{report_id}", headers={"X-Guest-Session-Id": guest_sid})).status_code == 404

    # When email delivery IS enabled, guests are still denied with 401 AUTH_REQUIRED
    app_email_on = create_app(tmp_path / "guest_email_on.sqlite3", start_executor=False, email_delivery_enabled=True)
    async with app_email_on.router.lifespan_context(app_email_on):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app_email_on), base_url="http://test"
        ) as client_on:
            deliv_on = await client_on.post(
                f"/api/reports/{uuid4()}/deliveries",
                headers={"Idempotency-Key": "g-deliv-on", "X-Guest-Session-Id": guest_sid},
                json={"recipient": "test@example.com"},
            )
            assert deliv_on.status_code == 401
            assert deliv_on.json()["error"]["code"] == "AUTH_REQUIRED"

    with sqlite3.connect(db_path) as db:
        for table in ("clinic_settings", "monthly_leaves", "configuration_versions", "runs", "run_results", "reports", "deliveries"):
            assert db.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0

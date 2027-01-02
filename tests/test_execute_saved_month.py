"""TDD acceptance tests for 3.2 execute-saved-month (T10 missing-request confirmation, T18 HTTP/worker/recovery)."""

from __future__ import annotations

from copy import deepcopy
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import time
from uuid import uuid4

from fastapi.testclient import TestClient
from tests.conftest import authenticated_client
import pytest

from scheduling.api import create_app
from scheduling.backfill import freeze_normal_snapshot
from scheduling.contracts import Configuration
from scheduling.repository import Repository
from scheduling.snapshots import serialize_normal_snapshot
from scheduling.solver import optimize_normal_month
from tests.conftest import uid


# ---------------------------------------------------------------------------
# Helpers: fast artificial months & real spawn test workers
# ---------------------------------------------------------------------------


def _make_legal_month_config(
    *,
    month: str = "2026-11",
    unsubmitted_indices: tuple[int, ...] = (),
) -> dict:
    """Fast, legal 2-FT artificial month that solves to 19/19 proven OPTIMAL in <1s."""
    s_a, s_c = uid(101), uid(103)
    r_main, r_fixed = uid(201), uid(202)
    staff_ids = [uid(301), uid(302)]

    open_weekdays = [1, 2, 3, 4, 5]
    weekly_open = [{"weekday": wd, "shiftIds": [s_a, s_c]} for wd in open_weekdays]
    fixed_role_open = [{"weekday": 1, "shiftIds": [s_a]}]

    slots = []
    for wd in open_weekdays:
        for sid in (s_a, s_c):
            slots.append(
                {
                    "weekday": wd,
                    "shiftId": sid,
                    "targetCount": 1,
                    "minimumFullTime": 1,
                    "maximumCount": 2,
                    "roleId": r_main,
                }
            )
    slots.append(
        {
            "weekday": 1,
            "shiftId": s_a,
            "targetCount": 1,
            "minimumFullTime": 1,
            "maximumCount": 1,
            "roleId": r_fixed,
        }
    )

    requests = []
    for idx, sid in enumerate(staff_ids):
        if idx in unsubmitted_indices:
            requests.append({"staffId": sid, "submissionState": "NOT_SUBMITTED", "days": []})
        else:
            requests.append({"staffId": sid, "submissionState": "SUBMITTED", "days": []})

    names = ["王小明", "林美華"]
    return {
        "schemaVersion": 1,
        "calendar": {"timezone": "Asia/Taipei", "closedWeekdays": [0, 6], "weeklyOpen": weekly_open},
        "shifts": [
            {"shiftId": s_a, "name": "A班", "startTime": "08:00", "endTime": "12:00", "paidMinutes": 240},
            {"shiftId": s_c, "name": "C班", "startTime": "18:00", "endTime": "22:00", "paidMinutes": 240},
        ],
        "roles": [
            {"roleId": r_main, "name": "骨科", "weeklyOpen": deepcopy(weekly_open)},
            {"roleId": r_fixed, "name": "特診", "weeklyOpen": deepcopy(fixed_role_open)},
        ],
        "coverage": {"countingMode": "INDEPENDENT", "slots": slots, "dailyDistinctMinimums": []},
        "staff": [
            {
                "staffId": sid,
                "employeeNumber": None,
                "name": names[idx],
                "employmentType": "FT",
                "roleIds": [r_main, r_fixed] if idx == 0 else [r_main],
                "availableWeekly": deepcopy(weekly_open),
            }
            for idx, sid in enumerate(staff_ids)
        ],
        "fixedAssignments": [
            {
                "templateId": uid(401),
                "weekday": 1,
                "shiftId": s_a,
                "roleId": r_fixed,
                "staffId": staff_ids[0],
                "allowSubstitution": False,
            }
        ],
        "requests": requests,
        "period": {"month": month, "closedDates": []},
        "mode": "COMFORT",
        "roleBindings": {"extraRoleIds": [r_main], "specialPairRoleId": None},
        "comfortPolicy": {
            "applicableWeekdays": [1, 2, 3, 4, 5],
            "acTarget": 2,
            "otherLateTarget": 0,
            "earlyTarget": 1,
            "patternMapping": {
                "late": [[s_a, s_c], [s_c]],
                "early": [[s_a]],
                "combination": [s_a, s_c],
                "other": [],
            },
        },
        "presentation": {
            "roleTextColors": {r_main: "#1D4ED8", r_fixed: "#7C3AED"},
            "sourceColors": {
                "NORMAL": "#111827",
                "EXTRA": "#C2410C",
                "PERSONAL_REST": "#475569",
                "SYSTEM_REST": "#0369A1",
                "FIXED_CLOSED": "#6B7280",
            },
        },
    }


def _make_infeasible_month_config(month: str = "2026-11") -> dict:
    """Artificial month requiring minimumFullTime=2 on r_fixed while only 1 FT has r_fixed qualification."""
    cfg = _make_legal_month_config(month=month)
    for slot in cfg["coverage"]["slots"]:
        if slot["roleId"] == uid(202):
            slot["targetCount"] = 2
            slot["minimumFullTime"] = 2
            slot["maximumCount"] = 2
    return cfg


def _poll_until_terminal(client: TestClient, run_id: str, *, timeout: float = 30.0) -> dict:
    deadline = time.monotonic() + timeout
    last = None
    attempts = 0
    while time.monotonic() < deadline:
        resp = client.get(f"/api/runs/{run_id}")
        assert resp.status_code == 200, resp.text
        last = resp.json()["data"]
        if last["jobState"] in ("COMPLETED", "FAILED", "INTERRUPTED"):
            return last
        attempts += 1
        time.sleep(0.1 if attempts <= 5 else 0.5)
    raise AssertionError(f"Run {run_id} did not reach terminal state within {timeout}s; last={last}")


def _save_via_api(client: TestClient, config: dict, *, key: str, base_id: str | None = None) -> dict:
    resp = client.put(
        "/api/configuration",
        headers={"Idempotency-Key": key},
        json={"baseConfigurationId": base_id, "configuration": config},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["data"]


# ---------------------------------------------------------------------------
# Spawn-safe test worker targets (must be top-level importable functions!)
# ---------------------------------------------------------------------------


def worker_checkpoint_then_crash(payload: dict, event_queue) -> None:
    """Real spawn child: computes genuine verified NormalSnapshot, emits checkpoint, then exits abnormally."""
    input_snapshot = payload["inputSnapshot"]
    seed = int(payload["seed"])
    res = optimize_normal_month(
        input_snapshot["configuration"],
        policy=input_snapshot["effectivePolicy"],
        seed=seed,
        total_budget_seconds=15.0,
        stop_after_layer=0,
    )
    assert res.status in ("OPTIMAL", "FEASIBLE")
    normal_snapshot = freeze_normal_snapshot(
        res.month_input,
        res.actual_assignments,
        res.virtual_assignments,
        role_closures=res.role_closures,
        substitution_needs=res.substitution_needs,
        proven_prefix=res.proven_prefix,
        saturday_pair_proven=res.saturday_pair_proven,
    )
    solver_info = {
        "status": res.status,
        "stopReason": res.stop_reason,
        "proofScope": res.proof_scope,
        "provenPrefix": res.proven_prefix,
        "saturdayPairProven": res.saturday_pair_proven,
    }
    normal_payload = serialize_normal_snapshot(res.month_input, normal_snapshot, solver_info=solver_info)
    event_queue.put(
        {
            "type": "normal_checkpoint",
            "normalPayload": normal_payload,
            "solverInfo": solver_info,
            "progress": {
                "phase": "NORMAL",
                "elapsedMs": 120,
                "attemptNumber": len(res.pre_rest_attempts),
                "objectiveStage": "LAYER_0_FEASIBLE",
                "provenPrefix": res.proven_prefix,
                "stopReason": res.stop_reason,
            },
        }
    )
    time.sleep(0.25)
    os._exit(13)


def worker_tampered_normal_checkpoint(payload: dict, event_queue) -> None:
    """Real spawn child: emits a tampered NormalSnapshot so independent verification must reject it."""
    input_snapshot = payload["inputSnapshot"]
    seed = int(payload["seed"])
    res = optimize_normal_month(
        input_snapshot["configuration"],
        policy=input_snapshot["effectivePolicy"],
        seed=seed,
        total_budget_seconds=15.0,
        stop_after_layer=0,
    )
    assert res.status in ("OPTIMAL", "FEASIBLE")
    normal_snapshot = freeze_normal_snapshot(
        res.month_input,
        res.actual_assignments,
        res.virtual_assignments,
        role_closures=res.role_closures,
        substitution_needs=res.substitution_needs,
        proven_prefix=res.proven_prefix,
        saturday_pair_proven=res.saturday_pair_proven,
    )
    normal_payload = serialize_normal_snapshot(res.month_input, normal_snapshot)
    # Tamper actualAssignments by dropping the first assignment (breaks hard coverage/metrics verification!)
    normal_payload["actualAssignments"] = normal_payload["actualAssignments"][1:]
    event_queue.put(
        {
            "type": "normal_checkpoint",
            "normalPayload": normal_payload,
            "solverInfo": {"status": "FEASIBLE", "stopReason": "PARTIAL_PREFIX_STOPPED"},
            "progress": {"phase": "NORMAL", "provenPrefix": 0},
        }
    )


def worker_emit_feasible_partial(payload: dict, event_queue) -> None:
    """Real spawn child: stops after layer 1 so outcome is SOLVED with solverInfo.status == FEASIBLE."""
    from scheduling.backfill import apply_month_backfill
    from scheduling.snapshots import serialize_final_snapshot

    input_snapshot = payload["inputSnapshot"]
    seed = int(payload["seed"])
    res = optimize_normal_month(
        input_snapshot["configuration"],
        policy=input_snapshot["effectivePolicy"],
        seed=seed,
        total_budget_seconds=15.0,
        stop_after_layer=1,
    )
    assert res.status == "FEASIBLE"
    sched = apply_month_backfill(res, seed=seed)
    solver_info = {
        "status": "FEASIBLE",
        "stopReason": "TIME_LIMIT_REACHED",
        "proofScope": res.proof_scope,
        "provenPrefix": res.proven_prefix,
        "saturdayPairProven": False,
    }
    normal_payload = serialize_normal_snapshot(sched.month_input, sched.normal_snapshot, solver_info=solver_info)
    final_payload = serialize_final_snapshot(sched.final_snapshot, solver_info=solver_info)
    event_queue.put(
        {
            "type": "final_result",
            "normalPayload": normal_payload,
            "finalPayload": final_payload,
            "solverInfo": solver_info,
            "progress": {
                "phase": "COMPLETED",
                "elapsedMs": 200,
                "attemptNumber": len(res.pre_rest_attempts),
                "objectiveStage": "LAYER_1_MONTHLY_SINGLE_MAX",
                "provenPrefix": res.proven_prefix,
                "stopReason": "TIME_LIMIT_REACHED",
            },
        }
    )


def worker_emit_timeout_no_solution(payload: dict, event_queue) -> None:
    """Real spawn child: emits NO_SOLUTION_FOUND (timeout without any feasible solution)."""
    event_queue.put(
        {
            "type": "terminal_outcome",
            "jobState": "COMPLETED",
            "outcome": "NO_SOLUTION_FOUND",
            "solverInfo": {
                "status": "NO_SOLUTION_FOUND",
                "stopReason": "TIME_LIMIT_REACHED",
                "proofScope": "PARTIAL_PRE_REST_SEARCH",
                "provenPrefix": 0,
                "saturdayPairProven": False,
            },
            "progress": {
                "phase": "COMPLETED",
                "elapsedMs": 150,
                "attemptNumber": 1,
                "objectiveStage": "FEASIBILITY",
                "provenPrefix": 0,
                "stopReason": "TIME_LIMIT_REACHED",
            },
            "diagnostics": [
                {
                    "code": "TIME_LIMIT_REACHED",
                    "ruleId": "API-REQ-012",
                    "message": "在設定限時內尚未找到可行解",
                }
            ],
        }
    )


# ---------------------------------------------------------------------------
# Task 1.1 & 1.2: Missing-request confirmation, stale list, idempotent replay
# ---------------------------------------------------------------------------


def test_missing_requests_confirmation_stale_and_idempotent_replay(tmp_path: Path):
    """T10 / API-REQ-009: 2 unsubmitted FT -> 409 list -> stale rejected -> confirm -> same-key replay single run."""
    db_path = tmp_path / "runs.sqlite3"
    app = create_app(db_path)

    with authenticated_client(app) as client:
        cfg = _make_legal_month_config(unsubmitted_indices=(0, 1))
        saved = _save_via_api(client, cfg, key="cfg-v1")
        cfg_id = saved["configurationId"]
        missing_expected = sorted([uid(301), uid(302)])

        # 1. Unconfirmed POST /api/runs -> 409 with month + full 2-person list, no run created
        r1 = client.post(
            "/api/runs",
            headers={"Idempotency-Key": "run-unconfirmed"},
            json={"configurationId": cfg_id, "acceptMissingRequests": False, "confirmedMissingStaffIds": []},
        )
        assert r1.status_code == 409, r1.text
        err1 = r1.json()["error"]
        assert err1["code"] == "MISSING_REQUESTS_CONFIRMATION_REQUIRED"
        assert len(err1["details"]) == 1
        detail = err1["details"][0]
        assert detail["month"] == "2026-11"
        assert detail["configurationId"] == cfg_id
        assert detail["missingStaffIds"] == missing_expected
        assert {item["staffId"] for item in detail["missingStaff"]} == set(missing_expected)
        assert {item["name"] for item in detail["missingStaff"]} == {"王小明", "林美華"}

        with sqlite3.connect(db_path) as db:
            assert db.execute("SELECT count(*) FROM runs").fetchone()[0] == 0

        # 2. Stale / partial confirmation list -> 409, still no run created
        r_stale = client.post(
            "/api/runs",
            headers={"Idempotency-Key": "run-stale"},
            json={
                "configurationId": cfg_id,
                "acceptMissingRequests": True,
                "confirmedMissingStaffIds": [uid(301)],
            },
        )
        assert r_stale.status_code == 409
        assert r_stale.json()["error"]["code"] == "MISSING_REQUESTS_CONFIRMATION_REQUIRED"
        assert r_stale.json()["error"]["details"][0]["missingStaffIds"] == missing_expected

        with sqlite3.connect(db_path) as db:
            assert db.execute("SELECT count(*) FROM runs").fetchone()[0] == 0

        # 3. Matching confirmation with a NEW intent key -> 202 accepted
        confirmed_payload = {
            "configurationId": cfg_id,
            "acceptMissingRequests": True,
            "confirmedMissingStaffIds": [uid(302), uid(301)],  # reversed order still matches set
        }
        r_ok = client.post("/api/runs", headers={"Idempotency-Key": "run-confirmed-1"}, json=confirmed_payload)
        assert r_ok.status_code == 202, r_ok.text
        accepted = r_ok.json()["data"]
        run_id = accepted["runId"]
        assert accepted["configurationId"] == cfg_id
        assert accepted["month"] == "2026-11"
        assert accepted["jobState"] == "QUEUED"
        assert accepted["statusUrl"] == f"/api/runs/{run_id}"

        # 4. Simulated lost response -> exact same payload & Idempotency-Key replays SAME runId (API-REQ-009 delta)
        r_replay = client.post("/api/runs", headers={"Idempotency-Key": "run-confirmed-1"}, json=confirmed_payload)
        assert r_replay.status_code == 202, r_replay.text
        assert r_replay.json()["data"]["runId"] == run_id

        # Same Idempotency-Key with different payload -> 409 IDEMPOTENCY_CONFLICT
        r_conflict = client.post(
            "/api/runs",
            headers={"Idempotency-Key": "run-confirmed-1"},
            json={**confirmed_payload, "seed": 99},
        )
        assert r_conflict.status_code == 409
        assert r_conflict.json()["error"]["code"] == "IDEMPOTENCY_CONFLICT"

        # Wait for real solver to complete
        final_view = _poll_until_terminal(client, run_id)
        assert final_view["jobState"] == "COMPLETED"
        assert final_view["outcome"] == "SOLVED"
        assert final_view["hasNormalCheckpoint"] is True
        assert final_view["hasFinalSolution"] is True
        assert final_view["solution"] is not None
        assert final_view["missingRequestsConfirmation"] == {
            "acceptMissingRequests": True,
            "confirmedMissingStaffIds": missing_expected,
            "missingStaffIds": missing_expected,
        }

        # Verify only ONE run row exists and original submissionState stayed NOT_SUBMITTED
        with sqlite3.connect(db_path) as db:
            assert db.execute("SELECT count(*) FROM runs").fetchone()[0] == 1
        r_cfg = client.get("/api/configuration?month=2026-11")
        assert r_cfg.status_code == 200
        req_states = {r["staffId"]: r["submissionState"] for r in r_cfg.json()["data"]["configuration"]["requests"]}
        assert req_states[uid(301)] == "NOT_SUBMITTED"
        assert req_states[uid(302)] == "NOT_SUBMITTED"


def test_post_runs_rejects_hours_target_and_unknown_resources(tmp_path: Path):
    """D-API-08: HOURS_TARGET -> 422 MODE_NOT_AVAILABLE, unknown config/run -> 404."""
    app = create_app(tmp_path / "errors.sqlite3")
    with authenticated_client(app) as client:
        saved = _save_via_api(client, _make_legal_month_config(), key="cfg-1")

        # Direct HOURS_TARGET mode rejected with 422 MODE_NOT_AVAILABLE
        r_mode = client.post(
            "/api/runs",
            headers={"Idempotency-Key": "run-hours"},
            json={
                "configurationId": saved["configurationId"],
                "mode": "HOURS_TARGET",
                "acceptMissingRequests": False,
                "confirmedMissingStaffIds": [],
            },
        )
        assert r_mode.status_code == 422
        assert r_mode.json()["error"]["code"] == "MODE_NOT_AVAILABLE"

        # Unknown configurationId -> 404
        r_missing_cfg = client.post(
            "/api/runs",
            headers={"Idempotency-Key": "run-404"},
            json={
                "configurationId": str(uuid4()),
                "acceptMissingRequests": False,
                "confirmedMissingStaffIds": [],
            },
        )
        assert r_missing_cfg.status_code == 404
        assert r_missing_cfg.json()["error"]["code"] == "CONFIGURATION_NOT_FOUND"

        # Unknown runId -> 404
        r_missing_run = client.get(f"/api/runs/{uuid4()}")
        assert r_missing_run.status_code == 404
        assert r_missing_run.json()["error"]["code"] == "RUN_NOT_FOUND"


# ---------------------------------------------------------------------------
# Task 2.1: Real spawn solver, RunView fields, outcomes, FIFO queue & claim
# ---------------------------------------------------------------------------


def test_real_spawn_solver_optimal_infeasible_feasible_and_timeout_outcomes(tmp_path: Path):
    """T18 / API-REQ-012: distinguish OPTIMAL, FEASIBLE, INFEASIBLE, NO_SOLUTION_FOUND via RunView."""
    # 1. Real OPTIMAL + real INFEASIBLE + FIFO 2 queued runs on same app
    app = create_app(tmp_path / "outcomes.sqlite3")
    with authenticated_client(app) as client:
        legal_saved = _save_via_api(client, _make_legal_month_config(month="2026-11"), key="cfg-legal")
        infeas_saved = _save_via_api(client, _make_infeasible_month_config(month="2026-12"), key="cfg-infeas")

        r1 = client.post(
            "/api/runs",
            headers={"Idempotency-Key": "run-opt"},
            json={"configurationId": legal_saved["configurationId"], "seed": 7, "budgetMs": 30000},
        )
        assert r1.status_code == 202
        id1 = r1.json()["data"]["runId"]
        view1 = _poll_until_terminal(client, id1)

        r2 = client.post(
            "/api/runs",
            headers={"Idempotency-Key": "run-inf"},
            json={"configurationId": infeas_saved["configurationId"], "seed": 7, "budgetMs": 15000},
        )
        assert r2.status_code == 202
        id2 = r2.json()["data"]["runId"]
        view2 = _poll_until_terminal(client, id2)

        assert view1["jobState"] == "COMPLETED"
        assert view1["outcome"] == "SOLVED"
        assert view1["solverInfo"]["status"] == "OPTIMAL"
        assert view1["inputSnapshot"]["modelVersion"] == "comfort-cpsat-v3"
        assert view1["provenPrefixLength"] == len(view1["solution"]["normal"]["objectives"]) == 17
        assert view1["stopReason"] == "ALL_LAYERS_PROVEN_OPTIMAL"
        assert view1["hasNormalCheckpoint"] is True
        assert view1["hasFinalSolution"] is True
        assert view1["solution"] is not None
        assert view1["solution"]["validation"]["final"]["verified"] is True
        assert isinstance(view1["elapsedMs"], int) and view1["elapsedMs"] >= 0
        if view1["report"] is not None:
            assert view1["report"]["runId"] == id1
            assert view1["report"]["resultId"] == view1["resultId"]

        assert view2["jobState"] == "COMPLETED"
        assert view2["outcome"] == "INFEASIBLE"
        assert view2["solverInfo"]["status"] == "INFEASIBLE"
        assert view2["hasFinalSolution"] is False
        assert view2["solution"] is None
        assert view2["report"] is None
        assert len(view2["diagnostics"]) >= 1

        # GET /api/runs?month=2026-11 pagination works
        listed = client.get("/api/runs?month=2026-11&page=1&pageSize=20")
        assert listed.status_code == 200
        body = listed.json()["data"]
        assert body["total"] == 1
        assert body["items"][0]["runId"] == id1

    # 2. FEASIBLE (partial prefix / time limit reached)
    app_feas = create_app(tmp_path / "feas.sqlite3", worker_target=worker_emit_feasible_partial)
    with authenticated_client(app_feas) as client:
        saved = _save_via_api(client, _make_legal_month_config(), key="cfg-f")
        r = client.post("/api/runs", headers={"Idempotency-Key": "run-f"}, json={"configurationId": saved["configurationId"]})
        assert r.status_code == 202
        v = _poll_until_terminal(client, r.json()["data"]["runId"])
        assert v["jobState"] == "COMPLETED"
        assert v["outcome"] == "SOLVED"
        assert v["solverInfo"]["status"] == "FEASIBLE"
        assert v["provenPrefixLength"] == 1
        assert v["stopReason"] == "TIME_LIMIT_REACHED"
        assert v["hasFinalSolution"] is True
        assert v["solution"] is not None

    # 3. NO_SOLUTION_FOUND (timeout without any feasible solution)
    app_timeout = create_app(tmp_path / "timeout.sqlite3", worker_target=worker_emit_timeout_no_solution)
    with authenticated_client(app_timeout) as client:
        saved = _save_via_api(client, _make_legal_month_config(), key="cfg-t")
        r = client.post("/api/runs", headers={"Idempotency-Key": "run-t"}, json={"configurationId": saved["configurationId"]})
        assert r.status_code == 202
        v = _poll_until_terminal(client, r.json()["data"]["runId"])
        assert v["jobState"] == "COMPLETED"
        assert v["outcome"] == "NO_SOLUTION_FOUND"
        assert v["solverInfo"]["status"] == "NO_SOLUTION_FOUND"
        assert v["stopReason"] == "TIME_LIMIT_REACHED"
        assert v["hasFinalSolution"] is False
        assert v["solution"] is None


# ---------------------------------------------------------------------------
# Task 2.3: Restart recovery (QUEUED / RUNNING), worker crash, tampered snapshot
# ---------------------------------------------------------------------------


def test_restart_recovery_marks_running_interrupted_and_requeues_queued(tmp_path: Path):
    """T18 recovery: stale RUNNING (with normal checkpoint) -> INTERRUPTED (unpublished); QUEUED -> executed."""
    db_path = tmp_path / "restart.sqlite3"
    repo = Repository(db_path)
    scope = repo.workspace()

    cfg = _make_legal_month_config()
    saved = repo.save(scope, Configuration.model_validate(cfg), None, "cfg-restart")
    cfg_id = saved["configurationId"]

    # Create two runs across distinct workspaces: run_running (mid-flight with normal checkpoint) and run_queued
    import json as _json
    from datetime import UTC, datetime

    run_running = repo.create_run(scope, configuration_id=cfg_id, key="r-running", seed=1, budget_ms=20000)

    scope_q = str(uuid4())
    with repo.connect() as db:
        db.execute("INSERT INTO workspaces VALUES (?, 'ACCOUNT', ?)", (scope_q, datetime.now(UTC).isoformat()))
    raw_q = _json.dumps(cfg)
    for person in cfg["staff"]:
        raw_q = raw_q.replace(person["staffId"], str(uuid4()))
    saved_q = repo.save(scope_q, Configuration.model_validate(_json.loads(raw_q)), None, "cfg-restart-q")
    run_queued = repo.create_run(scope_q, configuration_id=saved_q["configurationId"], key="r-queued", seed=2, budget_ms=20000)

    claimed = repo.claim_run(scope, run_running["runId"])
    assert claimed is not None and claimed["jobState"] == "RUNNING"
    # Second conditional claim on same run must return None (no double claim)
    assert repo.claim_run(scope, run_running["runId"]) is None

    # Save a genuine verified normal checkpoint on run_running (simulating crash before backfill publish)
    res = optimize_normal_month(
        saved["configuration"],
        policy=saved["effectivePolicy"],
        seed=1,
        total_budget_seconds=15.0,
        stop_after_layer=0,
    )
    normal_snap = freeze_normal_snapshot(
        res.month_input,
        res.actual_assignments,
        res.virtual_assignments,
        role_closures=res.role_closures,
        substitution_needs=res.substitution_needs,
        proven_prefix=res.proven_prefix,
        saturday_pair_proven=res.saturday_pair_proven,
    )
    repo.save_normal_checkpoint(scope, run_running["runId"], res.month_input, normal_snap)

    # Boot a fresh FastAPI application instance against the same SQLite DB -> startup recovery triggers!
    app = create_app(db_path)
    from scheduling.auth import SESSION_COOKIE_NAME
    from tests.conftest import bind_session_for_workspace

    with authenticated_client(app) as client:
        v_interrupted = client.get(f"/api/runs/{run_running['runId']}").json()["data"]
        assert v_interrupted["jobState"] == "INTERRUPTED"
        assert v_interrupted["outcome"] is None
        assert v_interrupted["hasNormalCheckpoint"] is True
        assert v_interrupted["hasFinalSolution"] is False
        assert v_interrupted["solution"] is None
        assert v_interrupted["error"]["code"] == "RUN_INTERRUPTED"

        # Switch cookie to scope_q within the same single TestClient lifespan
        token_q = bind_session_for_workspace(db_path, workspace_id=scope_q, email="queue.admin@clinic.tw")
        client.cookies.set(SESSION_COOKIE_NAME, token_q)
        # The previously QUEUED run must be picked up and solved cleanly to COMPLETED/SOLVED
        v_queued = _poll_until_terminal(client, run_queued["runId"])
        assert v_queued["jobState"] == "COMPLETED"
        assert v_queued["outcome"] == "SOLVED"
        assert v_queued["hasFinalSolution"] is True
        assert v_queued["solution"] is not None


def test_worker_crash_after_normal_checkpoint_marks_failed_and_keeps_unpublished(tmp_path: Path):
    """T18 worker fault: child crashes after normal checkpoint -> FAILED, checkpoint kept for diagnosis, unpublished."""
    db_path = tmp_path / "crash.sqlite3"
    app = create_app(db_path, worker_target=worker_checkpoint_then_crash)
    with authenticated_client(app) as client:
        saved = _save_via_api(client, _make_legal_month_config(), key="cfg-crash")
        r = client.post(
            "/api/runs",
            headers={"Idempotency-Key": "run-crash"},
            json={"configurationId": saved["configurationId"]},
        )
        assert r.status_code == 202
        run_id = r.json()["data"]["runId"]

        v = _poll_until_terminal(client, run_id)
        assert v["jobState"] == "FAILED"
        assert v["outcome"] == "INTERNAL_ERROR"
        assert v["error"]["code"] == "WORKER_EXITED"
        assert v["hasNormalCheckpoint"] is True
        assert v["hasFinalSolution"] is False
        assert v["solution"] is None


def worker_checkpoint_then_mismatched_final(payload: dict, event_queue) -> None:
    """Real spawn child: emits valid checkpoint, then final_result with mismatched normalPayload (provenPrefix altered)."""
    from scheduling.backfill import apply_month_backfill
    from scheduling.snapshots import serialize_final_snapshot

    input_snapshot = payload["inputSnapshot"]
    seed = int(payload["seed"])
    res = optimize_normal_month(
        input_snapshot["configuration"],
        policy=input_snapshot["effectivePolicy"],
        seed=seed,
        total_budget_seconds=15.0,
        stop_after_layer=0,
    )
    assert res.status in ("OPTIMAL", "FEASIBLE")
    sched = apply_month_backfill(res, seed=seed)
    normal_payload = serialize_normal_snapshot(sched.month_input, sched.normal_snapshot)
    final_payload = serialize_final_snapshot(sched.final_snapshot)

    event_queue.put(
        {
            "type": "normal_checkpoint",
            "normalPayload": normal_payload,
            "solverInfo": {"status": "FEASIBLE", "stopReason": "PARTIAL_PREFIX_STOPPED"},
            "progress": {"phase": "NORMAL", "provenPrefix": 0},
        }
    )
    # Now send a final_result whose normalPayload differs in provenPrefix (triggers NORMAL_CHECKPOINT_MISMATCH)
    altered_normal = deepcopy(normal_payload)
    altered_normal["provenPrefix"] = 1
    altered_normal["objectives"][0]["isProvenOptimal"] = True
    event_queue.put(
        {
            "type": "final_result",
            "normalPayload": altered_normal,
            "finalPayload": final_payload,
            "solverInfo": {"status": "FEASIBLE", "stopReason": "PARTIAL_PREFIX_STOPPED"},
            "progress": {"phase": "VERIFYING", "provenPrefix": 1},
        }
    )


def worker_tampered_final_result(payload: dict, event_queue) -> None:
    """Real spawn child: emits valid normal_checkpoint, then final_result with tampered finalPayload."""
    from scheduling.backfill import apply_month_backfill
    from scheduling.snapshots import serialize_final_snapshot

    input_snapshot = payload["inputSnapshot"]
    seed = int(payload["seed"])
    res = optimize_normal_month(
        input_snapshot["configuration"],
        policy=input_snapshot["effectivePolicy"],
        seed=seed,
        total_budget_seconds=15.0,
        stop_after_layer=0,
    )
    assert res.status in ("OPTIMAL", "FEASIBLE")
    sched = apply_month_backfill(res, seed=seed)
    normal_payload = serialize_normal_snapshot(sched.month_input, sched.normal_snapshot)
    final_payload = serialize_final_snapshot(sched.final_snapshot)
    final_payload["assignments"] = final_payload["assignments"][1:]

    event_queue.put(
        {
            "type": "normal_checkpoint",
            "normalPayload": normal_payload,
            "solverInfo": {"status": "FEASIBLE", "stopReason": "PARTIAL_PREFIX_STOPPED"},
            "progress": {"phase": "NORMAL", "provenPrefix": 0},
        }
    )
    event_queue.put(
        {
            "type": "final_result",
            "normalPayload": normal_payload,
            "finalPayload": final_payload,
            "solverInfo": {"status": "FEASIBLE", "stopReason": "PARTIAL_PREFIX_STOPPED"},
            "progress": {"phase": "VERIFYING", "provenPrefix": 0},
        }
    )


def test_independent_verification_rejects_tampered_worker_snapshot(tmp_path: Path):
    """D-API-01 / API-REQ-012: tampered normal/final snapshots and checkpoint mismatch must fail deterministically."""
    # 1. Tampered normal checkpoint
    app1 = create_app(tmp_path / "tamper1.sqlite3", worker_target=worker_tampered_normal_checkpoint)
    with authenticated_client(app1) as client:
        saved = _save_via_api(client, _make_legal_month_config(), key="cfg-tamper-1")
        r = client.post(
            "/api/runs",
            headers={"Idempotency-Key": "run-tamper-1"},
            json={"configurationId": saved["configurationId"]},
        )
        assert r.status_code == 202
        v = _poll_until_terminal(client, r.json()["data"]["runId"])
        assert v["jobState"] == "FAILED"
        assert v["outcome"] == "INTERNAL_ERROR"
        assert v["error"]["code"] == "VALIDATION_FAILED"
        assert v["hasNormalCheckpoint"] is False
        assert v["hasFinalSolution"] is False
        assert v["solution"] is None

    # 2. Tampered finalPayload after valid normal checkpoint
    app2 = create_app(tmp_path / "tamper2.sqlite3", worker_target=worker_tampered_final_result)
    with authenticated_client(app2) as client:
        saved = _save_via_api(client, _make_legal_month_config(), key="cfg-tamper-2")
        r = client.post(
            "/api/runs",
            headers={"Idempotency-Key": "run-tamper-2"},
            json={"configurationId": saved["configurationId"]},
        )
        assert r.status_code == 202
        v = _poll_until_terminal(client, r.json()["data"]["runId"])
        assert v["jobState"] == "FAILED"
        assert v["outcome"] == "INTERNAL_ERROR"
        assert v["error"]["code"] == "VALIDATION_FAILED"
        assert v["hasNormalCheckpoint"] is True
        assert v["hasFinalSolution"] is False
        assert v["solution"] is None

    # 3. Mismatched normalPayload in final_result (NORMAL_CHECKPOINT_MISMATCH) must NOT stick in RUNNING
    app3 = create_app(tmp_path / "tamper3.sqlite3", worker_target=worker_checkpoint_then_mismatched_final)
    with authenticated_client(app3) as client:
        saved = _save_via_api(client, _make_legal_month_config(), key="cfg-tamper-3")
        r = client.post(
            "/api/runs",
            headers={"Idempotency-Key": "run-tamper-3"},
            json={"configurationId": saved["configurationId"]},
        )
        assert r.status_code == 202
        v = _poll_until_terminal(client, r.json()["data"]["runId"])
        assert v["jobState"] == "FAILED"
        assert v["outcome"] == "INTERNAL_ERROR"
        assert v["error"]["code"] == "VALIDATION_FAILED"
        assert v["hasNormalCheckpoint"] is True
        assert v["hasFinalSolution"] is False
        assert v["solution"] is None


def test_elapsed_ms_advances_while_running_and_stage_not_stuck_on_verifying(tmp_path: Path):
    """Wall-clock elapsedMs advances during RUNNING; COMPLETED run objectiveStage is not stuck on VERIFYING."""
    db_path = tmp_path / "elapsed.sqlite3"
    app = create_app(db_path, start_executor=False)
    with authenticated_client(app) as client:
        saved = _save_via_api(client, _make_legal_month_config(), key="cfg-elapsed")
        r = client.post(
            "/api/runs",
            headers={"Idempotency-Key": "run-elapsed"},
            json={"configurationId": saved["configurationId"]},
        )
        assert r.status_code == 202
        run_id = r.json()["data"]["runId"]
        repo = app.state.repository
        claimed = repo.claim_run(repo.workspace(), run_id)
        assert claimed is not None
        time.sleep(0.08)
        v_running = client.get(f"/api/runs/{run_id}").json()["data"]
        assert v_running["jobState"] == "RUNNING"
        assert v_running["elapsedMs"] >= 50

    # Also confirm completed real solve does not leave objectiveStage stuck at VERIFYING
    app_real = create_app(tmp_path / "stage.sqlite3")
    with authenticated_client(app_real) as client:
        saved = _save_via_api(client, _make_legal_month_config(), key="cfg-stage")
        r = client.post(
            "/api/runs",
            headers={"Idempotency-Key": "run-stage"},
            json={"configurationId": saved["configurationId"]},
        )
        v_done = _poll_until_terminal(client, r.json()["data"]["runId"])
        assert v_done["jobState"] == "COMPLETED"
        assert v_done["objectiveStage"] != "VERIFYING"


def test_web_and_storage_modules_do_not_import_ortools():
    """D-API-01: repository, snapshots, api, and runner must not transitively import ortools in parent process."""
    src_dir = str(Path(__file__).resolve().parents[1] / "src")
    code = (
        "import sys; "
        "import scheduling.repository, scheduling.snapshots, scheduling.runner, scheduling.api; "
        "assert not any(m.startswith('ortools') for m in sys.modules), "
        "[m for m in sys.modules if m.startswith('ortools')]"
    )
    env = {**os.environ, "PYTHONPATH": src_dir}
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False, env=env)
    assert proc.returncode == 0, proc.stderr


def test_worker_module_does_not_import_sqlite_or_fastapi():
    """D-API-01: spawn worker module must not hold SQLite or FastAPI dependencies."""
    src_dir = str(Path(__file__).resolve().parents[1] / "src")
    code = (
        "import sys; "
        "import scheduling.worker; "
        "forbidden = [m for m in sys.modules if m in ('sqlite3', 'fastapi', 'scheduling.repository', 'scheduling.api')]; "
        "assert not forbidden, forbidden"
    )
    env = {**os.environ, "PYTHONPATH": src_dir}
    proc = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=False, env=env)
    assert proc.returncode == 0, proc.stderr

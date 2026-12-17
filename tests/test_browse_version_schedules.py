"""TDD acceptance tests for 4.1 browse-version-schedules (T19, T23 schedule part, UI-REQ-005/017/020)."""

from __future__ import annotations

from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient
from tests.conftest import authenticated_client

from scheduling.api import create_app
from scheduling.backfill import solve_full_month
from scheduling.contracts import Configuration
from scheduling.repository import Repository
from tests.conftest import uid


def _make_schedule_month_config(
    *,
    month: str = "2026-11",
    staff1_name: str = "林甲舊名",
    peds_color: str = "#cc0000",
    staff1_leave_days: list[dict] | None = None,
    mon_a_target: int = 2,
    fixed_peds_on_mon_c: bool = True,
) -> dict:
    """Fast 2-FT + 1-PT artificial month with 骨科 (default black text) and 小兒 (red text), closure & shortfall."""
    s_a, s_c = uid(501), uid(503)
    r_ortho, r_peds = uid(511), uid(512)
    p1, p2, pt1 = uid(521), uid(522), uid(523)

    open_weekdays = [1, 2, 3, 4, 5]
    weekly_open = [{"weekday": wd, "shiftIds": [s_a, s_c]} for wd in open_weekdays]
    peds_open = [{"weekday": 1, "shiftIds": [s_c]}]

    slots = []
    for wd in open_weekdays:
        for sid in (s_a, s_c):
            target = mon_a_target if (wd == 1 and sid == s_a) else 1
            slots.append(
                {
                    "weekday": wd,
                    "shiftId": sid,
                    "targetCount": target,
                    "minimumFullTime": 1,
                    "maximumCount": max(2, target),
                    "roleId": r_ortho,
                }
            )
    slots.append(
        {
            "weekday": 1,
            "shiftId": s_c,
            "targetCount": 1,
            "minimumFullTime": 1,
            "maximumCount": 1,
            "roleId": r_peds,
        }
    )

    fixed_assignments = (
        [
            {
                "templateId": uid(541),
                "weekday": 1,
                "shiftId": s_c,
                "roleId": r_peds,
                "staffId": p1,
                "allowSubstitution": False,
            }
        ]
        if fixed_peds_on_mon_c
        else []
    )

    return {
        "schemaVersion": 1,
        "calendar": {"timezone": "Asia/Taipei", "closedWeekdays": [0, 6], "weeklyOpen": weekly_open},
        "shifts": [
            {"shiftId": s_a, "name": "早診", "startTime": "08:00", "endTime": "12:00", "paidMinutes": 240},
            {"shiftId": s_c, "name": "晚診", "startTime": "17:30", "endTime": "21:30", "paidMinutes": 240},
        ],
        "roles": [
            {"roleId": r_ortho, "name": "骨科", "weeklyOpen": deepcopy(weekly_open)},
            {"roleId": r_peds, "name": "小兒", "weeklyOpen": deepcopy(peds_open)},
        ],
        "coverage": {"countingMode": "INDEPENDENT", "slots": slots, "dailyDistinctMinimums": []},
        "staff": [
            {
                "staffId": p1,
                "employeeNumber": None,
                "name": staff1_name,
                "employmentType": "FT",
                "roleIds": [r_ortho, r_peds],
                "availableWeekly": deepcopy(weekly_open),
            },
            {
                "staffId": p2,
                "employeeNumber": None,
                "name": "陳乙",
                "employmentType": "FT",
                "roleIds": [r_ortho, r_peds],
                "availableWeekly": deepcopy(weekly_open),
            },
            {
                "staffId": pt1,
                "employeeNumber": None,
                "name": "兼職丙",
                "employmentType": "PT",
                "roleIds": [r_ortho],
                "availableWeekly": [{"weekday": 1, "shiftIds": [s_a]}],
            },
        ],
        "fixedAssignments": fixed_assignments,
        "requests": [
            {
                "staffId": p1,
                "submissionState": "SUBMITTED",
                "days": staff1_leave_days if staff1_leave_days is not None else [],
            },
            {"staffId": p2, "submissionState": "SUBMITTED", "days": []},
        ],
        "period": {"month": month, "closedDates": []},
        "mode": "COMFORT",
        "roleBindings": {"extraRoleIds": [r_ortho], "specialPairRoleId": None},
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
            # Default role (骨科) omitted -> renders in default black; 小兒 explicitly colored red.
            "roleTextColors": {r_peds: peds_color},
            "sourceColors": {
                "personal": "#cfe2f3",
                "systemRest": "#d9ead3",
                "extra": "#d9ead3",
                "roleClosure": "#f4cccc",
                "clinicClosure": "#d9d9d9",
            },
        },
    }


def _publish_version(repo: Repository, scope: str, config: dict, *, base_id: str | None, key: str, seed: int = 1) -> dict:
    saved = repo.save(scope, Configuration.model_validate(config), base_id, f"cfg-{key}")
    run = repo.create_run(scope, configuration_id=saved["configurationId"], key=f"run-{key}", seed=seed, budget_ms=15000)
    repo.claim_run(scope, run["runId"])
    sched = solve_full_month(saved["configuration"], policy=saved["effectivePolicy"], seed=seed, total_budget_seconds=15.0)
    assert sched.status in ("OPTIMAL", "FEASIBLE")
    assert sched.normal_snapshot is not None and sched.final_snapshot is not None
    solver_info = {
        "status": sched.status,
        "stopReason": sched.stop_reason,
        "proofScope": sched.proof_scope,
        "provenPrefix": sched.normal_snapshot.proven_prefix,
        "saturdayPairProven": sched.normal_snapshot.saturday_pair_proven,
    }
    published = repo.publish_final_result(
        scope,
        run["runId"],
        sched.month_input,
        sched.normal_snapshot,
        sched.final_snapshot,
        solver_info=solver_info,
        progress={"phase": "COMPLETED", "provenPrefix": sched.normal_snapshot.proven_prefix, "stopReason": sched.stop_reason},
    )
    return {"saved": saved, "run": published}


def test_two_versions_restore_historical_snapshots_after_restart_and_reject_cross_workspace(tmp_path: Path):
    """Tasks 1.1 & 1.2: two versions in same month keep distinct names/colors/closures/shortfalls across restart; cross-scope rejected."""
    db_path = tmp_path / "versions.sqlite3"
    repo = Repository(db_path)
    local_scope = repo.workspace()

    # Version Alpha: Staff1 named "林甲舊名", 小兒 red #cc0000, partial off on 2026-11-02 C -> roleClosure, mon_a_target=3 -> guaranteed PT shortfall
    cfg_a = _make_schedule_month_config(
        month="2026-11",
        staff1_name="林甲舊名",
        peds_color="#cc0000",
        staff1_leave_days=[{"date": "2026-11-02", "kind": "PARTIAL_OFF", "offShiftIds": [uid(503)]}],
        mon_a_target=3,
        fixed_peds_on_mon_c=True,
    )
    alpha = _publish_version(repo, local_scope, cfg_a, base_id=None, key="alpha", seed=1)

    # Version Beta: Staff1 renamed "林甲新名", 小兒 color #b91c1c, no leave on 2026-11-02 (no closure), mon_a_target=1 (no mon A shortfall)
    cfg_b = _make_schedule_month_config(
        month="2026-11",
        staff1_name="林甲新名",
        peds_color="#b91c1c",
        staff1_leave_days=[],
        mon_a_target=1,
        fixed_peds_on_mon_c=True,
    )
    # Reuse allocated employee numbers from alpha so save succeeds with base_id
    for person in cfg_b["staff"]:
        match = next(s for s in alpha["saved"]["configuration"]["staff"] if s["staffId"] == person["staffId"])
        person["employeeNumber"] = match["employeeNumber"]
    beta = _publish_version(
        repo, local_scope, cfg_b, base_id=alpha["saved"]["configurationId"], key="beta", seed=2
    )

    # Version Gamma: FAILED run in the same month (no published final solution)
    gamma_run = repo.create_run(
        local_scope, configuration_id=beta["saved"]["configurationId"], key="run-gamma", seed=3, budget_ms=10000
    )
    repo.claim_run(local_scope, gamma_run["runId"])
    repo.transition_run_state(
        local_scope,
        gamma_run["runId"],
        expected_states=("RUNNING",),
        new_state="FAILED",
        outcome="INTERNAL_ERROR",
        error={"code": "WORKER_EXITED", "message": "測試失敗工作", "details": []},
    )

    # Seed another workspace in the SAME SQLite database & same month (D-DATA-03 isolation test)
    other_scope = str(uuid4())
    with repo.connect() as db:
        db.execute("INSERT INTO workspaces VALUES (?, 'LOCAL', ?)", (other_scope, datetime.now(UTC).isoformat()))
    other_cfg = _make_schedule_month_config(month="2026-11", staff1_name="他院員工")
    # Distinct staff UUIDs for other workspace
    other_cfg["staff"][0]["staffId"] = str(uuid4())
    other_cfg["staff"][1]["staffId"] = str(uuid4())
    other_cfg["staff"][2]["staffId"] = str(uuid4())
    other_cfg["fixedAssignments"][0]["staffId"] = other_cfg["staff"][0]["staffId"]
    other_cfg["requests"][0]["staffId"] = other_cfg["staff"][0]["staffId"]
    other_cfg["requests"][1]["staffId"] = other_cfg["staff"][1]["staffId"]
    other_pub = _publish_version(repo, other_scope, other_cfg, base_id=None, key="other", seed=4)

    # Simulate restart: create a brand-new FastAPI app pointing at the same SQLite DB
    app = create_app(db_path, start_executor=False)
    with authenticated_client(app) as client:
        # 1. List runs for 2026-11: returns ONLY the 3 LOCAL runs (not other_scope), even with spoofed header/query
        listed = client.get(
            f"/api/runs?month=2026-11&page=1&pageSize=20&workspaceId={other_scope}",
            headers={"X-Workspace-Id": other_scope},
        )
        assert listed.status_code == 200
        items = listed.json()["data"]["items"]
        assert listed.json()["data"]["total"] == 3
        returned_ids = {item["runId"] for item in items}
        assert returned_ids == {alpha["run"]["runId"], beta["run"]["runId"], gamma_run["runId"]}
        assert other_pub["run"]["runId"] not in returned_ids

        # 2. Cross-workspace run detail strictly rejected with 404
        r_cross = client.get(
            f"/api/runs/{other_pub['run']['runId']}",
            headers={"X-Workspace-Id": other_scope},
        )
        assert r_cross.status_code == 404
        assert r_cross.json()["error"]["code"] == "RUN_NOT_FOUND"

        # 3. Fetch Alpha (older version) -> restores historical name, red color, roleClosure, shortfall, in-month days
        v_alpha = client.get(f"/api/runs/{alpha['run']['runId']}").json()["data"]
        assert v_alpha["hasFinalSolution"] is True
        assert v_alpha["inputSnapshot"]["configuration"]["staff"][0]["name"] == "林甲舊名"
        assert v_alpha["inputSnapshot"]["configuration"]["presentation"]["roleTextColors"] == {uid(512): "#cc0000"}
        assert uid(511) not in v_alpha["inputSnapshot"]["configuration"]["presentation"]["roleTextColors"]
        assert len(v_alpha["solution"]["normal"]["roleClosures"]) == 1
        assert v_alpha["solution"]["normal"]["roleClosures"][0]["date"] == "2026-11-02"
        assert any(
            sf["date"] == "2026-11-02" and sf["shiftId"] == uid(501) and sf["shortfall"] >= 1
            for sf in v_alpha["solution"]["final"]["remainingShortfalls"]
        )
        in_month_dates = [d["date"] for d in v_alpha["solution"]["normal"]["normalization"]["days"] if d["inMonth"]]
        assert in_month_dates[0] == "2026-11-01"
        assert in_month_dates[-1] == "2026-11-30"
        assert len(in_month_dates) == 30

        # 4. Fetch Beta (newer version) -> updated name, updated color, zero closures
        v_beta = client.get(f"/api/runs/{beta['run']['runId']}").json()["data"]
        assert v_beta["hasFinalSolution"] is True
        assert v_beta["inputSnapshot"]["configuration"]["staff"][0]["name"] == "林甲新名"
        assert v_beta["inputSnapshot"]["configuration"]["presentation"]["roleTextColors"] == {uid(512): "#b91c1c"}
        assert v_beta["solution"]["normal"]["roleClosures"] == []

        # 5. Fetch Gamma (failed run) -> hasFinalSolution=False, solution=None, preserves error state
        v_gamma = client.get(f"/api/runs/{gamma_run['runId']}").json()["data"]
        assert v_gamma["jobState"] == "FAILED"
        assert v_gamma["hasFinalSolution"] is False
        assert v_gamma["solution"] is None
        assert v_gamma["error"]["code"] == "WORKER_EXITED"
        assert v_gamma["inputSnapshot"]["configuration"]["staff"][0]["name"] == "林甲新名"

        # 6. SPA /schedules route serves index.html
        assert client.get("/schedules").status_code == 200
        assert client.get(f"/schedules/{alpha['run']['runId']}").status_code == 200

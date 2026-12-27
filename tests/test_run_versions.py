"""TDD acceptance tests for 2.1 persist-run-versions (T18 storage, API-REQ-003/004/011)."""

from __future__ import annotations

from copy import deepcopy
from datetime import UTC, datetime
from fractions import Fraction
from pathlib import Path
import sqlite3
from uuid import UUID, uuid4

import pytest

from scheduling.backfill import FinalSnapshot, NormalSnapshot, solve_full_month
from scheduling.contracts import Configuration
from scheduling.policy import POLICY_VERSION, effective_policy
from scheduling.repository import Conflict, NotFound, Repository, digest, encoded
from scheduling.rest import build_month_input
from scheduling.snapshots import (
    MODEL_VERSION,
    SnapshotValidationError,
    deserialize_final_snapshot,
    deserialize_normal_snapshot,
    reconstruct_month_input,
    verify_final_snapshot,
    verify_normal_snapshot,
)
from tests.conftest import uid


def _make_backfill_month_config(*, month: str = "2026-11", staff1_leave_dates: list[str] | None = None) -> dict:
    """Small, fast, realistic multi-staff month with pre-rest, fixed role closure, and real backfill."""
    s_a, s_b, s_c = uid(101), uid(102), uid(103)
    r_main, r_fixed = uid(201), uid(202)
    p1, p2, p3, p4 = uid(301), uid(302), uid(303), uid(304)

    open_weekdays = [1, 2, 3, 4, 5, 6]
    weekly_open = [
        {"weekday": wd, "shiftIds": [s_a, s_b] if wd == 6 else [s_a, s_b, s_c]}
        for wd in open_weekdays
    ]
    fixed_role_open = [{"weekday": 1, "shiftIds": [s_a]}]

    slots = []
    for wd in open_weekdays:
        day_shifts = [s_a, s_b] if wd == 6 else [s_a, s_b, s_c]
        for sid in day_shifts:
            slots.append(
                {
                    "weekday": wd,
                    "shiftId": sid,
                    "targetCount": 2 if (wd in (1, 2, 6) and sid == s_a) else 1,
                    "minimumFullTime": 1,
                    "maximumCount": 2,
                    "roleId": r_main,
                }
            )
            if wd == 1 and sid == s_a:
                slots.append(
                    {
                        "weekday": wd,
                        "shiftId": sid,
                        "targetCount": 1,
                        "minimumFullTime": 1,
                        "maximumCount": 1,
                        "roleId": r_fixed,
                    }
                )

    leave_days = [{"date": d, "kind": "FULL_OFF", "offShiftIds": []} for d in (staff1_leave_dates or ["2026-11-02"])]
    return {
        "schemaVersion": 1,
        "calendar": {"timezone": "Asia/Taipei", "closedWeekdays": [0], "weeklyOpen": weekly_open},
        "shifts": [
            {"shiftId": s_a, "name": "A班", "startTime": "08:00", "endTime": "12:00", "paidMinutes": 240},
            {"shiftId": s_b, "name": "B班", "startTime": "13:00", "endTime": "17:00", "paidMinutes": 240},
            {"shiftId": s_c, "name": "C班", "startTime": "18:00", "endTime": "22:00", "paidMinutes": 240},
        ],
        "roles": [
            {"roleId": r_main, "name": "骨科", "weeklyOpen": deepcopy(weekly_open)},
            {"roleId": r_fixed, "name": "特診", "weeklyOpen": deepcopy(fixed_role_open)},
        ],
        "coverage": {
            "countingMode": "INDEPENDENT",
            "slots": slots,
            "dailyDistinctMinimums": [],
        },
        "staff": [
            {
                "staffId": p1,
                "employeeNumber": None,
                "name": "員工甲",
                "employmentType": "FT",
                "roleIds": [r_main, r_fixed],
                "availableWeekly": deepcopy(weekly_open),
            },
            {
                "staffId": p2,
                "employeeNumber": None,
                "name": "員工乙",
                "employmentType": "FT",
                "roleIds": [r_main],
                "availableWeekly": deepcopy(weekly_open),
            },
            {
                "staffId": p3,
                "employeeNumber": None,
                "name": "員工丙",
                "employmentType": "FT",
                "roleIds": [r_main],
                "availableWeekly": deepcopy(weekly_open),
            },
            {
                "staffId": p4,
                "employeeNumber": None,
                "name": "員工丁",
                "employmentType": "FT",
                "roleIds": [r_main],
                "availableWeekly": deepcopy(weekly_open),
            },
        ],
        "fixedAssignments": [
            {
                "templateId": uid(401),
                "weekday": 1,
                "shiftId": s_a,
                "roleId": r_fixed,
                "staffId": p1,
                "allowSubstitution": False,
            }
        ],
        "period": {"month": month, "closedDates": []},
        "requests": [
            {"staffId": p1, "submissionState": "SUBMITTED", "days": leave_days},
            {"staffId": p2, "submissionState": "SUBMITTED", "days": []},
            {"staffId": p3, "submissionState": "SUBMITTED", "days": []},
            {"staffId": p4, "submissionState": "SUBMITTED", "days": []},
        ],
        "mode": "COMFORT",
        "roleBindings": {"extraRoleIds": [r_main], "specialPairRoleId": r_main},
        "comfortPolicy": {
            "applicableWeekdays": [1, 2, 3, 4, 5],
            "acTarget": 1,
            "otherLateTarget": 1,
            "earlyTarget": 1,
            "patternMapping": {
                "late": [[s_a, s_c], [s_b, s_c]],
                "early": [[s_a, s_b]],
                "combination": [s_a, s_c],
                "other": [[s_b, s_c]],
            },
        },
        "presentation": {"roleTextColors": {}, "sourceColors": {}},
    }


def _solve_for_saved(saved: dict, *, seed: int, stop_after_layer: int | None = 2):
    result = solve_full_month(
        saved["configuration"],
        policy=saved["effectivePolicy"],
        seed=seed,
        total_budget_seconds=5.0,
        per_attempt_seconds=1.5,
        stop_after_layer=stop_after_layer,
    )
    assert result.status in ("OPTIMAL", "FEASIBLE")
    assert result.normal_snapshot is not None
    assert result.final_snapshot is not None
    assert result.validation_errors == ()
    return result


# ---------------------------------------------------------------------------
# Task 1.1: Migration on existing v1 DB & fresh DB + T04-05 regression
# ---------------------------------------------------------------------------


def test_migrate_existing_v1_database_preserves_configs_staff_and_idempotency(tmp_path, artificial):
    path = tmp_path / "legacy_v1.sqlite3"
    v1_sql = (Path(__file__).resolve().parents[1] / "src" / "scheduling" / "schema.sql").read_text()
    scope = "d82717a7-af7c-456d-92d3-105747a54145"
    now = datetime.now(UTC).isoformat()

    model = Configuration.model_validate(artificial)
    raw_cfg = model.model_dump(mode="json", by_alias=True)
    request_hash = digest([None, raw_cfg])
    stored_cfg = deepcopy(raw_cfg)
    stored_cfg["staff"][0]["employeeNumber"] = 1
    snapshot = {"configuration": stored_cfg, "effectivePolicy": effective_policy(stored_cfg)}
    config_id = str(uuid4())
    saved_response = {"configurationId": config_id, **snapshot}

    with sqlite3.connect(path) as db:
        db.execute("PRAGMA foreign_keys=ON")
        db.executescript(v1_sql)
        db.execute("INSERT INTO workspaces VALUES (?,?,?)", (scope, "LOCAL", now))
        db.execute(
            "INSERT INTO staff_registry VALUES (?,?,?,?)",
            (stored_cfg["staff"][0]["staffId"], scope, 1, now),
        )
        db.execute(
            "INSERT INTO configuration_versions VALUES (?,?,?,?,?,?,?,?)",
            (config_id, scope, "2026-11", 1, POLICY_VERSION, encoded(snapshot), digest(snapshot), now),
        )
        db.execute("INSERT INTO configuration_heads VALUES (?,?,?)", (scope, "2026-11", config_id))
        db.execute(
            "INSERT INTO idempotency_requests VALUES (?,'configuration',?,?,200,?,?)",
            (scope, "legacy-req-1", request_hash, encoded(saved_response), now),
        )
        assert db.execute("SELECT version FROM schema_migrations").fetchall() == [(1,)]

    # Open with Repository to trigger v2 migration
    repo = Repository(path)
    assert repo.workspace() == scope

    with sqlite3.connect(path) as db:
        from scheduling.repository import MIGRATIONS
        assert db.execute("SELECT version FROM schema_migrations ORDER BY version").fetchall() == [
            (v,) for v, _ in MIGRATIONS
        ]
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        assert {"runs", "run_results"} <= tables

    # T04-05 regression: readback, idempotent replay, employee number continuity
    assert repo.read(scope, "2026-11") == saved_response
    assert repo.save(scope, model, None, "legacy-req-1") == saved_response

    # Next save allocates employeeNumber=2 for a newly added staff member while preserving #1
    updated = deepcopy(artificial)
    updated["staff"][0]["employeeNumber"] = 1
    updated["staff"].append(
        {
            **deepcopy(updated["staff"][0]),
            "staffId": uid(99),
            "employeeNumber": None,
            "name": "人工乙",
        }
    )
    saved_v2 = repo.save(scope, Configuration.model_validate(updated), config_id, "post-migration-req-2")
    assert saved_v2["configuration"]["staff"][0]["employeeNumber"] == 1
    assert saved_v2["configuration"]["staff"][1]["employeeNumber"] == 2


def test_fresh_database_migrates_to_v2_and_supports_t04_t05_roundtrip(tmp_path, artificial):
    path = tmp_path / "fresh.sqlite3"
    repo = Repository(path)
    scope = repo.workspace()
    config = Configuration.model_validate(artificial)

    saved = repo.save(scope, config, None, "fresh-k1")
    assert saved["configuration"]["staff"][0]["employeeNumber"] == 1

    reopened = Repository(path)
    assert reopened.read(scope, "2026-11") == saved
    assert reopened.save(scope, config, None, "fresh-k1") == saved

    with sqlite3.connect(path) as db:
        from scheduling.repository import MIGRATIONS
        assert db.execute("SELECT version FROM schema_migrations ORDER BY version").fetchall() == [
            (v,) for v, _ in MIGRATIONS
        ]


# ---------------------------------------------------------------------------
# Task 1.2: Scope FKs, uniqueness, CHECK constraints & month queries
# ---------------------------------------------------------------------------


def test_runs_and_run_results_enforce_scope_fk_uniqueness_and_checks(tmp_path, artificial):
    path = tmp_path / "constraints.sqlite3"
    repo = Repository(path)
    scope_a = repo.workspace()
    scope_b = str(uuid4())
    with sqlite3.connect(path) as db:
        db.execute("INSERT INTO workspaces VALUES (?,'LOCAL','2026-11-01T00:00:00Z')", (scope_b,))

    cfg_a = repo.save(scope_a, Configuration.model_validate(artificial), None, "cfg-a")
    run_a = repo.create_run(
        scope_a,
        configuration_id=cfg_a["configurationId"],
        key="run-a",
        seed=7,
        budget_ms=5000,
        accept_missing_requests=True,
        confirmed_missing_staff_ids=[uid(4)],
    )

    now = datetime.now(UTC).isoformat()
    with sqlite3.connect(path) as db:
        db.execute("PRAGMA foreign_keys=ON")

        # Cross-workspace configuration FK rejected
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(
                "INSERT INTO runs VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,NULL)",
                (
                    str(uuid4()), scope_b, cfg_a["configurationId"], "2026-11", "COMFORT",
                    "{}", "h", 1, 1000, "QUEUED", None, "{}", now, None, None, None,
                ),
            )

        # Cross-month configuration FK rejected
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(
                "INSERT INTO runs VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,NULL)",
                (
                    str(uuid4()), scope_a, cfg_a["configurationId"], "2026-12", "COMFORT",
                    "{}", "h", 1, 1000, "QUEUED", None, "{}", now, None, None, None,
                ),
            )

        # Invalid mode, non-positive budget_ms, invalid job_state, COMPLETED without outcome
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(
                "INSERT INTO runs VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,NULL)",
                (
                    str(uuid4()), scope_a, cfg_a["configurationId"], "2026-11", "HOURS_TARGET",
                    "{}", "h", 1, 1000, "QUEUED", None, "{}", now, None, None, None,
                ),
            )
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(
                "INSERT INTO runs VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,NULL)",
                (
                    str(uuid4()), scope_a, cfg_a["configurationId"], "2026-11", "COMFORT",
                    "{}", "h", 1, 0, "QUEUED", None, "{}", now, None, None, None,
                ),
            )
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(
                "INSERT INTO runs VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,NULL)",
                (
                    str(uuid4()), scope_a, cfg_a["configurationId"], "2026-11", "COMFORT",
                    "{}", "h", 1, 1000, "COMPLETED", None, "{}", now, now, now, None,
                ),
            )

        # Cross-workspace run_results FK rejected
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(
                "INSERT INTO run_results VALUES (?,?,?,?,?,?,?,?,?,?)",
                (str(uuid4()), scope_b, run_a["runId"], "{}", None, "{}", "nh", None, now, None),
            )

        # Partial final fields (final_json set without final_hash/finalized_at) rejected
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(
                "INSERT INTO run_results VALUES (?,?,?,?,?,?,?,?,?,?)",
                (str(uuid4()), scope_a, run_a["runId"], "{}", "{}", "{}", "nh", None, now, None),
            )

        # Valid 1-to-1 run_results row succeeds; second row for same run_id rejected
        db.execute(
            "INSERT INTO run_results VALUES (?,?,?,?,?,?,?,?,?,?)",
            (str(uuid4()), scope_a, run_a["runId"], "{}", None, "{}", "nh", None, now, None),
        )
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(
                "INSERT INTO run_results VALUES (?,?,?,?,?,?,?,?,?,?)",
                (str(uuid4()), scope_a, run_a["runId"], "{}", None, "{}", "nh2", None, now, None),
            )

        # ON DELETE RESTRICT prevents deleting referenced configuration_versions
        with pytest.raises(sqlite3.IntegrityError):
            db.execute("DELETE FROM configuration_versions WHERE id=?", (cfg_a["configurationId"],))


def test_month_queries_separate_all_runs_from_published_schedules(tmp_path):
    path = tmp_path / "queries.sqlite3"
    repo = Repository(path)
    scope = repo.workspace()

    cfg_nov = repo.save(scope, Configuration.model_validate(_make_backfill_month_config(month="2026-11")), None, "nov-1")
    cfg_dec = repo.save(
        scope,
        Configuration.model_validate(_make_backfill_month_config(month="2026-12", staff1_leave_dates=["2026-12-07"])),
        None,
        "dec-1",
    )

    solved_nov = _solve_for_saved(cfg_nov, seed=3)

    run_published = repo.create_run(scope, configuration_id=cfg_nov["configurationId"], key="r1", seed=3, budget_ms=8000)
    repo.save_normal_checkpoint(scope, run_published["runId"], solved_nov.month_input, solved_nov.normal_snapshot)
    repo.publish_final_result(
        scope,
        run_published["runId"],
        solved_nov.month_input,
        solved_nov.normal_snapshot,
        solved_nov.final_snapshot,
    )

    run_checkpoint_only = repo.create_run(scope, configuration_id=cfg_nov["configurationId"], key="r2", seed=3, budget_ms=8000)
    repo.save_normal_checkpoint(scope, run_checkpoint_only["runId"], solved_nov.month_input, solved_nov.normal_snapshot)
    repo.transition_run_state(
        scope, run_checkpoint_only["runId"], expected_states=("QUEUED",), new_state="INTERRUPTED"
    )

    run_queued = repo.create_run(scope, configuration_id=cfg_nov["configurationId"], key="r3", seed=3, budget_ms=8000)
    repo.transition_run_state(
        scope, run_queued["runId"], expected_states=("QUEUED",), new_state="INTERRUPTED"
    )
    run_dec = repo.create_run(scope, configuration_id=cfg_dec["configurationId"], key="r-dec", seed=3, budget_ms=8000)

    all_nov = repo.list_runs(scope, "2026-11", page=1, page_size=2)
    assert all_nov["total"] == 3
    assert all_nov["page"] == 1
    assert all_nov["pageSize"] == 2
    assert len(all_nov["items"]) == 2
    all_nov_page2 = repo.list_runs(scope, "2026-11", page=2, page_size=2)
    assert len(all_nov_page2["items"]) == 1
    nov_ids = [item["runId"] for item in [*all_nov["items"], *all_nov_page2["items"]]]
    assert set(nov_ids) == {run_published["runId"], run_checkpoint_only["runId"], run_queued["runId"]}

    # Diagnostic checkpoint-only run MUST NOT appear in published schedules
    published_nov = repo.list_published_runs(scope, "2026-11")
    assert published_nov["total"] == 1
    assert [item["runId"] for item in published_nov["items"]] == [run_published["runId"]]

    # Month isolation
    dec_list = repo.list_runs(scope, "2026-12")
    assert [item["runId"] for item in dec_list["items"]] == [run_dec["runId"]]


# ---------------------------------------------------------------------------
# Task 2.1: Atomic immutable input, idempotency, workspace & version isolation
# ---------------------------------------------------------------------------


def test_create_run_atomic_idempotency_missing_confirmation_and_config_immutability(tmp_path, artificial):
    path = tmp_path / "idempotency.sqlite3"
    repo = Repository(path)
    scope = repo.workspace()

    saved_v1 = repo.save(scope, Configuration.model_validate(artificial), None, "cfg-1")

    # Missing requests require explicit matching confirmation (API-REQ-009 / D-API-04)
    with pytest.raises(Conflict, match="MISSING_REQUESTS_CONFIRMATION_REQUIRED") as exc_info:
        repo.create_run(scope, configuration_id=saved_v1["configurationId"], key="run-k1", seed=5, budget_ms=10000)
    assert exc_info.value.details == {"month": "2026-11", "missingStaffIds": [uid(4)]}

    # Stale/wrong confirmed list rejected and does not consume key or create run
    with pytest.raises(Conflict, match="MISSING_REQUESTS_CONFIRMATION_REQUIRED"):
        repo.create_run(
            scope,
            configuration_id=saved_v1["configurationId"],
            key="run-k1",
            seed=5,
            budget_ms=10000,
            accept_missing_requests=True,
            confirmed_missing_staff_ids=[],
        )
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT count(*) FROM runs").fetchone()[0] == 0
        assert db.execute("SELECT count(*) FROM idempotency_requests WHERE operation='run_create'").fetchone()[0] == 0

    # Injecting failure into idempotency_requests rolls back runs insert atomically
    with sqlite3.connect(path) as db:
        db.execute(
            "CREATE TRIGGER fail_idem BEFORE INSERT ON idempotency_requests "
            "WHEN NEW.operation='run_create' BEGIN SELECT RAISE(ABORT, 'idem-boom'); END"
        )
    with pytest.raises(sqlite3.IntegrityError, match="idem-boom"):
        repo.create_run(
            scope,
            configuration_id=saved_v1["configurationId"],
            key="run-k1",
            seed=5,
            budget_ms=10000,
            accept_missing_requests=True,
            confirmed_missing_staff_ids=[uid(4)],
        )
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT count(*) FROM runs").fetchone()[0] == 0
        db.execute("DROP TRIGGER fail_idem")

    # Valid creation succeeds
    created = repo.create_run(
        scope,
        configuration_id=saved_v1["configurationId"],
        key="run-k1",
        seed=5,
        budget_ms=10000,
        accept_missing_requests=True,
        confirmed_missing_staff_ids=[uid(4)],
    )
    assert created["jobState"] == "QUEUED"
    assert created["outcome"] is None
    assert created["inputSnapshot"]["modelVersion"] == MODEL_VERSION
    assert created["inputSnapshot"]["policyVersion"] == POLICY_VERSION
    assert created["inputSnapshot"]["configuration"] == saved_v1["configuration"]
    assert created["inputSnapshot"]["effectivePolicy"] == saved_v1["effectivePolicy"]
    assert created["inputSnapshot"]["missingRequestsConfirmation"] == {
        "acceptMissingRequests": True,
        "confirmedMissingStaffIds": [uid(4)],
        "missingStaffIds": [uid(4)],
    }

    # Same key + same payload replays original run
    replayed = repo.create_run(
        scope,
        configuration_id=saved_v1["configurationId"],
        key="run-k1",
        seed=5,
        budget_ms=10000,
        accept_missing_requests=True,
        confirmed_missing_staff_ids=[uid(4)],
    )
    assert replayed == created
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT count(*) FROM runs").fetchone()[0] == 1

    # Same key + different payload raises IDEMPOTENCY_CONFLICT
    with pytest.raises(Conflict, match="IDEMPOTENCY_CONFLICT"):
        repo.create_run(
            scope,
            configuration_id=saved_v1["configurationId"],
            key="run-k1",
            seed=99,
            budget_ms=10000,
            accept_missing_requests=True,
            confirmed_missing_staff_ids=[uid(4)],
        )

    # Mutating current month configuration after creating run does NOT alter frozen inputSnapshot
    modified = deepcopy(saved_v1["configuration"])
    modified["staff"][0]["name"] = "改名後員工"
    saved_v2 = repo.save(scope, Configuration.model_validate(modified), saved_v1["configurationId"], "cfg-2")
    assert saved_v2["configuration"]["staff"][0]["name"] == "改名後員工"

    fetched = repo.get_run(scope, created["runId"])
    assert fetched is not None
    assert fetched["configurationId"] == saved_v1["configurationId"]
    assert fetched["inputSnapshot"]["configuration"]["staff"][0]["name"] == "人工甲"
    assert fetched["inputHash"] == created["inputHash"]


def test_create_run_two_workspaces_same_month_isolation(tmp_path, artificial):
    path = tmp_path / "isolation.sqlite3"
    repo = Repository(path)
    scope_a = repo.workspace()
    scope_b = str(uuid4())
    with sqlite3.connect(path) as db:
        db.execute("INSERT INTO workspaces VALUES (?,'LOCAL','2026-11-01T00:00:00Z')", (scope_b,))

    cfg_a_raw = deepcopy(artificial)
    cfg_b_raw = deepcopy(artificial)
    cfg_b_raw["staff"][0]["staffId"] = uid(54)
    cfg_b_raw["staff"][0]["name"] = "工作空間乙員工"

    saved_a = repo.save(scope_a, Configuration.model_validate(cfg_a_raw), None, "same-cfg-key")
    saved_b = repo.save(scope_b, Configuration.model_validate(cfg_b_raw), None, "same-cfg-key")

    # Both workspaces can use the exact same run idempotency key for the same month
    run_a = repo.create_run(
        scope_a,
        configuration_id=saved_a["configurationId"],
        key="same-run-key",
        seed=1,
        budget_ms=5000,
        accept_missing_requests=True,
        confirmed_missing_staff_ids=[uid(4)],
    )
    run_b = repo.create_run(
        scope_b,
        configuration_id=saved_b["configurationId"],
        key="same-run-key",
        seed=1,
        budget_ms=5000,
        accept_missing_requests=True,
        confirmed_missing_staff_ids=[uid(54)],
    )
    assert run_a["runId"] != run_b["runId"]

    # Cross-workspace queries and operations are strictly isolated
    assert repo.get_run(scope_b, run_a["runId"]) is None
    assert repo.get_run(scope_a, run_b["runId"]) is None
    assert [item["runId"] for item in repo.list_runs(scope_a, "2026-11")["items"]] == [run_a["runId"]]
    assert [item["runId"] for item in repo.list_runs(scope_b, "2026-11")["items"]] == [run_b["runId"]]

    with pytest.raises(NotFound):
        repo.create_run(
            scope_b,
            configuration_id=saved_a["configurationId"],
            key="cross-scope",
            seed=1,
            budget_ms=5000,
            accept_missing_requests=True,
            confirmed_missing_staff_ids=[uid(4)],
        )


# ---------------------------------------------------------------------------
# Task 2.2: Normal checkpoint, verified final publish, & crash rollback
# ---------------------------------------------------------------------------


def test_normal_checkpoint_and_verified_final_publish_rejects_unverified_snapshots(tmp_path):
    path = tmp_path / "verify_publish.sqlite3"
    repo = Repository(path)
    scope = repo.workspace()

    saved = repo.save(scope, Configuration.model_validate(_make_backfill_month_config()), None, "cfg-v")
    solved = _solve_for_saved(saved, seed=11)
    run = repo.create_run(scope, configuration_id=saved["configurationId"], key="run-v", seed=11, budget_ms=8000)

    # Tampered normal snapshot (wrong score) is rejected BEFORE writing to SQLite
    bad_score = list(solved.normal_snapshot.score)
    bad_score[0] = bad_score[0] + 99
    tampered_normal = NormalSnapshot(
        actual_assignments=solved.normal_snapshot.actual_assignments,
        virtual_assignments=solved.normal_snapshot.virtual_assignments,
        traced_assignments=solved.normal_snapshot.traced_assignments,
        weekly_targets=solved.normal_snapshot.weekly_targets,
        metrics=solved.normal_snapshot.metrics,
        score=tuple(bad_score),
        proven_prefix=solved.normal_snapshot.proven_prefix,
        saturday_pair_count=solved.normal_snapshot.saturday_pair_count,
        saturday_pair_proven=solved.normal_snapshot.saturday_pair_proven,
        role_closures=solved.normal_snapshot.role_closures,
        substitution_needs=solved.normal_snapshot.substitution_needs,
    )
    with pytest.raises(SnapshotValidationError):
        repo.save_normal_checkpoint(scope, run["runId"], solved.month_input, tampered_normal)
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT count(*) FROM run_results").fetchone()[0] == 0

    # Valid normal checkpoint persists; run is NOT yet published
    cp = repo.save_normal_checkpoint(
        scope,
        run["runId"],
        solved.month_input,
        solved.normal_snapshot,
        solver_info={"status": solved.status, "stopReason": solved.stop_reason, "proofScope": solved.proof_scope},
    )
    assert cp["hasNormalCheckpoint"] is True
    assert cp["hasFinalSolution"] is False
    assert repo.list_published_runs(scope, "2026-11")["total"] == 0

    # Tampered final snapshot is rejected BEFORE writing
    tampered_final = FinalSnapshot(
        assignments=solved.final_snapshot.assignments,
        backfill_assignments=solved.final_snapshot.backfill_assignments,
        traced_assignments=solved.final_snapshot.traced_assignments,
        backfill_steps=solved.final_snapshot.backfill_steps,
        pre_rest_traces=solved.final_snapshot.pre_rest_traces,
        remaining_shortfalls=solved.final_snapshot.remaining_shortfalls,
        staff_summaries=solved.final_snapshot.staff_summaries,
        final_saturday_pair_count=solved.final_snapshot.final_saturday_pair_count + 99,
    )
    with pytest.raises(SnapshotValidationError):
        repo.publish_final_result(scope, run["runId"], solved.month_input, solved.normal_snapshot, tampered_final)

    mid = repo.get_run(scope, run["runId"])
    assert mid["hasNormalCheckpoint"] is True
    assert mid["hasFinalSolution"] is False
    assert mid["jobState"] != "COMPLETED"

    # Valid final snapshot publishes atomically with COMPLETED/SOLVED
    pub = repo.publish_final_result(
        scope,
        run["runId"],
        solved.month_input,
        solved.normal_snapshot,
        solved.final_snapshot,
        solver_info={"status": solved.status, "stopReason": solved.stop_reason, "proofScope": solved.proof_scope},
    )
    assert pub["jobState"] == "COMPLETED"
    assert pub["outcome"] == "SOLVED"
    assert pub["hasFinalSolution"] is True

    # Already-finalized result cannot be overwritten
    with pytest.raises(Conflict, match="RESULT_ALREADY_FINALIZED|RUN_STATE_CONFLICT"):
        repo.publish_final_result(scope, run["runId"], solved.month_input, solved.normal_snapshot, solved.final_snapshot)


def test_final_publish_interruption_preserves_prior_version_and_current_checkpoint_after_restart(tmp_path):
    """API-REQ-004 delta scenario: interrupted final publish rolls back cleanly across restart."""
    path = tmp_path / "publish_rollback.sqlite3"
    repo = Repository(path)
    scope = repo.workspace()

    # Version A: completed and published
    cfg_a = repo.save(
        scope,
        Configuration.model_validate(_make_backfill_month_config(staff1_leave_dates=["2026-11-02"])),
        None,
        "cfg-a",
    )
    solved_a = _solve_for_saved(cfg_a, seed=11)
    run_a = repo.create_run(scope, configuration_id=cfg_a["configurationId"], key="run-a", seed=11, budget_ms=8000)
    repo.save_normal_checkpoint(scope, run_a["runId"], solved_a.month_input, solved_a.normal_snapshot)
    repo.publish_final_result(
        scope,
        run_a["runId"],
        solved_a.month_input,
        solved_a.normal_snapshot,
        solved_a.final_snapshot,
    )

    # Version B: modified leave, normal checkpoint saved, final publish interrupted mid-transaction
    cfg_b_raw = _make_backfill_month_config(staff1_leave_dates=["2026-11-09"])
    for idx, person in enumerate(cfg_b_raw["staff"], start=1):
        person["employeeNumber"] = idx
    cfg_b = repo.save(scope, Configuration.model_validate(cfg_b_raw), cfg_a["configurationId"], "cfg-b")
    solved_b = _solve_for_saved(cfg_b, seed=29)
    run_b = repo.create_run(scope, configuration_id=cfg_b["configurationId"], key="run-b", seed=29, budget_ms=8000)
    repo.transition_run_state(scope, run_b["runId"], expected_states=("QUEUED",), new_state="RUNNING")
    cp_b = repo.save_normal_checkpoint(scope, run_b["runId"], solved_b.month_input, solved_b.normal_snapshot)

    # Inject a failure AFTER run_results update, right when runs transitions to COMPLETED
    with sqlite3.connect(path) as db:
        db.execute(
            "CREATE TRIGGER abort_publish BEFORE UPDATE ON runs "
            "WHEN NEW.job_state='COMPLETED' BEGIN SELECT RAISE(ABORT, 'publish-interrupted'); END"
        )

    with pytest.raises(sqlite3.IntegrityError, match="publish-interrupted"):
        repo.publish_final_result(
            scope,
            run_b["runId"],
            solved_b.month_input,
            solved_b.normal_snapshot,
            solved_b.final_snapshot,
        )

    with sqlite3.connect(path) as db:
        db.execute("DROP TRIGGER abort_publish")

    # Restart: reopen fresh Repository instance from disk
    restarted = Repository(path)

    # Version A remains completely intact
    read_a = restarted.get_run(scope, run_a["runId"])
    assert read_a is not None
    assert read_a["jobState"] == "COMPLETED"
    assert read_a["outcome"] == "SOLVED"
    assert read_a["hasNormalCheckpoint"] is True
    assert read_a["hasFinalSolution"] is True
    assert read_a["inputSnapshot"]["configuration"] == cfg_a["configuration"]
    assert deserialize_final_snapshot(read_a["finalSnapshot"]) == solved_a.final_snapshot

    # Version B retains original input + normal checkpoint, has NO published final solution or COMPLETED state
    read_b = restarted.get_run(scope, run_b["runId"])
    assert read_b is not None
    assert read_b["jobState"] == "RUNNING"
    assert read_b["outcome"] is None
    assert read_b["finishedAt"] is None
    assert read_b["hasNormalCheckpoint"] is True
    assert read_b["normalHash"] == cp_b["normalHash"]
    assert read_b["hasFinalSolution"] is False
    assert read_b["finalHash"] is None
    assert read_b["finalizedAt"] is None
    assert read_b["finalSnapshot"] is None
    assert read_b["inputSnapshot"]["configuration"] == cfg_b["configuration"]
    assert deserialize_normal_snapshot(read_b["normalSnapshot"]) == solved_b.normal_snapshot

    # Published schedule list contains ONLY Version A
    published = restarted.list_published_runs(scope, "2026-11")
    assert [item["runId"] for item in published["items"]] == [run_a["runId"]]

    # Verify DB columns directly: run_results for B has NULL final_* columns
    with sqlite3.connect(path) as db:
        row = db.execute(
            "SELECT final_json, final_hash, finalized_at FROM run_results WHERE run_id=?",
            (run_b["runId"],),
        ).fetchone()
        assert row == (None, None, None)


# ---------------------------------------------------------------------------
# Task 2.3: Field-by-field two-version readback vs apply-month-backfill
# ---------------------------------------------------------------------------


def test_two_month_versions_roundtrip_field_by_field_against_apply_month_backfill(tmp_path):
    """T18 storage evidence: two versions in same month round-trip every field losslessly."""
    path = tmp_path / "two_versions.sqlite3"
    repo = Repository(path)
    scope = repo.workspace()

    # Version 1: staff1 off 2026-11-02 (triggers fixed-role closure on Monday 2026-11-02)
    cfg_1 = repo.save(
        scope,
        Configuration.model_validate(_make_backfill_month_config(staff1_leave_dates=["2026-11-02"])),
        None,
        "ver-1-cfg",
    )
    solved_1 = _solve_for_saved(cfg_1, seed=17)
    run_1 = repo.create_run(scope, configuration_id=cfg_1["configurationId"], key="ver-1-run", seed=17, budget_ms=8000)
    repo.save_normal_checkpoint(
        scope,
        run_1["runId"],
        solved_1.month_input,
        solved_1.normal_snapshot,
        solver_info={"status": solved_1.status, "stopReason": solved_1.stop_reason, "proofScope": solved_1.proof_scope},
    )
    repo.publish_final_result(
        scope,
        run_1["runId"],
        solved_1.month_input,
        solved_1.normal_snapshot,
        solved_1.final_snapshot,
        solver_info={"status": solved_1.status, "stopReason": solved_1.stop_reason, "proofScope": solved_1.proof_scope},
    )

    # Version 2: modify leave to 2026-11-09 & 2026-11-16, different seed
    cfg_2_raw = _make_backfill_month_config(staff1_leave_dates=["2026-11-09", "2026-11-16"])
    for idx, person in enumerate(cfg_2_raw["staff"], start=1):
        person["employeeNumber"] = idx
    cfg_2 = repo.save(scope, Configuration.model_validate(cfg_2_raw), cfg_1["configurationId"], "ver-2-cfg")
    solved_2 = _solve_for_saved(cfg_2, seed=42)
    run_2 = repo.create_run(scope, configuration_id=cfg_2["configurationId"], key="ver-2-run", seed=42, budget_ms=8000)
    repo.save_normal_checkpoint(
        scope,
        run_2["runId"],
        solved_2.month_input,
        solved_2.normal_snapshot,
        solver_info={"status": solved_2.status, "stopReason": solved_2.stop_reason, "proofScope": solved_2.proof_scope},
    )
    repo.publish_final_result(
        scope,
        run_2["runId"],
        solved_2.month_input,
        solved_2.normal_snapshot,
        solved_2.final_snapshot,
        solver_info={"status": solved_2.status, "stopReason": solved_2.stop_reason, "proofScope": solved_2.proof_scope},
    )

    # Restart repository and verify both versions field-by-field
    restarted = Repository(path)
    published = restarted.list_published_runs(scope, "2026-11")
    assert published["total"] == 2
    assert {item["runId"] for item in published["items"]} == {run_1["runId"], run_2["runId"]}

    for run_id, expected_cfg, expected_seed, expected_solved in (
        (run_1["runId"], cfg_1, 17, solved_1),
        (run_2["runId"], cfg_2, 42, solved_2),
    ):
        stored = restarted.get_run(scope, run_id)
        assert stored is not None
        assert stored["configurationId"] == expected_cfg["configurationId"]
        assert stored["seed"] == expected_seed
        assert stored["inputSnapshot"]["configuration"] == expected_cfg["configuration"]
        assert stored["inputSnapshot"]["effectivePolicy"] == expected_cfg["effectivePolicy"]

        # Exact 19-component objectives JSON representation (decimal integer strings per D-DATA-02)
        objectives = stored["normalSnapshot"]["objectives"]
        assert len(objectives) == 19
        for idx, (obj, expected_val) in enumerate(zip(objectives, expected_solved.normal_snapshot.score, strict=True), start=1):
            assert obj["layer"] == idx
            assert isinstance(obj["numerator"], str) and isinstance(obj["denominator"], str)
            assert obj["isProvenOptimal"] == (idx <= expected_solved.normal_snapshot.proven_prefix)
            assert Fraction(int(obj["numerator"]), int(obj["denominator"])) == Fraction(expected_val)

        # Full NormalSnapshot & FinalSnapshot field-by-field comparison
        rt_normal = deserialize_normal_snapshot(stored["normalSnapshot"])
        rt_final = deserialize_final_snapshot(stored["finalSnapshot"])
        assert rt_normal == expected_solved.normal_snapshot
        assert rt_final == expected_solved.final_snapshot

        # Reconstruct MonthInput purely from persisted DB rows and independently re-verify
        rt_month_input = reconstruct_month_input(stored["inputSnapshot"], stored["normalSnapshot"])
        assert rt_month_input.seed == expected_solved.month_input.seed
        assert rt_month_input.rest_plans == expected_solved.month_input.rest_plans
        assert verify_normal_snapshot(rt_month_input, rt_normal) == ()
        assert verify_final_snapshot(rt_month_input, rt_normal, rt_final) == ()

        # Confirm role closures, backfill, pre-rest traces, & traced assignment sources survived cleanly
        assert len(rt_normal.role_closures) >= 1
        assert len(rt_final.backfill_assignments) >= 1
        assert len(rt_final.backfill_steps) >= 1
        assert len(rt_final.pre_rest_traces) >= 1
        assert any(s.backfill_minutes > 0 for s in rt_final.staff_summaries)
        normal_sources = {a.source for a in rt_normal.traced_assignments}
        assert "FIXED" in normal_sources or "NORMAL_SYSTEM" in normal_sources
        final_sources = {a.source for a in rt_final.traced_assignments}
        assert "EXTRA_BACKFILL" in final_sources
        for summary in rt_final.staff_summaries:
            assert summary.final_minutes == summary.normal_minutes + summary.backfill_minutes
            if summary.capacity_minutes > 0:
                assert summary.normal_ratio == Fraction(summary.normal_minutes, summary.capacity_minutes)


def test_state_transitions_checkpoint_mismatch_and_config_version_guards(tmp_path):
    path = tmp_path / "guards.sqlite3"
    repo = Repository(path)
    scope_a = repo.workspace()
    scope_b = str(uuid4())
    with sqlite3.connect(path) as db:
        db.execute("INSERT INTO workspaces VALUES (?,'LOCAL','2026-11-01T00:00:00Z')", (scope_b,))

    cfg_1 = repo.save(
        scope_a,
        Configuration.model_validate(_make_backfill_month_config(staff1_leave_dates=["2026-11-02"])),
        None,
        "g-cfg-1",
    )
    cfg_2_raw = _make_backfill_month_config(staff1_leave_dates=["2026-11-09"])
    for idx, person in enumerate(cfg_2_raw["staff"], start=1):
        person["employeeNumber"] = idx
    cfg_2 = repo.save(scope_a, Configuration.model_validate(cfg_2_raw), cfg_1["configurationId"], "g-cfg-2")

    # Historical configuration version lookup & cross-workspace isolation
    hist_1 = repo.read_configuration_version(scope_a, cfg_1["configurationId"])
    assert hist_1 is not None
    assert hist_1["configuration"] == cfg_1["configuration"]
    assert repo.read_configuration_version(scope_b, cfg_1["configurationId"]) is None

    solved_1a = _solve_for_saved(cfg_1, seed=11)
    solved_1b = _solve_for_saved(cfg_1, seed=99)
    solved_2 = _solve_for_saved(cfg_2, seed=11)

    run_1 = repo.create_run(scope_a, configuration_id=cfg_1["configurationId"], key="g-run-1", seed=11, budget_ms=5000)

    # Rejects direct COMPLETED + SOLVED transition without atomic final publish
    with pytest.raises(Conflict, match="USE_PUBLISH_FINAL_RESULT"):
        repo.transition_run_state(
            scope_a,
            run_1["runId"],
            expected_states=("QUEUED",),
            new_state="COMPLETED",
            outcome="SOLVED",
        )

    # Rejects wrong expected_states
    with pytest.raises(Conflict, match="RUN_STATE_CONFLICT"):
        repo.transition_run_state(scope_a, run_1["runId"], expected_states=("RUNNING",), new_state="INTERRUPTED")

    # Rejects snapshot from different configuration version
    with pytest.raises(Conflict, match="INPUT_SNAPSHOT_MISMATCH"):
        repo.save_normal_checkpoint(scope_a, run_1["runId"], solved_2.month_input, solved_2.normal_snapshot)

    # Rejects cross-workspace checkpoint save and final publish
    with pytest.raises(NotFound, match="RUN_NOT_FOUND"):
        repo.save_normal_checkpoint(scope_b, run_1["runId"], solved_1a.month_input, solved_1a.normal_snapshot)
    with pytest.raises(NotFound, match="RUN_NOT_FOUND"):
        repo.publish_final_result(
            scope_b,
            run_1["runId"],
            solved_1a.month_input,
            solved_1a.normal_snapshot,
            solved_1a.final_snapshot,
        )

    # Save normal checkpoint for solved_1a; publishing a different normal snapshot must fail unconditionally
    repo.save_normal_checkpoint(scope_a, run_1["runId"], solved_1a.month_input, solved_1a.normal_snapshot)
    assert (
        solved_1b.normal_snapshot != solved_1a.normal_snapshot
        or solved_1b.month_input.rest_plans != solved_1a.month_input.rest_plans
    ), "Test precondition failed: seeds must produce distinct normal snapshots"
    with pytest.raises(Conflict, match="NORMAL_CHECKPOINT_MISMATCH"):
        repo.publish_final_result(
            scope_a,
            run_1["runId"],
            solved_1b.month_input,
            solved_1b.normal_snapshot,
            solved_1b.final_snapshot,
        )

    # Overwriting an unfinalized checkpoint succeeds and updates normal_hash
    cp_updated = repo.save_normal_checkpoint(
        scope_a,
        run_1["runId"],
        solved_1b.month_input,
        solved_1b.normal_snapshot,
        solver_info={"status": solved_1b.status, "stopReason": "UPDATED_CHECKPOINT"},
    )
    assert cp_updated["hasNormalCheckpoint"] is True
    assert cp_updated["progress"]["stopReason"] == "UPDATED_CHECKPOINT"

    # Valid transition to RUNNING then FAILED preserves checkpoint for diagnostics while staying unpublished
    running = repo.transition_run_state(scope_a, run_1["runId"], expected_states=("QUEUED",), new_state="RUNNING")
    assert running["jobState"] == "RUNNING"
    assert running["startedAt"] is not None

    failed = repo.transition_run_state(
        scope_a,
        run_1["runId"],
        expected_states=("RUNNING",),
        new_state="FAILED",
        outcome="INTERNAL_ERROR",
        error={"code": "WORKER_CRASH", "message": "simulated worker error"},
    )
    assert failed["jobState"] == "FAILED"
    assert failed["outcome"] == "INTERNAL_ERROR"
    assert failed["error"] == {"code": "WORKER_CRASH", "message": "simulated worker error"}
    assert failed["hasNormalCheckpoint"] is True
    assert failed["hasFinalSolution"] is False
    assert repo.list_published_runs(scope_a, "2026-11")["total"] == 0

    # Terminal runs cannot accept checkpoints or transition out of terminal state
    with pytest.raises(Conflict, match="RUN_STATE_CONFLICT"):
        repo.save_normal_checkpoint(scope_a, run_1["runId"], solved_1b.month_input, solved_1b.normal_snapshot)
    with pytest.raises(Conflict, match="RUN_STATE_CONFLICT"):
        repo.transition_run_state(scope_a, run_1["runId"], expected_states=("FAILED",), new_state="RUNNING")


def test_terminal_and_published_runs_are_immutable_and_db_checks_reject_invalid_state_outcome(tmp_path):
    path = tmp_path / "terminal_immutability.sqlite3"
    repo = Repository(path)
    scope = repo.workspace()

    cfg = repo.save(scope, Configuration.model_validate(_make_backfill_month_config()), None, "t-cfg")
    solved = _solve_for_saved(cfg, seed=11)

    # Direct publish without prior checkpoint succeeds and preserves solver_info consistently
    run_pub = repo.create_run(scope, configuration_id=cfg["configurationId"], key="t-pub", seed=11, budget_ms=5000)
    assert run_pub["normalSnapshot"] is None
    assert run_pub["finalSnapshot"] is None
    assert run_pub["validation"] is None
    pub = repo.publish_final_result(
        scope,
        run_pub["runId"],
        solved.month_input,
        solved.normal_snapshot,
        solved.final_snapshot,
        solver_info={"status": solved.status, "stopReason": "DIRECT_PUBLISH"},
    )
    assert pub["jobState"] == "COMPLETED"
    assert pub["outcome"] == "SOLVED"
    assert pub["finalSnapshot"]["solverInfo"]["stopReason"] == "DIRECT_PUBLISH"

    # Replaying create_run after run is COMPLETED still replays the original QUEUED creation receipt
    replayed = repo.create_run(scope, configuration_id=cfg["configurationId"], key="t-pub", seed=11, budget_ms=5000)
    assert replayed == run_pub

    # Published COMPLETED/SOLVED run cannot be transitioned to any state
    for target_state, target_outcome in (
        ("RUNNING", None),
        ("FAILED", "INTERNAL_ERROR"),
        ("INTERRUPTED", None),
        ("COMPLETED", "INFEASIBLE"),
    ):
        with pytest.raises(Conflict, match="RUN_STATE_CONFLICT"):
            repo.transition_run_state(
                scope,
                run_pub["runId"],
                expected_states=("COMPLETED",),
                new_state=target_state,
                outcome=target_outcome,
            )

    # Check checkpoint-then-publish ALSO persists publish solver_info without mutating normal_hash
    run_two_step = repo.create_run(scope, configuration_id=cfg["configurationId"], key="t-two", seed=11, budget_ms=5000)
    cp = repo.save_normal_checkpoint(
        scope,
        run_two_step["runId"],
        solved.month_input,
        solved.normal_snapshot,
        solver_info={"status": "FEASIBLE", "stopReason": "ROUND1_DONE"},
    )
    pub2 = repo.publish_final_result(
        scope,
        run_two_step["runId"],
        solved.month_input,
        solved.normal_snapshot,
        solved.final_snapshot,
        solver_info={"status": "OPTIMAL", "stopReason": "ROUND2_DONE"},
    )
    assert pub2["normalHash"] == cp["normalHash"]
    assert pub2["finalSnapshot"]["solverInfo"] == {"status": "OPTIMAL", "stopReason": "ROUND2_DONE"}
    assert pub2["progress"]["stopReason"] == "ROUND2_DONE"

    # Active run cannot receive outcome='SOLVED' or non-null outcome via transition_run_state
    run_active = repo.create_run(scope, configuration_id=cfg["configurationId"], key="t-act", seed=11, budget_ms=5000)
    with pytest.raises(Conflict, match="USE_PUBLISH_FINAL_RESULT"):
        repo.transition_run_state(
            scope, run_active["runId"], expected_states=("QUEUED",), new_state="FAILED", outcome="SOLVED"
        )
    with pytest.raises(ValueError, match="outcome"):
        repo.transition_run_state(
            scope, run_active["runId"], expected_states=("QUEUED",), new_state="RUNNING", outcome="INFEASIBLE"
        )
    interrupted = repo.transition_run_state(
        scope, run_active["runId"], expected_states=("QUEUED",), new_state="INTERRUPTED"
    )
    assert interrupted["jobState"] == "INTERRUPTED"
    with pytest.raises(Conflict, match="RUN_STATE_CONFLICT"):
        repo.transition_run_state(
            scope, run_active["runId"], expected_states=("INTERRUPTED",), new_state="RUNNING"
        )

    # DB-level CHECK constraints forbid SOLVED on non-COMPLETED and outcome/finished_at on active states
    now = datetime.now(UTC).isoformat()
    with sqlite3.connect(path) as db:
        db.execute("PRAGMA foreign_keys=ON")
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(
                "INSERT INTO runs VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,NULL)",
                (
                    str(uuid4()), scope, cfg["configurationId"], "2026-11", "COMFORT",
                    "{}", "h", 1, 1000, "FAILED", "SOLVED", "{}", now, now, now, None,
                ),
            )
        with pytest.raises(sqlite3.IntegrityError):
            db.execute(
                "INSERT INTO runs VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,NULL)",
                (
                    str(uuid4()), scope, cfg["configurationId"], "2026-11", "COMFORT",
                    "{}", "h", 1, 1000, "RUNNING", "INFEASIBLE", "{}", now, now, None, None,
                ),
            )


def test_verification_rejects_forged_month_input_unknown_shift_and_corrupted_json(tmp_path):
    from dataclasses import replace
    from scheduling.domain import Assignment, TracedAssignment
    from scheduling.rest import MonthInput

    path = tmp_path / "verify_hardening.sqlite3"
    repo = Repository(path)
    scope = repo.workspace()

    cfg = repo.save(scope, Configuration.model_validate(_make_backfill_month_config()), None, "vh-cfg")
    solved = _solve_for_saved(cfg, seed=11)
    run = repo.create_run(scope, configuration_id=cfg["configurationId"], key="vh-run", seed=11, budget_ms=5000)

    # 1. Truncated month_input.days is rejected
    truncated_input = replace(solved.month_input, days=())
    assert verify_normal_snapshot(truncated_input, solved.normal_snapshot) != ()
    with pytest.raises(SnapshotValidationError):
        repo.save_normal_checkpoint(scope, run["runId"], truncated_input, solved.normal_snapshot)

    # 2. Forged capacity_minutes in rest_plans is rejected
    first_sid = next(iter(solved.month_input.rest_plans))
    forged_plans = dict(solved.month_input.rest_plans)
    forged_plans[first_sid] = replace(forged_plans[first_sid], capacity_minutes=999999)
    forged_input = replace(solved.month_input, rest_plans=forged_plans)
    assert verify_normal_snapshot(forged_input, solved.normal_snapshot) != ()

    # 3. Unknown shift_id returns validation error instead of raising KeyError
    bad_assign = replace(solved.normal_snapshot.actual_assignments[0], shift_id=UUID(uid(999)))
    unknown_shift_normal = replace(
        solved.normal_snapshot,
        actual_assignments=(bad_assign, *solved.normal_snapshot.actual_assignments[1:]),
    )
    errs_normal = verify_normal_snapshot(solved.month_input, unknown_shift_normal)
    assert errs_normal != ()
    errs_final = verify_final_snapshot(solved.month_input, unknown_shift_normal, solved.final_snapshot)
    assert errs_final != ()

    # 4. saturday_pair_proven=True with proven_prefix < 19 is rejected
    bad_sat_proven = replace(solved.normal_snapshot, proven_prefix=2, saturday_pair_proven=True)
    assert any("SATURDAY_PAIR_PROVEN" in e for e in verify_normal_snapshot(solved.month_input, bad_sat_proven))

    # 5. Missing/forged role_closures is rejected in verify_normal_snapshot
    no_closures = replace(solved.normal_snapshot, role_closures=())
    assert any("ROLE_CLOSURE" in e for e in verify_normal_snapshot(solved.month_input, no_closures))

    # 6. Extraneous traced row with stage=FINAL_EXTRA, source=FIXED is rejected in verify_final_snapshot
    bogus_trace = TracedAssignment(
        staff_id=solved.final_snapshot.assignments[0].staff_id,
        date=solved.final_snapshot.assignments[0].date,
        shift_id=solved.final_snapshot.assignments[0].shift_id,
        role_id=solved.final_snapshot.assignments[0].role_id,
        stage="FINAL_EXTRA",
        source="FIXED",
    )
    bad_traced_final = replace(
        solved.final_snapshot,
        traced_assignments=(*solved.final_snapshot.traced_assignments, bogus_trace),
    )
    assert verify_final_snapshot(solved.month_input, solved.normal_snapshot, bad_traced_final) != ()

    # 7. Corrupted JSON deserialization & reconstruct_month_input guards
    pub = repo.publish_final_result(
        scope, run["runId"], solved.month_input, solved.normal_snapshot, solved.final_snapshot
    )
    corrupt_norm = deepcopy(pub["normalSnapshot"])
    del corrupt_norm["normalization"]["restPlans"][str(first_sid)]
    with pytest.raises(ValueError):
        reconstruct_month_input(pub["inputSnapshot"], corrupt_norm)

    corrupt_sat_bool = deepcopy(pub["normalSnapshot"])
    corrupt_sat_bool["saturdayPairProven"] = "false"
    with pytest.raises(ValueError):
        deserialize_normal_snapshot(corrupt_sat_bool)

    corrupt_obj_len = deepcopy(pub["normalSnapshot"])
    corrupt_obj_len["objectives"] = corrupt_obj_len["objectives"][:-1]
    with pytest.raises(ValueError):
        deserialize_normal_snapshot(corrupt_obj_len)

    corrupt_ratio_den = deepcopy(pub["finalSnapshot"])
    corrupt_ratio_den["staffSummaries"][0]["normalRatio"] = {"numerator": "1", "denominator": "0"}
    with pytest.raises(ValueError):
        deserialize_final_snapshot(corrupt_ratio_den)


def test_missing_requests_pt_exclusion_stale_confirmation_and_list_ordering(tmp_path, artificial):
    path = tmp_path / "missing_and_list.sqlite3"
    repo = Repository(path)
    scope = repo.workspace()

    # Add a PT staff member with no request entry; PT is excluded from missing FT requests
    cfg_raw = deepcopy(artificial)
    cfg_raw["staff"].append(
        {
            "staffId": uid(77),
            "employeeNumber": None,
            "name": "兼職人員",
            "employmentType": "PT",
            "roleIds": [uid(2)],
            "availableWeekly": deepcopy(cfg_raw["staff"][0]["availableWeekly"]),
        }
    )
    cfg_raw["requests"] = [{"staffId": uid(4), "submissionState": "SUBMITTED", "days": []}]
    saved = repo.save(scope, Configuration.model_validate(cfg_raw), None, "pt-cfg")

    # Stale confirmed_missing_staff_ids when actual_missing is empty is rejected
    with pytest.raises(Conflict, match="MISSING_REQUESTS_CONFIRMATION_REQUIRED"):
        repo.create_run(
            scope,
            configuration_id=saved["configurationId"],
            key="stale-confirm",
            seed=1,
            budget_ms=5000,
            accept_missing_requests=True,
            confirmed_missing_staff_ids=[uid(4)],
        )

    # Valid run succeeds without needing PT confirmation
    r1 = repo.create_run(scope, configuration_id=saved["configurationId"], key="ok-1", seed=1, budget_ms=5000)
    repo.transition_run_state(scope, r1["runId"], expected_states=("QUEUED",), new_state="INTERRUPTED")
    r2 = repo.create_run(scope, configuration_id=saved["configurationId"], key="ok-2", seed=2, budget_ms=5000)

    # Descending order (newest first) & pagination validation
    listed = repo.list_runs(scope, "2026-11", page=1, page_size=20)
    assert [item["runId"] for item in listed["items"]] == [r2["runId"], r1["runId"]]
    assert "inputSnapshot" not in listed["items"][0]
    with pytest.raises(ValueError):
        repo.list_runs(scope, "2026-11", page=0)
    with pytest.raises(ValueError):
        repo.list_runs(scope, "2026-11", page_size=101)
    with pytest.raises(ValueError):
        repo.list_runs(scope, "2026-11", page=True)


def test_serialize_roundtrip_shared_shortfalls_substitution_needs_and_zero_capacity():
    from datetime import date
    from scheduling.domain import (
        Assignment,
        FinalSnapshot,
        Metrics,
        NormalSnapshot,
        PreRestTrace,
        RemainingShortfall,
        RoleClosureRecord,
        StageStaffSummary,
        SubstitutionNeed,
        TracedAssignment,
        WeeklyTargets,
    )
    from scheduling.snapshots import serialize_final_snapshot, serialize_normal_snapshot

    cfg = Configuration.model_validate(_make_backfill_month_config())
    mi = build_month_input(cfg, seed=1)
    wt = WeeklyTargets(
        weeks=(0,),
        staff_ids=(UUID(uid(301)),),
        late_targets=((0,),),
        ac_targets=((0,),),
        early_targets=((0,),),
        late_opportunities=((0,),),
        ac_opportunities=((0,),),
        early_opportunities=((0,),),
        forced_fixed_late=((0,),),
        forced_fixed_ac=((0,),),
        forced_fixed_early=((0,),),
    )
    metrics = Metrics(
        singles=(0,),
        hours=(0,),
        capacities=(0,),
        weekly_singles=((0,),),
        late=((0,),),
        ac=((0,),),
        early=((0,),),
        bc=((0,),),
        ab=((0,),),
        late_targets=((0,),),
        ac_targets=((0,),),
        early_targets=((0,),),
        other_patterns=None,
    )
    ns = NormalSnapshot(
        actual_assignments=(),
        virtual_assignments=(),
        traced_assignments=(),
        weekly_targets=wt,
        metrics=metrics,
        score=(0,) * 19,
        proven_prefix=19,
        saturday_pair_count=0,
        saturday_pair_proven=True,
        role_closures=(),
        substitution_needs=(
            SubstitutionNeed(
                date=date(2026, 11, 2),
                shift_id=UUID(uid(101)),
                role_id=UUID(uid(202)),
                original_staff_id=UUID(uid(301)),
                eligible_candidates=(UUID(uid(302)),),
                excluded_reasons={UUID(uid(303)): ("PERSONAL_OFF",)},
            ),
        ),
    )
    fs = FinalSnapshot(
        assignments=(),
        backfill_assignments=(),
        traced_assignments=(),
        backfill_steps=(),
        pre_rest_traces=(
            PreRestTrace(staff_id=UUID(uid(301)), date=date(2026, 11, 3), status="UNFILLED", filled_shifts=()),
        ),
        remaining_shortfalls=(
            RemainingShortfall(
                date=date(2026, 11, 2),
                weekday=1,
                shift_id=UUID(uid(101)),
                role_id=None,
                counting_mode="SHARED",
                target_count=3,
                assigned_count=2,
                shortfall=1,
                closed_roles=(UUID(uid(202)),),
            ),
        ),
        staff_summaries=(
            StageStaffSummary(
                staff_id=UUID(uid(301)),
                capacity_minutes=0,
                normal_minutes=0,
                backfill_minutes=0,
                final_minutes=0,
                normal_ratio=None,
                normal_singles=0,
                final_singles=0,
                normal_saturday_shifts=0,
                final_saturday_shifts=0,
                normal_saturday_pairs=0,
                final_saturday_pairs=0,
            ),
        ),
        final_saturday_pair_count=0,
    )

    assert deserialize_normal_snapshot(serialize_normal_snapshot(mi, ns)) == ns
    assert deserialize_final_snapshot(serialize_final_snapshot(fs)) == fs


def test_storage_and_snapshots_do_not_import_ortools():
    import os
    import subprocess
    import sys

    src_dir = str(Path(__file__).resolve().parents[1] / "src")
    code = (
        "import sys; "
        "import scheduling.repository, scheduling.snapshots; "
        "assert 'ortools' not in sys.modules, f'ortools imported: {[m for m in sys.modules if m.startswith(\"ortools\")]}'"
    )
    proc = subprocess.run(
        [sys.executable, "-c", code],
        env={**os.environ, "PYTHONPATH": src_dir},
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr



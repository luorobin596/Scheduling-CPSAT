import json
import sqlite3
from collections.abc import Mapping, Sequence
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from .calendar import expand
from .contracts import (
    ClinicSettingsPayload,
    Configuration,
    MonthlyLeavePayload,
    combine_configuration,
)
from .domain import FinalSnapshot, NormalSnapshot
from .policy import POLICY_VERSION, effective_policy
from .report_store import (
    DEFAULT_REPORT_TEMPLATE_VERSION,
    VALID_ARTIFACT_STATES,
    VALID_DELIVERY_STATES,
    ReportDeliveryMixin,
)
from .rest import MonthInput
from .snapshots import (
    VALID_JOB_STATES,
    VALID_OUTCOMES,
    SnapshotValidationError,
    build_input_snapshot,
    missing_request_staff_ids,
    serialize_final_snapshot,
    serialize_normal_snapshot,
    verify_final_snapshot,
    verify_normal_snapshot,
)
from .storage_common import Conflict, NotFound, canon_uuid as _canon_uuid, digest, encoded

LOCAL_WORKSPACE = str(UUID("d82717a7-af7c-456d-92d3-105747a54145"))
MIGRATIONS = (
    (1, Path(__file__).with_name("schema.sql")),
    (2, Path(__file__).with_name("schema_v2.sql")),
    (3, Path(__file__).with_name("schema_v3.sql")),
    (4, Path(__file__).with_name("schema_v4.sql")),
)
_ACTIVE_RUN_STATES = ("QUEUED", "RUNNING")
_TERMINAL_RUN_STATES = frozenset({"COMPLETED", "FAILED", "INTERRUPTED"})

__all__ = [
    "Conflict",
    "DEFAULT_REPORT_TEMPLATE_VERSION",
    "LOCAL_WORKSPACE",
    "MIGRATIONS",
    "NotFound",
    "Repository",
    "VALID_ARTIFACT_STATES",
    "VALID_DELIVERY_STATES",
    "digest",
    "encoded",
]


def _normal_core(payload: Mapping[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in payload.items() if k != "solverInfo"}


def _is_published(run_row: sqlite3.Row, *, has_final: bool) -> bool:
    return (
        run_row["job_state"] == "COMPLETED"
        and run_row["outcome"] == "SOLVED"
        and has_final
        and run_row["finalized_at"] is not None
    )


def _format_run_row(row: sqlite3.Row, *, include_snapshots: bool) -> dict[str, Any]:
    if include_snapshots:
        has_normal = row["normal_json"] is not None
        has_final_blob = row["final_json"] is not None
    else:
        has_normal = bool(row["has_normal"])
        has_final_blob = bool(row["has_final"])
    has_final = _is_published(row, has_final=has_final_blob)
    item: dict[str, Any] = {
        "runId": row["id"],
        "configurationId": row["configuration_id"],
        "month": row["month"],
        "mode": row["mode"],
        "seed": row["seed"],
        "budgetMs": row["budget_ms"],
        "jobState": row["job_state"],
        "outcome": row["outcome"],
        "progress": json.loads(row["progress_json"]),
        "inputHash": row["input_hash"],
        "createdAt": row["created_at"],
        "startedAt": row["started_at"],
        "finishedAt": row["finished_at"],
        "error": json.loads(row["error_json"]) if row["error_json"] is not None else None,
        "resultId": row["result_id"],
        "hasNormalCheckpoint": has_normal,
        "hasFinalSolution": has_final,
        "normalHash": row["normal_hash"],
        "finalHash": row["final_hash"] if has_final else None,
        "finalizedAt": row["finalized_at"] if has_final else None,
    }
    if include_snapshots:
        item["inputSnapshot"] = json.loads(row["input_json"])
        item["normalSnapshot"] = json.loads(row["normal_json"]) if has_normal else None
        item["finalSnapshot"] = json.loads(row["final_json"]) if has_final else None
        item["validation"] = json.loads(row["validation_json"]) if row["validation_json"] is not None else None
    return item


def _format_creation_receipt(run_row: sqlite3.Row) -> dict[str, Any]:
    """Build canonical 202 creation response from immutable run columns (avoids duplicating input_json)."""
    return {
        "runId": run_row["id"],
        "configurationId": run_row["configuration_id"],
        "month": run_row["month"],
        "mode": run_row["mode"],
        "seed": run_row["seed"],
        "budgetMs": run_row["budget_ms"],
        "jobState": "QUEUED",
        "outcome": None,
        "progress": {"phase": "QUEUED", "provenPrefix": 0, "stopReason": None},
        "inputHash": run_row["input_hash"],
        "createdAt": run_row["created_at"],
        "startedAt": None,
        "finishedAt": None,
        "error": None,
        "resultId": None,
        "hasNormalCheckpoint": False,
        "hasFinalSolution": False,
        "normalHash": None,
        "finalHash": None,
        "finalizedAt": None,
        "inputSnapshot": json.loads(run_row["input_json"]),
        "normalSnapshot": None,
        "finalSnapshot": None,
        "validation": None,
    }


def _merge_progress(
    existing_progress_json: str,
    *,
    phase: str,
    proven_prefix: int,
    solver_info: Mapping[str, Any] | None,
    progress: Mapping[str, Any] | None,
) -> dict[str, Any]:
    merged = json.loads(existing_progress_json)
    merged["phase"] = phase
    merged["provenPrefix"] = proven_prefix
    if solver_info is not None and "stopReason" in solver_info:
        merged["stopReason"] = solver_info["stopReason"]
    if progress is not None:
        merged.update(dict(progress))
    return merged


class Repository(ReportDeliveryMixin):
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.execute("PRAGMA journal_mode=WAL")
            if db.execute("SELECT json_valid('{}')").fetchone()[0] != 1:
                raise RuntimeError("SQLite JSON required")
            db.execute("CREATE TABLE IF NOT EXISTS schema_migrations(version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)")
            applied = {row[0] for row in db.execute("SELECT version FROM schema_migrations")}
            for version, script in MIGRATIONS:
                if version not in applied:
                    db.executescript(script.read_text(encoding="utf-8"))
                    db.execute("PRAGMA foreign_keys=ON")
                    fk_issues = db.execute("PRAGMA foreign_key_check").fetchall()
                    if fk_issues:
                        raise RuntimeError(f"Foreign key check failed after migration v{version}: {fk_issues!r}")
            db.execute(
                "INSERT OR IGNORE INTO workspaces VALUES (?,?,?)",
                (LOCAL_WORKSPACE, "LOCAL", datetime.now(UTC).isoformat()),
            )

    @contextmanager
    def connect(self):
        with closing(sqlite3.connect(self.path, timeout=5)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA foreign_keys=ON")
            if not db.execute("PRAGMA foreign_keys").fetchone()[0]:
                raise RuntimeError("SQLite foreign keys required")
            yield db

    def workspace(self):
        return LOCAL_WORKSPACE

    def read(self, scope, month):
        with self.connect() as db:
            row = db.execute(
                """
                SELECT v.id, v.content_json FROM configuration_heads h
                JOIN configuration_versions v ON (h.workspace_id,h.month,h.configuration_id)=(v.workspace_id,v.month,v.id)
                WHERE h.workspace_id=? AND h.month=?""",
                (scope, month),
            ).fetchone()
        if row:
            return {"configurationId": row["id"], **json.loads(row["content_json"])}
        return None

    def read_configuration_version(self, scope, configuration_id):
        with self.connect() as db:
            row = db.execute(
                """
                SELECT id, month, schema_version, policy_version, content_json, content_hash, created_at
                FROM configuration_versions
                WHERE workspace_id=? AND id=?""",
                (scope, _canon_uuid(configuration_id)),
            ).fetchone()
        if row:
            return {
                "configurationId": row["id"],
                "month": row["month"],
                "schemaVersion": row["schema_version"],
                "policyVersion": row["policy_version"],
                "contentHash": row["content_hash"],
                "createdAt": row["created_at"],
                **json.loads(row["content_json"]),
            }
        return None

    def save(self, scope, model: Configuration, base, key):
        config = model.model_dump(mode="json", by_alias=True)
        request_hash = digest([base, config])
        month = config["period"]["month"]
        now = datetime.now(UTC).isoformat()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            ws = db.execute("SELECT id FROM workspaces WHERE id=?", (scope,)).fetchone()
            if ws is None:
                raise NotFound("WORKSPACE_NOT_FOUND")
            replay = db.execute(
                """SELECT request_hash,response_json FROM idempotency_requests
                WHERE workspace_id=? AND operation='configuration' AND request_key=?""",
                (scope, key),
            ).fetchone()
            if replay:
                if replay["request_hash"] != request_hash:
                    raise Conflict("IDEMPOTENCY_CONFLICT")
                return json.loads(replay["response_json"])
            head = db.execute(
                "SELECT configuration_id FROM configuration_heads WHERE workspace_id=? AND month=?",
                (scope, month),
            ).fetchone()
            if (head[0] if head else None) != base:
                raise Conflict("CONFIGURATION_CONFLICT")
            try:
                self.allocate_staff(db, scope, config["staff"], now)
                version = str(uuid4())
                snapshot = {"configuration": config, "effectivePolicy": effective_policy(config)}
                db.execute(
                    "INSERT INTO configuration_versions VALUES (?,?,?,?,?,?,?,?)",
                    (version, scope, month, 1, POLICY_VERSION, encoded(snapshot), digest(snapshot), now),
                )
                db.execute(
                    """INSERT INTO configuration_heads VALUES (?,?,?) ON CONFLICT(workspace_id,month)
                       DO UPDATE SET configuration_id=excluded.configuration_id""",
                    (scope, month, version),
                )
                response = {"configurationId": version, **snapshot}
                db.execute(
                    "INSERT INTO idempotency_requests VALUES (?,'configuration',?,?,200,?,?)",
                    (scope, key, request_hash, encoded(response), now),
                )
            except sqlite3.IntegrityError as exc:
                if "FOREIGN KEY" in str(exc).upper():
                    raise NotFound("WORKSPACE_NOT_FOUND") from exc
                raise
            return response

    @staticmethod
    def allocate_staff(db, scope, staff, now):
        next_number = db.execute(
            "SELECT coalesce(max(employee_number),0)+1 FROM staff_registry WHERE workspace_id=?",
            (scope,),
        ).fetchone()[0]
        for person in staff:
            staff_id = person["staffId"]
            row = db.execute(
                "SELECT workspace_id,employee_number FROM staff_registry WHERE staff_id=?",
                (staff_id,),
            ).fetchone()
            if row:
                if row["workspace_id"] != scope or person["employeeNumber"] not in (None, row["employee_number"]):
                    raise Conflict("STAFF_IDENTITY_CONFLICT")
                person["employeeNumber"] = row["employee_number"]
            else:
                if person["employeeNumber"] is not None:
                    raise Conflict("STAFF_IDENTITY_CONFLICT")
                db.execute("INSERT INTO staff_registry VALUES (?,?,?,?)", (staff_id, scope, next_number, now))
                person["employeeNumber"] = next_number
                next_number += 1

    # ------------------------------------------------------------------
    # Split persistent storage (clinic_settings + monthly_leaves, API-REQ-014)
    # ------------------------------------------------------------------

    def get_clinic_settings(self, scope: str) -> dict[str, Any] | None:
        with self.connect() as db:
            row = db.execute(
                """SELECT schema_version, policy_version, content_json, content_hash, updated_at
                FROM clinic_settings WHERE workspace_id=?""",
                (scope,),
            ).fetchone()
        if row is None:
            return None
        payload = json.loads(row["content_json"])
        return {
            "exists": True,
            "schemaVersion": row["schema_version"],
            "policyVersion": row["policy_version"],
            "clinicSettings": payload["clinicSettings"],
            "effectivePolicy": payload["effectivePolicy"],
            "contentHash": row["content_hash"],
            "updatedAt": row["updated_at"],
        }

    def upsert_clinic_settings(self, scope: str, model: ClinicSettingsPayload) -> dict[str, Any]:
        clinic_data = model.model_dump(mode="json", by_alias=True)
        now = datetime.now(UTC).isoformat()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            ws = db.execute("SELECT id FROM workspaces WHERE id=?", (scope,)).fetchone()
            if ws is None:
                raise NotFound("WORKSPACE_NOT_FOUND")
            self.allocate_staff(db, scope, clinic_data["staff"], now)
            policy = effective_policy(clinic_data)
            snapshot = {"clinicSettings": clinic_data, "effectivePolicy": policy}
            content_json = encoded(snapshot)
            content_hash = digest(snapshot)
            db.execute(
                """INSERT INTO clinic_settings(
                    workspace_id, schema_version, policy_version, content_json, content_hash, updated_at
                ) VALUES (?,?,?,?,?,?)
                ON CONFLICT(workspace_id) DO UPDATE SET
                    schema_version=excluded.schema_version,
                    policy_version=excluded.policy_version,
                    content_json=excluded.content_json,
                    content_hash=excluded.content_hash,
                    updated_at=excluded.updated_at""",
                (scope, 1, POLICY_VERSION, content_json, content_hash, now),
            )
            return {
                "exists": True,
                "schemaVersion": 1,
                "policyVersion": POLICY_VERSION,
                "clinicSettings": clinic_data,
                "effectivePolicy": policy,
                "contentHash": content_hash,
                "updatedAt": now,
            }

    def get_monthly_leave(self, scope: str, month: str) -> dict[str, Any]:
        with self.connect() as db:
            row = db.execute(
                """SELECT content_json, content_hash, updated_at
                FROM monthly_leaves WHERE workspace_id=? AND month=?""",
                (scope, month),
            ).fetchone()
        if row is None:
            return {
                "exists": False,
                "month": month,
                "closedDates": [],
                "requests": [],
                "contentHash": None,
                "updatedAt": None,
            }
        content = json.loads(row["content_json"])
        return {
            "exists": True,
            "month": month,
            "closedDates": list(content.get("closedDates", ())),
            "requests": list(content.get("requests", ())),
            "contentHash": row["content_hash"],
            "updatedAt": row["updated_at"],
        }

    def upsert_monthly_leave(self, scope: str, model: MonthlyLeavePayload) -> dict[str, Any]:
        leave_data = model.model_dump(mode="json", by_alias=True)
        month = leave_data["month"]
        now = datetime.now(UTC).isoformat()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            clinic_row = db.execute(
                "SELECT content_json FROM clinic_settings WHERE workspace_id=?",
                (scope,),
            ).fetchone()
            if clinic_row is None:
                raise NotFound("CLINIC_SETTINGS_NOT_FOUND")
            clinic_payload = json.loads(clinic_row["content_json"])["clinicSettings"]
            combined = combine_configuration(clinic_payload, leave_data)
            expand(combined)
            stored = {
                "closedDates": list(leave_data["closedDates"]),
                "requests": list(leave_data["requests"]),
            }
            content_json = encoded(stored)
            content_hash = digest(stored)
            db.execute(
                """INSERT INTO monthly_leaves(
                    workspace_id, month, content_json, content_hash, updated_at
                ) VALUES (?,?,?,?,?)
                ON CONFLICT(workspace_id, month) DO UPDATE SET
                    content_json=excluded.content_json,
                    content_hash=excluded.content_hash,
                    updated_at=excluded.updated_at""",
                (scope, month, content_json, content_hash, now),
            )
            return {
                "exists": True,
                "month": month,
                "closedDates": stored["closedDates"],
                "requests": stored["requests"],
                "contentHash": content_hash,
                "updatedAt": now,
            }

    def create_run_from_split_storage(
        self,
        scope: str,
        *,
        month: str,
        key: str,
        seed: int = 0,
        budget_ms: int = 60_000,
        accept_missing_requests: bool = False,
        confirmed_missing_staff_ids: Sequence[str | UUID] = (),
    ) -> dict[str, Any]:
        if not isinstance(key, str) or not key:
            raise ValueError("Idempotency key must be a non-empty string")
        if isinstance(seed, bool) or not isinstance(seed, int):
            raise ValueError("seed must be an integer")
        if isinstance(budget_ms, bool) or not isinstance(budget_ms, int) or budget_ms <= 0:
            raise ValueError("budget_ms must be a positive integer")
        if not isinstance(accept_missing_requests, bool):
            raise ValueError("accept_missing_requests must be a boolean")

        confirmed_sorted = tuple(sorted({str(UUID(str(sid))) for sid in confirmed_missing_staff_ids}))
        now = datetime.now(UTC).isoformat()

        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            clinic_row = db.execute(
                "SELECT schema_version, policy_version, content_json, content_hash FROM clinic_settings WHERE workspace_id=?",
                (scope,),
            ).fetchone()
            if clinic_row is None:
                raise NotFound("CLINIC_SETTINGS_NOT_FOUND")
            leave_row = db.execute(
                "SELECT content_json, content_hash FROM monthly_leaves WHERE workspace_id=? AND month=?",
                (scope, month),
            ).fetchone()
            clinic_content = json.loads(clinic_row["content_json"])
            clinic_data = clinic_content["clinicSettings"]
            policy = clinic_content["effectivePolicy"]
            leave_content = (
                json.loads(leave_row["content_json"])
                if leave_row is not None
                else {"closedDates": [], "requests": []}
            )
            leave_hash = leave_row["content_hash"] if leave_row is not None else None
            request_hash = digest(
                {
                    "month": month,
                    "clinicHash": clinic_row["content_hash"],
                    "leaveHash": leave_hash,
                    "seed": seed,
                    "budgetMs": budget_ms,
                    "acceptMissingRequests": accept_missing_requests,
                    "confirmedMissingStaffIds": list(confirmed_sorted),
                }
            )
            replay = db.execute(
                """SELECT request_hash, response_json FROM idempotency_requests
                WHERE workspace_id=? AND operation='run_create_split' AND request_key=?""",
                (scope, key),
            ).fetchone()
            if replay:
                if replay["request_hash"] != request_hash:
                    raise Conflict("IDEMPOTENCY_CONFLICT")
                receipt = json.loads(replay["response_json"])
                run_row = db.execute(
                    """SELECT id, configuration_id, month, mode, seed, budget_ms,
                              input_json, input_hash, created_at
                    FROM runs WHERE workspace_id=? AND id=?""",
                    (scope, receipt["runId"]),
                ).fetchone()
                if run_row is None:
                    raise NotFound("RUN_NOT_FOUND")
                return _format_creation_receipt(run_row)

            combined_model = combine_configuration(
                clinic_data,
                {
                    "month": month,
                    "closedDates": list(leave_content.get("closedDates", ())),
                    "requests": list(leave_content.get("requests", ())),
                },
            )
            expand(combined_model)
            configuration = combined_model.model_dump(mode="json", by_alias=True)
            mode = configuration["mode"]
            if mode != "COMFORT":
                raise ValueError("MODE_NOT_AVAILABLE")

            actual_missing = missing_request_staff_ids(configuration)
            if actual_missing:
                if not accept_missing_requests or confirmed_sorted != actual_missing:
                    raise Conflict(
                        "MISSING_REQUESTS_CONFIRMATION_REQUIRED",
                        details={"month": month, "missingStaffIds": list(actual_missing)},
                    )
            elif confirmed_sorted:
                raise Conflict(
                    "MISSING_REQUESTS_CONFIRMATION_REQUIRED",
                    details={"month": month, "missingStaffIds": []},
                )

            input_snapshot = build_input_snapshot(
                configuration_id=None,
                configuration=configuration,
                effective_policy=policy,
                schema_version=clinic_row["schema_version"],
                policy_version=clinic_row["policy_version"],
                seed=seed,
                budget_ms=budget_ms,
                accept_missing_requests=accept_missing_requests,
                confirmed_missing_staff_ids=confirmed_sorted,
                missing_staff_ids=actual_missing,
            )
            input_json = encoded(input_snapshot)
            input_hash = digest(input_snapshot)
            progress = {"phase": "QUEUED", "provenPrefix": 0, "stopReason": None}
            run_id = str(uuid4())

            db.execute(
                """INSERT INTO runs(
                    id, workspace_id, configuration_id, month, mode,
                    input_json, input_hash, seed, budget_ms,
                    job_state, outcome, progress_json,
                    created_at, started_at, finished_at, error_json
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    run_id,
                    scope,
                    None,
                    month,
                    mode,
                    input_json,
                    input_hash,
                    seed,
                    budget_ms,
                    "QUEUED",
                    None,
                    encoded(progress),
                    now,
                    None,
                    None,
                    None,
                ),
            )
            db.execute(
                "INSERT INTO idempotency_requests VALUES (?,'run_create_split',?,?,202,?,?)",
                (scope, key, request_hash, encoded({"runId": run_id}), now),
            )
            run_row = db.execute(
                """SELECT id, configuration_id, month, mode, seed, budget_ms,
                          input_json, input_hash, created_at
                FROM runs WHERE workspace_id=? AND id=?""",
                (scope, run_id),
            ).fetchone()
            return _format_creation_receipt(run_row)

    # ------------------------------------------------------------------
    # Run & version persistence (T18 storage, API-REQ-003/004/011)
    # ------------------------------------------------------------------

    def create_run(
        self,
        scope: str,
        *,
        configuration_id: str | UUID,
        key: str,
        seed: int = 0,
        budget_ms: int = 60_000,
        accept_missing_requests: bool = False,
        confirmed_missing_staff_ids: Sequence[str | UUID] = (),
    ) -> dict[str, Any]:
        if not isinstance(key, str) or not key:
            raise ValueError("Idempotency key must be a non-empty string")
        if isinstance(seed, bool) or not isinstance(seed, int):
            raise ValueError("seed must be an integer")
        if isinstance(budget_ms, bool) or not isinstance(budget_ms, int) or budget_ms <= 0:
            raise ValueError("budget_ms must be a positive integer")
        if not isinstance(accept_missing_requests, bool):
            raise ValueError("accept_missing_requests must be a boolean")

        config_id_str = str(UUID(str(configuration_id)))
        confirmed_sorted = tuple(sorted({str(UUID(str(sid))) for sid in confirmed_missing_staff_ids}))
        request_hash = digest(
            {
                "configurationId": config_id_str,
                "seed": seed,
                "budgetMs": budget_ms,
                "acceptMissingRequests": accept_missing_requests,
                "confirmedMissingStaffIds": list(confirmed_sorted),
            }
        )
        now = datetime.now(UTC).isoformat()

        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            replay = db.execute(
                """SELECT request_hash, response_json FROM idempotency_requests
                WHERE workspace_id=? AND operation='run_create' AND request_key=?""",
                (scope, key),
            ).fetchone()
            if replay:
                if replay["request_hash"] != request_hash:
                    raise Conflict("IDEMPOTENCY_CONFLICT")
                receipt = json.loads(replay["response_json"])
                run_row = db.execute(
                    """SELECT id, configuration_id, month, mode, seed, budget_ms,
                              input_json, input_hash, created_at
                    FROM runs WHERE workspace_id=? AND id=?""",
                    (scope, receipt["runId"]),
                ).fetchone()
                if run_row is None:
                    raise NotFound("RUN_NOT_FOUND")
                return _format_creation_receipt(run_row)

            cfg_row = db.execute(
                """SELECT id, month, schema_version, policy_version, content_json
                FROM configuration_versions
                WHERE workspace_id=? AND id=?""",
                (scope, config_id_str),
            ).fetchone()
            if cfg_row is None:
                raise NotFound("CONFIGURATION_NOT_FOUND")

            content = json.loads(cfg_row["content_json"])
            configuration = content["configuration"]
            policy = content["effectivePolicy"]
            month = cfg_row["month"]
            mode = configuration["mode"]
            if mode != "COMFORT":
                raise ValueError("MODE_NOT_AVAILABLE")

            actual_missing = missing_request_staff_ids(configuration)
            if actual_missing:
                if not accept_missing_requests or confirmed_sorted != actual_missing:
                    raise Conflict(
                        "MISSING_REQUESTS_CONFIRMATION_REQUIRED",
                        details={"month": month, "missingStaffIds": list(actual_missing)},
                    )
            elif confirmed_sorted:
                raise Conflict(
                    "MISSING_REQUESTS_CONFIRMATION_REQUIRED",
                    details={"month": month, "missingStaffIds": []},
                )

            input_snapshot = build_input_snapshot(
                configuration_id=config_id_str,
                configuration=configuration,
                effective_policy=policy,
                schema_version=cfg_row["schema_version"],
                policy_version=cfg_row["policy_version"],
                seed=seed,
                budget_ms=budget_ms,
                accept_missing_requests=accept_missing_requests,
                confirmed_missing_staff_ids=confirmed_sorted,
                missing_staff_ids=actual_missing,
            )
            input_json = encoded(input_snapshot)
            input_hash = digest(input_snapshot)
            progress = {"phase": "QUEUED", "provenPrefix": 0, "stopReason": None}
            run_id = str(uuid4())

            db.execute(
                """INSERT INTO runs(
                    id, workspace_id, configuration_id, month, mode,
                    input_json, input_hash, seed, budget_ms,
                    job_state, outcome, progress_json,
                    created_at, started_at, finished_at, error_json
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    run_id,
                    scope,
                    config_id_str,
                    month,
                    mode,
                    input_json,
                    input_hash,
                    seed,
                    budget_ms,
                    "QUEUED",
                    None,
                    encoded(progress),
                    now,
                    None,
                    None,
                    None,
                ),
            )
            db.execute(
                "INSERT INTO idempotency_requests VALUES (?,'run_create',?,?,202,?,?)",
                (scope, key, request_hash, encoded({"runId": run_id}), now),
            )
            run_row = db.execute(
                """SELECT id, configuration_id, month, mode, seed, budget_ms,
                          input_json, input_hash, created_at
                FROM runs WHERE workspace_id=? AND id=?""",
                (scope, run_id),
            ).fetchone()
            return _format_creation_receipt(run_row)

    def transition_run_state(
        self,
        scope: str,
        run_id: str | UUID,
        *,
        expected_states: Sequence[str],
        new_state: str,
        outcome: str | None = None,
        progress: Mapping[str, Any] | None = None,
        error: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        if not expected_states or any(s not in VALID_JOB_STATES for s in expected_states):
            raise ValueError("expected_states must contain valid job states")
        if new_state not in VALID_JOB_STATES:
            raise ValueError(f"Invalid job state: {new_state}")
        if outcome is not None and outcome not in VALID_OUTCOMES:
            raise ValueError(f"Invalid outcome: {outcome}")
        if outcome == "SOLVED":
            raise Conflict("USE_PUBLISH_FINAL_RESULT")
        if new_state in _ACTIVE_RUN_STATES and outcome is not None:
            raise ValueError("Active run cannot have a terminal outcome")
        if new_state == "COMPLETED" and outcome is None:
            raise ValueError("COMPLETED run requires an outcome")
        if any(s in _TERMINAL_RUN_STATES for s in expected_states):
            raise Conflict("RUN_STATE_CONFLICT")

        run_id_str = _canon_uuid(run_id)
        now = datetime.now(UTC).isoformat()

        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute(
                "SELECT job_state, progress_json, started_at, finished_at FROM runs WHERE workspace_id=? AND id=?",
                (scope, run_id_str),
            ).fetchone()
            if existing is None:
                raise NotFound("RUN_NOT_FOUND")
            if existing["job_state"] in _TERMINAL_RUN_STATES or existing["job_state"] not in expected_states:
                raise Conflict("RUN_STATE_CONFLICT")

            merged_progress = json.loads(existing["progress_json"])
            if progress is not None:
                merged_progress.update(dict(progress))
            started_at = existing["started_at"] or (now if new_state == "RUNNING" else None)
            finished_at = now if new_state in _TERMINAL_RUN_STATES else None
            placeholders = ",".join("?" for _ in expected_states)
            cursor = db.execute(
                f"""UPDATE runs
                SET job_state=?, outcome=?, progress_json=?, started_at=?, finished_at=?, error_json=?
                WHERE workspace_id=? AND id=? AND job_state IN ({placeholders})""",
                (
                    new_state,
                    outcome,
                    encoded(merged_progress),
                    started_at,
                    finished_at,
                    encoded(dict(error)) if error is not None else None,
                    scope,
                    run_id_str,
                    *expected_states,
                ),
            )
            if cursor.rowcount != 1:
                raise Conflict("RUN_STATE_CONFLICT")
            row = self._fetch_run_joined(db, scope, run_id_str)
            return _format_run_row(row, include_snapshots=True)

    @staticmethod
    def _load_active_run_matching_input(
        db: sqlite3.Connection,
        scope: str,
        run_id_str: str,
        input_config_dump: Mapping[str, Any],
        policy: Mapping[str, Any],
    ) -> sqlite3.Row:
        run_row = db.execute(
            "SELECT job_state, input_json, progress_json FROM runs WHERE workspace_id=? AND id=?",
            (scope, run_id_str),
        ).fetchone()
        if run_row is None:
            raise NotFound("RUN_NOT_FOUND")
        if run_row["job_state"] not in _ACTIVE_RUN_STATES:
            raise Conflict("RUN_STATE_CONFLICT")
        frozen = json.loads(run_row["input_json"])
        if frozen["configuration"] != input_config_dump or frozen["effectivePolicy"] != policy:
            raise Conflict("INPUT_SNAPSHOT_MISMATCH")
        return run_row

    def save_normal_checkpoint(
        self,
        scope: str,
        run_id: str | UUID,
        month_input: MonthInput,
        normal_snapshot: NormalSnapshot,
        *,
        solver_info: Mapping[str, Any] | None = None,
        progress: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        errors = verify_normal_snapshot(month_input, normal_snapshot)
        if errors:
            raise SnapshotValidationError(errors)

        now = datetime.now(UTC).isoformat()
        normal_payload = serialize_normal_snapshot(month_input, normal_snapshot, solver_info=solver_info)
        normal_json = encoded(normal_payload)
        normal_hash = digest(normal_payload)
        validation_payload = {
            "normal": {"verified": True, "errors": [], "checkedAt": now},
            "final": None,
        }
        input_config_dump = month_input.config.model_dump(mode="json", by_alias=True)
        run_id_str = _canon_uuid(run_id)

        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            run_row = self._load_active_run_matching_input(
                db, scope, run_id_str, input_config_dump, month_input.policy
            )
            existing_result = db.execute(
                "SELECT id, finalized_at FROM run_results WHERE workspace_id=? AND run_id=?",
                (scope, run_id_str),
            ).fetchone()
            if existing_result is not None:
                if existing_result["finalized_at"] is not None:
                    raise Conflict("RESULT_ALREADY_FINALIZED")
                cursor = db.execute(
                    """UPDATE run_results
                    SET normal_json=?, validation_json=?, normal_hash=?
                    WHERE workspace_id=? AND run_id=? AND finalized_at IS NULL""",
                    (normal_json, encoded(validation_payload), normal_hash, scope, run_id_str),
                )
                if cursor.rowcount != 1:
                    raise Conflict("RESULT_ALREADY_FINALIZED")
            else:
                result_id = str(uuid4())
                db.execute(
                    """INSERT INTO run_results(
                        id, workspace_id, run_id,
                        normal_json, final_json, validation_json,
                        normal_hash, final_hash, created_at, finalized_at
                    ) VALUES (?,?,?,?,?,?,?,?,?,?)""",
                    (
                        result_id,
                        scope,
                        run_id_str,
                        normal_json,
                        None,
                        encoded(validation_payload),
                        normal_hash,
                        None,
                        now,
                        None,
                    ),
                )

            merged_progress = _merge_progress(
                run_row["progress_json"],
                phase="NORMAL",
                proven_prefix=normal_snapshot.proven_prefix,
                solver_info=solver_info,
                progress=progress,
            )
            cursor = db.execute(
                """UPDATE runs
                SET progress_json=?, started_at=COALESCE(started_at, ?)
                WHERE workspace_id=? AND id=? AND job_state IN ('QUEUED','RUNNING')""",
                (encoded(merged_progress), now, scope, run_id_str),
            )
            if cursor.rowcount != 1:
                raise Conflict("RUN_STATE_CONFLICT")
            row = self._fetch_run_joined(db, scope, run_id_str)
            return _format_run_row(row, include_snapshots=True)

    def publish_final_result(
        self,
        scope: str,
        run_id: str | UUID,
        month_input: MonthInput,
        normal_snapshot: NormalSnapshot,
        final_snapshot: FinalSnapshot,
        *,
        solver_info: Mapping[str, Any] | None = None,
        progress: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        errors = verify_final_snapshot(month_input, normal_snapshot, final_snapshot)
        if errors:
            raise SnapshotValidationError(errors)

        now = datetime.now(UTC).isoformat()
        normal_payload = serialize_normal_snapshot(month_input, normal_snapshot, solver_info=solver_info)
        normal_json = encoded(normal_payload)
        normal_hash = digest(normal_payload)
        final_payload = serialize_final_snapshot(final_snapshot, solver_info=solver_info)
        final_json = encoded(final_payload)
        final_hash = digest(final_payload)
        validation_payload = {
            "normal": {"verified": True, "errors": [], "checkedAt": now},
            "final": {"verified": True, "errors": [], "checkedAt": now},
        }
        input_config_dump = month_input.config.model_dump(mode="json", by_alias=True)
        run_id_str = _canon_uuid(run_id)

        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            run_row = self._load_active_run_matching_input(
                db, scope, run_id_str, input_config_dump, month_input.policy
            )
            existing_result = db.execute(
                "SELECT id, normal_json, finalized_at FROM run_results WHERE workspace_id=? AND run_id=?",
                (scope, run_id_str),
            ).fetchone()
            if existing_result is not None:
                if existing_result["finalized_at"] is not None:
                    raise Conflict("RESULT_ALREADY_FINALIZED")
                saved_normal = json.loads(existing_result["normal_json"])
                if _normal_core(saved_normal) != _normal_core(normal_payload):
                    raise Conflict("NORMAL_CHECKPOINT_MISMATCH")
                cursor = db.execute(
                    """UPDATE run_results
                    SET final_json=?, validation_json=?, final_hash=?, finalized_at=?
                    WHERE workspace_id=? AND run_id=? AND finalized_at IS NULL""",
                    (final_json, encoded(validation_payload), final_hash, now, scope, run_id_str),
                )
                if cursor.rowcount != 1:
                    raise Conflict("RESULT_ALREADY_FINALIZED")
            else:
                result_id = str(uuid4())
                db.execute(
                    """INSERT INTO run_results(
                        id, workspace_id, run_id,
                        normal_json, final_json, validation_json,
                        normal_hash, final_hash, created_at, finalized_at
                    ) VALUES (?,?,?,?,?,?,?,?,?,?)""",
                    (
                        result_id,
                        scope,
                        run_id_str,
                        normal_json,
                        final_json,
                        encoded(validation_payload),
                        normal_hash,
                        final_hash,
                        now,
                        now,
                    ),
                )

            merged_progress = _merge_progress(
                run_row["progress_json"],
                phase="COMPLETED",
                proven_prefix=normal_snapshot.proven_prefix,
                solver_info=solver_info,
                progress=progress,
            )
            cursor = db.execute(
                """UPDATE runs
                SET job_state='COMPLETED',
                    outcome='SOLVED',
                    progress_json=?,
                    started_at=COALESCE(started_at, ?),
                    finished_at=?,
                    error_json=NULL
                WHERE workspace_id=? AND id=? AND job_state IN ('QUEUED','RUNNING')""",
                (encoded(merged_progress), now, now, scope, run_id_str),
            )
            if cursor.rowcount != 1:
                raise Conflict("RUN_STATE_CONFLICT")

            row = self._fetch_run_joined(db, scope, run_id_str)
            return _format_run_row(row, include_snapshots=True)

    @staticmethod
    def _fetch_run_joined(db: sqlite3.Connection, scope: str, run_id: str) -> sqlite3.Row | None:
        return db.execute(
            """SELECT
                r.id, r.workspace_id, r.configuration_id, r.month, r.mode,
                r.input_json, r.input_hash, r.seed, r.budget_ms,
                r.job_state, r.outcome, r.progress_json,
                r.created_at, r.started_at, r.finished_at, r.error_json,
                rr.id AS result_id, rr.normal_json, rr.final_json,
                rr.validation_json, rr.normal_hash, rr.final_hash, rr.finalized_at
            FROM runs r
            LEFT JOIN run_results rr ON (rr.workspace_id, rr.run_id) = (r.workspace_id, r.id)
            WHERE r.workspace_id=? AND r.id=?""",
            (scope, run_id),
        ).fetchone()

    def get_run(self, scope: str, run_id: str | UUID) -> dict[str, Any] | None:
        with self.connect() as db:
            row = self._fetch_run_joined(db, scope, _canon_uuid(run_id))
        if row is None:
            return None
        return _format_run_row(row, include_snapshots=True)

    def list_runs(
        self,
        scope: str,
        month: str,
        *,
        published_only: bool = False,
        page: int = 1,
        page_size: int = 20,
    ) -> dict[str, Any]:
        if isinstance(page, bool) or not isinstance(page, int) or page < 1:
            raise ValueError("page must be an integer >= 1")
        if isinstance(page_size, bool) or not isinstance(page_size, int) or not (1 <= page_size <= 100):
            raise ValueError("page_size must be an integer between 1 and 100")

        published_clause = (
            " AND r.job_state='COMPLETED' AND r.outcome='SOLVED'"
            " AND rr.final_json IS NOT NULL AND rr.finalized_at IS NOT NULL"
            if published_only
            else ""
        )
        offset = (page - 1) * page_size
        with self.connect() as db:
            db.execute("BEGIN")
            total = db.execute(
                f"""SELECT count(*)
                FROM runs r
                LEFT JOIN run_results rr ON (rr.workspace_id, rr.run_id) = (r.workspace_id, r.id)
                WHERE r.workspace_id=? AND r.month=?{published_clause}""",
                (scope, month),
            ).fetchone()[0]
            rows = db.execute(
                f"""SELECT
                    r.id, r.workspace_id, r.configuration_id, r.month, r.mode,
                    r.input_hash, r.seed, r.budget_ms,
                    r.job_state, r.outcome, r.progress_json,
                    r.created_at, r.started_at, r.finished_at, r.error_json,
                    rr.id AS result_id,
                    rr.normal_json IS NOT NULL AS has_normal,
                    rr.final_json IS NOT NULL AS has_final,
                    rr.normal_hash, rr.final_hash, rr.finalized_at
                FROM runs r
                LEFT JOIN run_results rr ON (rr.workspace_id, rr.run_id) = (r.workspace_id, r.id)
                WHERE r.workspace_id=? AND r.month=?{published_clause}
                ORDER BY r.created_at DESC, r.id DESC
                LIMIT ? OFFSET ?""",
                (scope, month, page_size, offset),
            ).fetchall()
        return {
            "items": [_format_run_row(row, include_snapshots=False) for row in rows],
            "page": page,
            "pageSize": page_size,
            "total": total,
        }

    def list_published_runs(
        self,
        scope: str,
        month: str,
        *,
        page: int = 1,
        page_size: int = 20,
    ) -> dict[str, Any]:
        return self.list_runs(scope, month, published_only=True, page=page, page_size=page_size)

    def claim_run(self, scope: str, run_id: str | UUID) -> dict[str, Any] | None:
        """Conditionally claim a specific QUEUED run for execution (atomic single-claim guard)."""
        run_id_str = _canon_uuid(run_id)
        now = datetime.now(UTC).isoformat()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute(
                "SELECT progress_json FROM runs WHERE workspace_id=? AND id=? AND job_state='QUEUED'",
                (scope, run_id_str),
            ).fetchone()
            if existing is None:
                return None
            merged = json.loads(existing["progress_json"])
            merged.update({"phase": "NORMAL", "elapsedMs": merged.get("elapsedMs", 0)})
            cursor = db.execute(
                """UPDATE runs
                SET job_state='RUNNING', started_at=COALESCE(started_at, ?), progress_json=?
                WHERE workspace_id=? AND id=? AND job_state='QUEUED'""",
                (now, encoded(merged), scope, run_id_str),
            )
            if cursor.rowcount != 1:
                return None
            row = self._fetch_run_joined(db, scope, run_id_str)
            return _format_run_row(row, include_snapshots=True)

    def claim_next_queued_run(self) -> tuple[str, dict[str, Any]] | None:
        """Atomically claim the oldest QUEUED run across workspaces (FIFO by created_at, id)."""
        now = datetime.now(UTC).isoformat()
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            candidate = db.execute(
                """SELECT workspace_id, id, progress_json
                FROM runs
                WHERE job_state='QUEUED'
                ORDER BY created_at ASC, id ASC
                LIMIT 1"""
            ).fetchone()
            if candidate is None:
                return None
            scope = candidate["workspace_id"]
            run_id_str = candidate["id"]
            merged = json.loads(candidate["progress_json"])
            merged.update({"phase": "NORMAL", "elapsedMs": merged.get("elapsedMs", 0)})
            cursor = db.execute(
                """UPDATE runs
                SET job_state='RUNNING', started_at=COALESCE(started_at, ?), progress_json=?
                WHERE workspace_id=? AND id=? AND job_state='QUEUED'""",
                (now, encoded(merged), scope, run_id_str),
            )
            if cursor.rowcount != 1:
                return None
            row = self._fetch_run_joined(db, scope, run_id_str)
            return scope, _format_run_row(row, include_snapshots=True)

    def update_run_progress(
        self,
        scope: str,
        run_id: str | UUID,
        *,
        progress: Mapping[str, Any],
    ) -> bool:
        """Update progress_json in a short transaction only while the run is RUNNING."""
        run_id_str = _canon_uuid(run_id)
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute(
                "SELECT progress_json FROM runs WHERE workspace_id=? AND id=? AND job_state='RUNNING'",
                (scope, run_id_str),
            ).fetchone()
            if existing is None:
                return False
            merged = json.loads(existing["progress_json"])
            merged.update(dict(progress))
            cursor = db.execute(
                """UPDATE runs
                SET progress_json=?
                WHERE workspace_id=? AND id=? AND job_state='RUNNING'""",
                (encoded(merged), scope, run_id_str),
            )
            return cursor.rowcount == 1

    def recover_runs_on_startup(self) -> dict[str, Any]:
        """Mark stale RUNNING runs as INTERRUPTED (preserving checkpoints) and return QUEUED runs to resume."""
        now = datetime.now(UTC).isoformat()
        interrupted_error = {
            "code": "RUN_INTERRUPTED",
            "message": "服務重啟，排班工作已中斷",
            "details": [],
        }
        interrupted_ids: list[str] = []
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            stale_rows = db.execute(
                "SELECT workspace_id, id, progress_json FROM runs WHERE job_state='RUNNING' ORDER BY created_at ASC, id ASC"
            ).fetchall()
            for row in stale_rows:
                merged = json.loads(row["progress_json"])
                merged["phase"] = "INTERRUPTED"
                merged["stopReason"] = "SERVER_RESTARTED"
                cursor = db.execute(
                    """UPDATE runs
                    SET job_state='INTERRUPTED',
                        outcome=NULL,
                        progress_json=?,
                        finished_at=?,
                        error_json=?
                    WHERE workspace_id=? AND id=? AND job_state='RUNNING'""",
                    (
                        encoded(merged),
                        now,
                        encoded(interrupted_error),
                        row["workspace_id"],
                        row["id"],
                    ),
                )
                if cursor.rowcount == 1:
                    interrupted_ids.append(row["id"])

            queued_rows = db.execute(
                """SELECT workspace_id, id
                FROM runs
                WHERE job_state='QUEUED'
                ORDER BY created_at ASC, id ASC"""
            ).fetchall()
            queued_runs = [{"workspaceId": r["workspace_id"], "runId": r["id"]} for r in queued_rows]
        return {"interruptedRunIds": interrupted_ids, "queuedRuns": queued_runs}

    def ping(self) -> bool:
        """Execute lightweight SELECT 1 probe for explicit deep readiness checks."""
        with self.connect() as db:
            row = db.execute("SELECT 1").fetchone()
            return bool(row and row[0] == 1)

    def delete_account_workspace(self, user_id: str | UUID, workspace_id: str | UUID) -> list[str]:
        """Atomically hard-delete an ACCOUNT workspace and all 13 dependent tables; return active run IDs."""
        uid = _canon_uuid(user_id)
        wid = _canon_uuid(workspace_id)
        if wid == LOCAL_WORKSPACE:
            raise Conflict("CANNOT_DELETE_LOCAL_WORKSPACE")
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            ws_row = db.execute("SELECT kind FROM workspaces WHERE id=?", (wid,)).fetchone()
            if ws_row is None or ws_row["kind"] != "ACCOUNT":
                raise NotFound("ACCOUNT_NOT_FOUND")
            user_row = db.execute("SELECT id FROM users WHERE id=? AND workspace_id=?", (uid, wid)).fetchone()
            if user_row is None:
                raise NotFound("ACCOUNT_NOT_FOUND")

            # Immediately invalidate all sessions first so concurrent writes fail closed with 401.
            db.execute("DELETE FROM auth_sessions WHERE user_id=? OR workspace_id=?", (uid, wid))

            # Return only RUNNING IDs so deleted QUEUED runs never evict live runs from the bounded cancel cache.
            active_run_ids = [
                str(r["id"])
                for r in db.execute(
                    "SELECT id FROM runs WHERE workspace_id=? AND job_state = 'RUNNING'",
                    (wid,),
                ).fetchall()
            ]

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
            ):
                db.execute(f"DELETE FROM {table} WHERE workspace_id=?", (wid,))

            db.execute("DELETE FROM users WHERE id=? AND workspace_id=?", (uid, wid))
            db.execute("DELETE FROM workspaces WHERE id=? AND kind='ACCOUNT'", (wid,))
            return active_run_ids

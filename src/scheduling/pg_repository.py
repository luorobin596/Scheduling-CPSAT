"""Managed PostgreSQL repository (Neon Free / PgBouncer compatible) with 100% SQLite contract parity.

Design guarantees (API-REQ-018):
- Pooled runtime URL (DATABASE_URL): prepare_threshold=None, connect_timeout=10, TCP keepalives,
  UTC timezone option, ConnectionPool(min_size=0, max_size=5, max_idle=180, timeout=5.0,
  reconnect_timeout=30.0, check=ConnectionPool.check_connection).
- Direct migration URL (DATABASE_URL_DIRECT, falling back to DATABASE_URL in non-HTTPS dev):
  numbered migrations under pg_migrations/ protected by SET LOCAL lock_timeout='10s',
  SET LOCAL statement_timeout='60s', and pg_advisory_xact_lock with bounded 55P03 retry.
- Snapshot/settings JSON columns stored in TEXT (not JSONB) to guarantee bit-for-bit Canonical SHA-256 parity.
- Timestamps stored in TIMESTAMPTZ and normalized back to UTC ISO-8601 strings on read.
- Unified lock ordering: workspaces -> users -> auth_sessions -> clinic_settings -> ... -> deliveries.
- Single-loop cold-start retry strictly limited to connection-layer SQLSTATEs before any mutation
  (NEVER retries PoolTimeout, PoolClosed, or in-flight/failed non-idempotent COMMIT).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
import json
import logging
from pathlib import Path
import re
import time
from typing import Any, TypeVar
from urllib.parse import parse_qs, urlsplit
from uuid import UUID, uuid4

import psycopg
from psycopg import errors as pg_errors
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool, PoolClosed, PoolTimeout

from .calendar import expand
from .contracts import (
    ClinicSettingsPayload,
    Configuration,
    MonthlyLeavePayload,
    combine_configuration,
)
from .domain import FinalSnapshot, NormalSnapshot
from .policy import POLICY_VERSION, effective_policy
from .quotas import QuotaMixin
from .rest import MonthInput
from .snapshots import (
    SnapshotValidationError,
    build_input_snapshot,
    serialize_final_snapshot,
    serialize_normal_snapshot,
    verify_final_snapshot,
    verify_protection,
    verify_normal_snapshot,
)
from .storage_shared import (
    ACTIVE_RUN_STATES as _ACTIVE_RUN_STATES,
    ALLOWED_DELIVERY_TRANSITIONS as _ALLOWED_DELIVERY_TRANSITIONS,
    ArtifactKind,
    Conflict,
    DEFAULT_REPORT_TEMPLATE_VERSION,
    DELIVERY_INTERRUPTED_BEFORE_SEND_ERROR,
    DELIVERY_INTERRUPTED_UNKNOWN_ERROR,
    INTERRUPTED_RUN_ERROR,
    LOCAL_WORKSPACE,
    NotFound,
    TERMINAL_DELIVERY_STATES as _TERMINAL_DELIVERY_STATES,
    TERMINAL_RUN_STATES as _TERMINAL_RUN_STATES,
    canon_uuid as _canon_uuid,
    digest,
    encoded,
    format_clinic_settings_row,
    format_configuration_version_row,
    format_delivery_creation_receipt,
    format_delivery_row,
    format_monthly_leave_row,
    format_report_row,
    format_run_creation_receipt,
    format_run_row,
    merge_progress as _merge_progress,
    normal_core as _normal_core,
    validate_create_report_args,
    validate_list_runs_args,
    validate_missing_requests,
    validate_recipient,
    validate_run_creation_args,
    validate_transition_delivery_args,
    validate_transition_run_state_args,
    validate_update_report_artifact_args,
)

logger = logging.getLogger(__name__)

PG_MIGRATIONS_DIR = Path(__file__).with_name("pg_migrations")
_MIGRATION_FILE_RE = re.compile(r"^(\d+)_.*\.sql$")
_ADVISORY_LOCK_KEY = 732_910_451_234_567_890
_COLD_START_BACKOFFS = (0.5, 1.5)
_TRANSIENT_CONN_SQLSTATES = frozenset({"57P01", "57P02", "57P03"})
_API_TRANSIENT_SQLSTATES = frozenset({"57P01", "57P02", "57P03", "53300", "55P03", "57014", "40001", "40P01"})

_T = TypeVar("_T")


class _IdempotencyReplay(Exception):
    """Internal control-flow signal to roll back a savepoint and replay an existing idempotent receipt."""

    def __init__(self, response_json: str) -> None:
        super().__init__("idempotency_replay")
        self.response_json = response_json


def is_retryable_pg_connection_error(exc: BaseException) -> bool:
    """Return True strictly for connection-layer errors safe to retry before any mutation begins."""
    # PoolTimeout and PoolClosed subclass psycopg.OperationalError with sqlstate=None.
    if isinstance(exc, (PoolTimeout, PoolClosed)):
        return False
    if not isinstance(exc, (psycopg.OperationalError, psycopg.InterfaceError)):
        return False
    sqlstate = getattr(exc, "sqlstate", None)
    if sqlstate is None:
        return True
    return sqlstate.startswith("08") or sqlstate in _TRANSIENT_CONN_SQLSTATES


def is_transient_pg_api_error(exc: BaseException) -> bool:
    """Return True for transient PostgreSQL/pool failures that should map to 503 DATABASE_BUSY."""
    if isinstance(exc, (PoolTimeout, PoolClosed)):
        return True
    if not isinstance(exc, psycopg.Error):
        return False
    sqlstate = getattr(exc, "sqlstate", None)
    if isinstance(exc, (psycopg.OperationalError, psycopg.InterfaceError)) and sqlstate is None:
        return True
    if not sqlstate:
        return False
    return sqlstate.startswith("08") or sqlstate in _API_TRANSIENT_SQLSTATES


_REPORT_META_SELECT = """SELECT
    rep.id, rep.workspace_id, rep.result_id, rep.template_version,
    rep.data_json, rep.data_state, rep.html_state, rep.pdf_state,
    rep.html IS NOT NULL AS has_html,
    rep.pdf_bytes IS NOT NULL AS has_pdf,
    octet_length(rep.pdf_bytes) AS pdf_size,
    rep.error_json, rep.created_at,
    rr.run_id, r.configuration_id, r.month{extra_cols}
FROM reports rep
JOIN run_results rr ON (rr.workspace_id, rr.id) = (rep.workspace_id, rep.result_id)
JOIN runs r ON (r.workspace_id, r.id) = (rr.workspace_id, rr.run_id)"""

_DELIVERY_SELECT = """SELECT
    d.id, d.workspace_id, d.report_id, d.recipient, d.state,
    d.error_json, d.created_at, d.sent_at,
    rep.result_id, rr.run_id, r.configuration_id, r.month
FROM deliveries d
JOIN reports rep ON (rep.workspace_id, rep.id) = (d.workspace_id, d.report_id)
JOIN run_results rr ON (rr.workspace_id, rr.id) = (rep.workspace_id, rep.result_id)
JOIN runs r ON (r.workspace_id, r.id) = (rr.workspace_id, rr.run_id)"""


def _conn_kwargs_for_url(url: str) -> dict[str, Any]:
    """Build Neon/PgBouncer-safe psycopg connection kwargs, defaulting sslmode=require unless set in query."""
    parsed = urlsplit(url)
    qs_lower = {k.lower(): v for k, v in parse_qs(parsed.query).items()}
    existing_options = " ".join(part.strip() for part in qs_lower.get("options", []) if part.strip())
    if existing_options:
        options = existing_options if "timezone" in existing_options.lower() else f"{existing_options} -c timezone=UTC"
    else:
        options = "-c timezone=UTC"
    kwargs: dict[str, Any] = {
        "prepare_threshold": None,
        "connect_timeout": 10,
        "keepalives": 1,
        "keepalives_idle": 30,
        "keepalives_interval": 10,
        "keepalives_count": 3,
        "options": options,
        "row_factory": dict_row,
    }
    if "sslmode" not in qs_lower:
        kwargs["sslmode"] = "require"
    return kwargs


def _discover_pg_migrations(migrations_dir: Path = PG_MIGRATIONS_DIR) -> list[tuple[int, Path]]:
    found: list[tuple[int, Path]] = []
    if not migrations_dir.exists():
        return found
    for path in sorted(migrations_dir.iterdir()):
        if not path.is_file():
            continue
        match = _MIGRATION_FILE_RE.match(path.name)
        if match:
            found.append((int(match.group(1)), path))
    found.sort(key=lambda item: item[0])
    return found


class PostgresRepository(QuotaMixin):
    """Managed PostgreSQL repository implementing the full scheduling & auth storage contract."""

    postgres = True

    def __init__(
        self,
        database_url: str,
        *,
        direct_url: str | None = None,
        min_size: int = 0,
        max_size: int = 5,
        max_idle: float = 180.0,
        pool_timeout: float = 5.0,
        reconnect_timeout: float = 30.0,
        backoff_schedule: tuple[float, ...] = _COLD_START_BACKOFFS,
        run_migrations: bool = True,
    ) -> None:
        if not database_url or not database_url.strip():
            raise ValueError("DATABASE_URL must be a non-empty PostgreSQL connection string")
        self.database_url = database_url.strip()
        self.direct_url = (direct_url or "").strip() or self.database_url
        self._backoff_schedule = backoff_schedule

        if run_migrations:
            self._apply_migrations()

        self._pool = ConnectionPool(
            conninfo=self.database_url,
            min_size=min_size,
            max_size=max_size,
            max_idle=max_idle,
            timeout=pool_timeout,
            reconnect_timeout=reconnect_timeout,
            kwargs=_conn_kwargs_for_url(self.database_url),
            check=ConnectionPool.check_connection,
            open=True,
        )

    def _apply_migrations(self) -> None:
        """Apply numbered migrations via direct URL under transaction-scoped advisory lock."""
        migrations = _discover_pg_migrations()
        direct_kwargs = _conn_kwargs_for_url(self.direct_url)
        for attempt in range(len(self._backoff_schedule) + 1):
            conn: psycopg.Connection[dict[str, Any]] | None = None
            try:
                conn = psycopg.connect(self.direct_url, autocommit=False, **direct_kwargs)
                with conn:
                    with conn.cursor() as cur:
                        cur.execute("SET LOCAL lock_timeout = '10s'")
                        cur.execute("SET LOCAL statement_timeout = '60s'")
                        cur.execute("SELECT pg_advisory_xact_lock(%s)", (_ADVISORY_LOCK_KEY,))
                        cur.execute(
                            """CREATE TABLE IF NOT EXISTS schema_migrations (
                                version INTEGER PRIMARY KEY,
                                applied_at TIMESTAMPTZ NOT NULL
                            )"""
                        )
                        cur.execute("SELECT version FROM schema_migrations")
                        applied = {int(row["version"]) for row in cur.fetchall()}
                        now = datetime.now(UTC)
                        for version, script in migrations:
                            if version not in applied:
                                cur.execute(script.read_text(encoding="utf-8"))
                                cur.execute(
                                    """INSERT INTO schema_migrations(version, applied_at)
                                    VALUES (%s, %s) ON CONFLICT (version) DO NOTHING""",
                                    (version, now),
                                )
                        cur.execute(
                            """INSERT INTO workspaces(id, kind, created_at)
                            VALUES (%s, 'LOCAL', %s) ON CONFLICT (id) DO NOTHING""",
                            (LOCAL_WORKSPACE, now),
                        )
                return
            except Exception as exc:
                retryable = is_retryable_pg_connection_error(exc) or isinstance(exc, pg_errors.LockNotAvailable)
                if retryable and attempt < len(self._backoff_schedule):
                    time.sleep(self._backoff_schedule[attempt])
                    continue
                raise
            finally:
                if conn is not None:
                    conn.close()

    def close(self) -> None:
        """Close the PostgreSQL connection pool gracefully."""
        if getattr(self, "_pool", None) is not None:
            self._pool.close()

    def _run_read(
        self,
        fn: Callable[[psycopg.Connection[dict[str, Any]]], _T],
        *,
        repeatable_read: bool = False,
    ) -> _T:
        """Execute a read-only operation with a single bounded connection-layer retry loop."""
        for attempt in range(len(self._backoff_schedule) + 1):
            try:
                with self._pool.connection() as conn:
                    with conn.transaction():
                        if repeatable_read:
                            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
                        conn.execute(
                            "SELECT set_config('lock_timeout', '5s', true), set_config('statement_timeout', '15s', true)"
                        )
                        return fn(conn)
            except Exception as exc:
                if is_retryable_pg_connection_error(exc) and attempt < len(self._backoff_schedule):
                    time.sleep(self._backoff_schedule[attempt])
                    continue
                raise
        raise RuntimeError("Unreachable read retry state")

    def _run_write(self, fn: Callable[[psycopg.Connection[dict[str, Any]]], _T]) -> _T:
        """Execute a mutating transaction: retry ONLY connection-layer failure before fn() runs, NEVER COMMIT."""
        for attempt in range(len(self._backoff_schedule) + 1):
            entered_mutation = False
            try:
                with self._pool.connection() as conn:
                    with conn.transaction():
                        conn.execute(
                            "SELECT set_config('lock_timeout', '5s', true), set_config('statement_timeout', '15s', true)"
                        )
                        entered_mutation = True
                        return fn(conn)
            except Exception as exc:
                if (
                    not entered_mutation
                    and is_retryable_pg_connection_error(exc)
                    and attempt < len(self._backoff_schedule)
                ):
                    time.sleep(self._backoff_schedule[attempt])
                    continue
                raise
        raise RuntimeError("Unreachable write retry state")

    def workspace(self) -> str:
        return LOCAL_WORKSPACE

    def ping(self) -> bool:
        """Execute lightweight SELECT 1 probe for explicit deep readiness checks."""
        def _probe(conn: psycopg.Connection[dict[str, Any]]) -> bool:
            row = conn.execute("SELECT 1 AS ok").fetchone()
            return bool(row and row["ok"] == 1)

        return self._run_read(_probe)

    # ------------------------------------------------------------------
    # Legacy Monolithic Configuration Versions
    # ------------------------------------------------------------------

    def read(self, scope: str, month: str) -> dict[str, Any] | None:
        def _op(conn: psycopg.Connection[dict[str, Any]]):
            row = conn.execute(
                """SELECT v.id, v.content_json FROM configuration_heads h
                JOIN configuration_versions v
                  ON (h.workspace_id, h.month, h.configuration_id) = (v.workspace_id, v.month, v.id)
                WHERE h.workspace_id = %s AND h.month = %s""",
                (scope, month),
            ).fetchone()
            if row:
                return {"configurationId": row["id"], **json.loads(row["content_json"])}
            return None

        return self._run_read(_op)

    def read_configuration_version(self, scope: str, configuration_id: str | UUID) -> dict[str, Any] | None:
        cid = _canon_uuid(configuration_id)

        def _op(conn: psycopg.Connection[dict[str, Any]]):
            row = conn.execute(
                """SELECT id, month, schema_version, policy_version, content_json, content_hash, created_at
                FROM configuration_versions
                WHERE workspace_id = %s AND id = %s""",
                (scope, cid),
            ).fetchone()
            return format_configuration_version_row(row) if row else None

        return self._run_read(_op)

    @staticmethod
    def _allocate_staff(conn: psycopg.Connection[dict[str, Any]], scope: str, staff: list[dict[str, Any]], now: datetime) -> None:
        # Phase 1: Lock existing staff_registry rows in deterministic sorted staffId order to avoid 40P01 deadlocks.
        existing_by_id: dict[str, Any] = {}
        for sid in sorted({str(person["staffId"]) for person in staff}):
            row = conn.execute(
                "SELECT workspace_id, employee_number FROM staff_registry WHERE staff_id = %s FOR UPDATE",
                (sid,),
            ).fetchone()
            if row is not None:
                existing_by_id[sid] = row

        next_number = int(
            conn.execute(
                "SELECT coalesce(max(employee_number), 0) + 1 AS next_num FROM staff_registry WHERE workspace_id = %s",
                (scope,),
            ).fetchone()["next_num"]
        )

        # Phase 2: Preserve original staff list order for employeeNumber allocation (SHA-256 parity with SQLite).
        to_insert: list[tuple[str, int]] = []
        seen_new: dict[str, int] = {}
        for person in staff:
            staff_id = str(person["staffId"])
            row = existing_by_id.get(staff_id)
            if row is not None:
                if row["workspace_id"] != scope or person["employeeNumber"] not in (None, row["employee_number"]):
                    raise Conflict("STAFF_IDENTITY_CONFLICT")
                person["employeeNumber"] = row["employee_number"]
            else:
                if person["employeeNumber"] is not None:
                    raise Conflict("STAFF_IDENTITY_CONFLICT")
                if staff_id in seen_new:
                    person["employeeNumber"] = seen_new[staff_id]
                else:
                    assigned = next_number
                    next_number += 1
                    seen_new[staff_id] = assigned
                    person["employeeNumber"] = assigned
                    to_insert.append((staff_id, assigned))

        # Phase 3: Insert new staff_registry rows in deterministic sorted staffId order.
        for staff_id, emp_no in sorted(to_insert, key=lambda item: item[0]):
            inserted = conn.execute(
                """INSERT INTO staff_registry(staff_id, workspace_id, employee_number, created_at)
                VALUES (%s, %s, %s, %s)
                ON CONFLICT (staff_id) DO NOTHING
                RETURNING employee_number""",
                (staff_id, scope, emp_no, now),
            ).fetchone()
            if inserted is None:
                raise Conflict("STAFF_IDENTITY_CONFLICT")

    def save(self, scope: str, model: Configuration, base: str | None, key: str) -> dict[str, Any]:
        config = model.model_dump(mode="json", by_alias=True)
        request_hash = digest([base, config])
        month = config["period"]["month"]
        now = datetime.now(UTC)

        def _op(conn: psycopg.Connection[dict[str, Any]]) -> dict[str, Any]:
            ws = conn.execute("SELECT id FROM workspaces WHERE id = %s FOR NO KEY UPDATE", (scope,)).fetchone()
            if ws is None:
                raise NotFound("WORKSPACE_NOT_FOUND")
            replay = conn.execute(
                """SELECT request_hash, response_json FROM idempotency_requests
                WHERE workspace_id = %s AND operation = 'configuration' AND request_key = %s
                FOR UPDATE""",
                (scope, key),
            ).fetchone()
            if replay:
                if replay["request_hash"] != request_hash:
                    raise Conflict("IDEMPOTENCY_CONFLICT")
                return json.loads(replay["response_json"])
            head = conn.execute(
                """SELECT configuration_id FROM configuration_heads
                WHERE workspace_id = %s AND month = %s FOR UPDATE""",
                (scope, month),
            ).fetchone()
            if (head["configuration_id"] if head else None) != base:
                raise Conflict("CONFIGURATION_CONFLICT")
            try:
                with conn.transaction():
                    self._allocate_staff(conn, scope, config["staff"], now)
                    version = str(uuid4())
                    snapshot = {"configuration": config, "effectivePolicy": effective_policy(config)}
                    conn.execute(
                        """INSERT INTO configuration_versions(
                            id, workspace_id, month, schema_version, policy_version,
                            content_json, content_hash, created_at
                        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
                        (version, scope, month, 1, POLICY_VERSION, encoded(snapshot), digest(snapshot), now),
                    )
                    conn.execute(
                        """INSERT INTO configuration_heads(workspace_id, month, configuration_id)
                        VALUES (%s, %s, %s)
                        ON CONFLICT (workspace_id, month) DO UPDATE SET configuration_id = EXCLUDED.configuration_id""",
                        (scope, month, version),
                    )
                    response = {"configurationId": version, **snapshot}
                    inserted_idem = conn.execute(
                        """INSERT INTO idempotency_requests(
                            workspace_id, operation, request_key, request_hash,
                            response_status, response_json, created_at
                        ) VALUES (%s, 'configuration', %s, %s, 200, %s, %s)
                        ON CONFLICT (workspace_id, operation, request_key) DO NOTHING
                        RETURNING request_key""",
                        (scope, key, request_hash, encoded(response), now),
                    ).fetchone()
                    if inserted_idem is None:
                        existing_idem = conn.execute(
                            """SELECT request_hash, response_json FROM idempotency_requests
                            WHERE workspace_id = %s AND operation = 'configuration' AND request_key = %s""",
                            (scope, key),
                        ).fetchone()
                        if existing_idem is None or existing_idem["request_hash"] != request_hash:
                            raise Conflict("IDEMPOTENCY_CONFLICT")
                        raise _IdempotencyReplay(existing_idem["response_json"])
                    return response
            except _IdempotencyReplay as rep:
                return json.loads(rep.response_json)
            except pg_errors.ForeignKeyViolation as exc:
                raise NotFound("WORKSPACE_NOT_FOUND") from exc

        return self._run_write(_op)

    # ------------------------------------------------------------------
    # Split Persistent Storage (clinic_settings + monthly_leaves)
    # ------------------------------------------------------------------

    def get_clinic_settings(self, scope: str) -> dict[str, Any] | None:
        def _op(conn: psycopg.Connection[dict[str, Any]]):
            row = conn.execute(
                """SELECT schema_version, policy_version, content_json, content_hash, updated_at
                FROM clinic_settings WHERE workspace_id = %s""",
                (scope,),
            ).fetchone()
            return format_clinic_settings_row(row) if row is not None else None

        return self._run_read(_op)

    def upsert_clinic_settings(self, scope: str, model: ClinicSettingsPayload) -> dict[str, Any]:
        clinic_data = model.model_dump(mode="json", by_alias=True)
        now = datetime.now(UTC)

        def _op(conn: psycopg.Connection[dict[str, Any]]) -> dict[str, Any]:
            ws = conn.execute("SELECT id FROM workspaces WHERE id = %s FOR NO KEY UPDATE", (scope,)).fetchone()
            if ws is None:
                raise NotFound("WORKSPACE_NOT_FOUND")
            self._allocate_staff(conn, scope, clinic_data["staff"], now)
            policy = effective_policy(clinic_data)
            snapshot = {"clinicSettings": clinic_data, "effectivePolicy": policy}
            content_json = encoded(snapshot)
            content_hash = digest(snapshot)
            conn.execute(
                """INSERT INTO clinic_settings(
                    workspace_id, schema_version, policy_version, content_json, content_hash, updated_at
                ) VALUES (%s, %s, %s, %s, %s, %s)
                ON CONFLICT (workspace_id) DO UPDATE SET
                    schema_version = EXCLUDED.schema_version,
                    policy_version = EXCLUDED.policy_version,
                    content_json = EXCLUDED.content_json,
                    content_hash = EXCLUDED.content_hash,
                    updated_at = EXCLUDED.updated_at""",
                (scope, 1, POLICY_VERSION, content_json, content_hash, now),
            )
            return {
                "exists": True,
                "schemaVersion": 1,
                "policyVersion": POLICY_VERSION,
                "clinicSettings": clinic_data,
                "effectivePolicy": policy,
                "contentHash": content_hash,
                "updatedAt": now.isoformat(),
            }

        return self._run_write(_op)

    def get_monthly_leave(self, scope: str, month: str) -> dict[str, Any]:
        def _op(conn: psycopg.Connection[dict[str, Any]]):
            row = conn.execute(
                """SELECT content_json, content_hash, updated_at
                FROM monthly_leaves WHERE workspace_id = %s AND month = %s""",
                (scope, month),
            ).fetchone()
            return format_monthly_leave_row(month, row)

        return self._run_read(_op)

    def upsert_monthly_leave(self, scope: str, model: MonthlyLeavePayload) -> dict[str, Any]:
        leave_data = model.model_dump(mode="json", by_alias=True)
        month = leave_data["month"]
        now = datetime.now(UTC)

        def _op(conn: psycopg.Connection[dict[str, Any]]) -> dict[str, Any]:
            ws = conn.execute("SELECT id FROM workspaces WHERE id = %s FOR SHARE", (scope,)).fetchone()
            if ws is None:
                raise NotFound("CLINIC_SETTINGS_NOT_FOUND")
            clinic_row = conn.execute(
                "SELECT content_json FROM clinic_settings WHERE workspace_id = %s FOR SHARE",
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
            conn.execute(
                """INSERT INTO monthly_leaves(
                    workspace_id, month, content_json, content_hash, updated_at
                ) VALUES (%s, %s, %s, %s, %s)
                ON CONFLICT (workspace_id, month) DO UPDATE SET
                    content_json = EXCLUDED.content_json,
                    content_hash = EXCLUDED.content_hash,
                    updated_at = EXCLUDED.updated_at""",
                (scope, month, content_json, content_hash, now),
            )
            return {
                "exists": True,
                "month": month,
                "closedDates": stored["closedDates"],
                "requests": stored["requests"],
                "contentHash": content_hash,
                "updatedAt": now.isoformat(),
            }

        return self._run_write(_op)

    # ------------------------------------------------------------------
    # Run & Version Persistence
    # ------------------------------------------------------------------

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
        max_queued: int | None = None,
        quota_config=None,
        replay_tracker: list[bool] | None = None,
    ) -> dict[str, Any]:
        confirmed_sorted = validate_run_creation_args(
            key=key,
            seed=seed,
            budget_ms=budget_ms,
            accept_missing_requests=accept_missing_requests,
            confirmed_missing_staff_ids=confirmed_missing_staff_ids,
        )
        now = datetime.now(UTC)

        def _op(conn: psycopg.Connection[dict[str, Any]]) -> dict[str, Any]:
            ws = conn.execute("SELECT id FROM workspaces WHERE id = %s FOR NO KEY UPDATE", (scope,)).fetchone()
            if ws is None:
                raise NotFound("CLINIC_SETTINGS_NOT_FOUND")
            clinic_row = conn.execute(
                "SELECT schema_version, policy_version, content_json, content_hash FROM clinic_settings WHERE workspace_id = %s",
                (scope,),
            ).fetchone()
            if clinic_row is None:
                raise NotFound("CLINIC_SETTINGS_NOT_FOUND")
            leave_row = conn.execute(
                "SELECT content_json, content_hash FROM monthly_leaves WHERE workspace_id = %s AND month = %s",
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
            replay = conn.execute(
                """SELECT request_hash, response_json FROM idempotency_requests
                WHERE workspace_id = %s AND operation = 'run_create_split' AND request_key = %s
                FOR UPDATE""",
                (scope, key),
            ).fetchone()
            if replay:
                if replay["request_hash"] != request_hash:
                    raise Conflict("IDEMPOTENCY_CONFLICT")
                receipt = json.loads(replay["response_json"])
                run_row = conn.execute(
                    """SELECT id, configuration_id, month, mode, seed, budget_ms,
                              input_json, input_hash, created_at
                    FROM runs WHERE workspace_id = %s AND id = %s""",
                    (scope, receipt["runId"]),
                ).fetchone()
                if run_row is None:
                    raise NotFound("RUN_NOT_FOUND")
                if replay_tracker is not None:
                    replay_tracker.clear()
                    replay_tracker.append(True)
                return format_run_creation_receipt(run_row)

            active_run = conn.execute(
                "SELECT id FROM runs WHERE workspace_id = %s AND job_state IN ('QUEUED', 'RUNNING') LIMIT 1",
                (scope,),
            ).fetchone()
            if active_run is not None:
                raise Conflict("ACTIVE_RUN_EXISTS", details={"activeRunId": active_run["id"]})
            if max_queued is not None:
                queued_row = conn.execute("SELECT COUNT(*) AS cnt FROM runs WHERE job_state = 'QUEUED'").fetchone()
                if queued_row is not None and int(queued_row["cnt"]) >= max_queued:
                    raise Conflict("SERVICE_BUSY")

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

            actual_missing = validate_missing_requests(
                configuration,
                month=month,
                accept_missing_requests=accept_missing_requests,
                confirmed_sorted=confirmed_sorted,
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
            self._check_quota(conn, scope, quota_config)

            try:
                with conn.transaction():
                    try:
                        with conn.transaction():
                            conn.execute(
                                """INSERT INTO runs(
                                    id, workspace_id, configuration_id, month, mode,
                                    input_json, input_hash, seed, budget_ms,
                                    job_state, outcome, progress_json,
                                    created_at, started_at, finished_at, error_json
                                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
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
                    except pg_errors.UniqueViolation as exc:
                        constraint = getattr(getattr(exc, "diag", None), "constraint_name", None)
                        if constraint == "runs_one_active_per_workspace":
                            conflict_row = conn.execute(
                                "SELECT id FROM runs WHERE workspace_id = %s AND job_state IN ('QUEUED', 'RUNNING') LIMIT 1",
                                (scope,),
                            ).fetchone()
                            details = {"activeRunId": conflict_row["id"]} if conflict_row is not None else None
                            raise Conflict("ACTIVE_RUN_EXISTS", details=details) from exc
                        raise

                    inserted_idem = conn.execute(
                        """INSERT INTO idempotency_requests(
                            workspace_id, operation, request_key, request_hash,
                            response_status, response_json, created_at
                        ) VALUES (%s, 'run_create_split', %s, %s, 202, %s, %s)
                        ON CONFLICT (workspace_id, operation, request_key) DO NOTHING
                        RETURNING request_key""",
                        (scope, key, request_hash, encoded({"runId": run_id}), now),
                    ).fetchone()
                    if inserted_idem is None:
                        existing_idem = conn.execute(
                            """SELECT request_hash, response_json FROM idempotency_requests
                            WHERE workspace_id = %s AND operation = 'run_create_split' AND request_key = %s""",
                            (scope, key),
                        ).fetchone()
                        if existing_idem is None or existing_idem["request_hash"] != request_hash:
                            raise Conflict("IDEMPOTENCY_CONFLICT")
                        raise _IdempotencyReplay(existing_idem["response_json"])
            except _IdempotencyReplay as rep:
                receipt = json.loads(rep.response_json)
                replay_row = conn.execute(
                    """SELECT id, configuration_id, month, mode, seed, budget_ms,
                              input_json, input_hash, created_at
                    FROM runs WHERE workspace_id = %s AND id = %s""",
                    (scope, receipt["runId"]),
                ).fetchone()
                if replay_row is None:
                    raise NotFound("RUN_NOT_FOUND")
                if replay_tracker is not None:
                    replay_tracker.clear()
                    replay_tracker.append(True)
                return format_run_creation_receipt(replay_row)

            run_row = conn.execute(
                """SELECT id, configuration_id, month, mode, seed, budget_ms,
                          input_json, input_hash, created_at
                FROM runs WHERE workspace_id = %s AND id = %s""",
                (scope, run_id),
            ).fetchone()
            if replay_tracker is not None:
                replay_tracker.clear()
                replay_tracker.append(False)
            return format_run_creation_receipt(run_row)

        return self._run_write(_op)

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
        max_queued: int | None = None,
        quota_config=None,
        replay_tracker: list[bool] | None = None,
    ) -> dict[str, Any]:
        confirmed_sorted = validate_run_creation_args(
            key=key,
            seed=seed,
            budget_ms=budget_ms,
            accept_missing_requests=accept_missing_requests,
            confirmed_missing_staff_ids=confirmed_missing_staff_ids,
        )
        config_id_str = str(UUID(str(configuration_id)))
        request_hash = digest(
            {
                "configurationId": config_id_str,
                "seed": seed,
                "budgetMs": budget_ms,
                "acceptMissingRequests": accept_missing_requests,
                "confirmedMissingStaffIds": list(confirmed_sorted),
            }
        )
        now = datetime.now(UTC)

        def _op(conn: psycopg.Connection[dict[str, Any]]) -> dict[str, Any]:
            ws = conn.execute("SELECT id FROM workspaces WHERE id = %s FOR NO KEY UPDATE", (scope,)).fetchone()
            if ws is None:
                raise NotFound("CONFIGURATION_NOT_FOUND")
            replay = conn.execute(
                """SELECT request_hash, response_json FROM idempotency_requests
                WHERE workspace_id = %s AND operation = 'run_create' AND request_key = %s
                FOR UPDATE""",
                (scope, key),
            ).fetchone()
            if replay:
                if replay["request_hash"] != request_hash:
                    raise Conflict("IDEMPOTENCY_CONFLICT")
                receipt = json.loads(replay["response_json"])
                run_row = conn.execute(
                    """SELECT id, configuration_id, month, mode, seed, budget_ms,
                              input_json, input_hash, created_at
                    FROM runs WHERE workspace_id = %s AND id = %s""",
                    (scope, receipt["runId"]),
                ).fetchone()
                if run_row is None:
                    raise NotFound("RUN_NOT_FOUND")
                if replay_tracker is not None:
                    replay_tracker.clear()
                    replay_tracker.append(True)
                return format_run_creation_receipt(run_row)

            cfg_row = conn.execute(
                """SELECT id, month, schema_version, policy_version, content_json
                FROM configuration_versions
                WHERE workspace_id = %s AND id = %s""",
                (scope, config_id_str),
            ).fetchone()
            if cfg_row is None:
                raise NotFound("CONFIGURATION_NOT_FOUND")

            active_run = conn.execute(
                "SELECT id FROM runs WHERE workspace_id = %s AND job_state IN ('QUEUED', 'RUNNING') LIMIT 1",
                (scope,),
            ).fetchone()
            if active_run is not None:
                raise Conflict("ACTIVE_RUN_EXISTS", details={"activeRunId": active_run["id"]})
            if max_queued is not None:
                queued_row = conn.execute("SELECT COUNT(*) AS cnt FROM runs WHERE job_state = 'QUEUED'").fetchone()
                if queued_row is not None and int(queued_row["cnt"]) >= max_queued:
                    raise Conflict("SERVICE_BUSY")

            content = json.loads(cfg_row["content_json"])
            configuration = content["configuration"]
            policy = content["effectivePolicy"]
            month = cfg_row["month"]
            mode = configuration["mode"]
            if mode != "COMFORT":
                raise ValueError("MODE_NOT_AVAILABLE")

            actual_missing = validate_missing_requests(
                configuration,
                month=month,
                accept_missing_requests=accept_missing_requests,
                confirmed_sorted=confirmed_sorted,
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
            self._check_quota(conn, scope, quota_config)

            try:
                with conn.transaction():
                    try:
                        with conn.transaction():
                            conn.execute(
                                """INSERT INTO runs(
                                    id, workspace_id, configuration_id, month, mode,
                                    input_json, input_hash, seed, budget_ms,
                                    job_state, outcome, progress_json,
                                    created_at, started_at, finished_at, error_json
                                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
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
                    except pg_errors.UniqueViolation as exc:
                        constraint = getattr(getattr(exc, "diag", None), "constraint_name", None)
                        if constraint == "runs_one_active_per_workspace":
                            conflict_row = conn.execute(
                                "SELECT id FROM runs WHERE workspace_id = %s AND job_state IN ('QUEUED', 'RUNNING') LIMIT 1",
                                (scope,),
                            ).fetchone()
                            details = {"activeRunId": conflict_row["id"]} if conflict_row is not None else None
                            raise Conflict("ACTIVE_RUN_EXISTS", details=details) from exc
                        raise

                    inserted_idem = conn.execute(
                        """INSERT INTO idempotency_requests(
                            workspace_id, operation, request_key, request_hash,
                            response_status, response_json, created_at
                        ) VALUES (%s, 'run_create', %s, %s, 202, %s, %s)
                        ON CONFLICT (workspace_id, operation, request_key) DO NOTHING
                        RETURNING request_key""",
                        (scope, key, request_hash, encoded({"runId": run_id}), now),
                    ).fetchone()
                    if inserted_idem is None:
                        existing_idem = conn.execute(
                            """SELECT request_hash, response_json FROM idempotency_requests
                            WHERE workspace_id = %s AND operation = 'run_create' AND request_key = %s""",
                            (scope, key),
                        ).fetchone()
                        if existing_idem is None or existing_idem["request_hash"] != request_hash:
                            raise Conflict("IDEMPOTENCY_CONFLICT")
                        raise _IdempotencyReplay(existing_idem["response_json"])
            except _IdempotencyReplay as rep:
                receipt = json.loads(rep.response_json)
                replay_row = conn.execute(
                    """SELECT id, configuration_id, month, mode, seed, budget_ms,
                              input_json, input_hash, created_at
                    FROM runs WHERE workspace_id = %s AND id = %s""",
                    (scope, receipt["runId"]),
                ).fetchone()
                if replay_row is None:
                    raise NotFound("RUN_NOT_FOUND")
                if replay_tracker is not None:
                    replay_tracker.clear()
                    replay_tracker.append(True)
                return format_run_creation_receipt(replay_row)

            run_row = conn.execute(
                """SELECT id, configuration_id, month, mode, seed, budget_ms,
                          input_json, input_hash, created_at
                FROM runs WHERE workspace_id = %s AND id = %s""",
                (scope, run_id),
            ).fetchone()
            if replay_tracker is not None:
                replay_tracker.clear()
                replay_tracker.append(False)
            return format_run_creation_receipt(run_row)

        return self._run_write(_op)

    @staticmethod
    def _fetch_run_joined(conn: psycopg.Connection[dict[str, Any]], scope: str, run_id: str) -> dict[str, Any] | None:
        return conn.execute(
            """SELECT
                r.id, r.workspace_id, r.configuration_id, r.month, r.mode,
                r.input_json, r.input_hash, r.seed, r.budget_ms,
                r.job_state, r.outcome, r.progress_json,
                r.created_at, r.started_at, r.finished_at, r.error_json,
                rr.id AS result_id, rr.normal_json, rr.final_json,
                rr.validation_json, rr.normal_hash, rr.final_hash, rr.finalized_at
            FROM runs r
            LEFT JOIN run_results rr ON (rr.workspace_id, rr.run_id) = (r.workspace_id, r.id)
            WHERE r.workspace_id = %s AND r.id = %s""",
            (scope, run_id),
        ).fetchone()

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
        validate_transition_run_state_args(
            expected_states=expected_states,
            new_state=new_state,
            outcome=outcome,
        )
        run_id_str = _canon_uuid(run_id)
        now = datetime.now(UTC)

        def _op(conn: psycopg.Connection[dict[str, Any]]) -> dict[str, Any]:
            existing = conn.execute(
                """SELECT job_state, progress_json, started_at, finished_at
                FROM runs WHERE workspace_id = %s AND id = %s FOR UPDATE""",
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
            cursor = conn.execute(
                """UPDATE runs
                SET job_state = %s, outcome = %s, progress_json = %s,
                    started_at = %s, finished_at = %s, error_json = %s
                WHERE workspace_id = %s AND id = %s AND job_state = ANY(%s)""",
                (
                    new_state,
                    outcome,
                    encoded(merged_progress),
                    started_at,
                    finished_at,
                    encoded(dict(error)) if error is not None else None,
                    scope,
                    run_id_str,
                    list(expected_states),
                ),
            )
            if cursor.rowcount != 1:
                raise Conflict("RUN_STATE_CONFLICT")
            row = self._fetch_run_joined(conn, scope, run_id_str)
            assert row is not None
            return format_run_row(row, include_snapshots=True)

        return self._run_write(_op)

    @staticmethod
    def _load_active_run_matching_input(
        conn: psycopg.Connection[dict[str, Any]],
        scope: str,
        run_id_str: str,
        input_config_dump: Mapping[str, Any],
        policy: Mapping[str, Any],
    ) -> dict[str, Any]:
        ws = conn.execute("SELECT id FROM workspaces WHERE id = %s FOR SHARE", (scope,)).fetchone()
        if ws is None:
            raise NotFound("RUN_NOT_FOUND")
        run_row = conn.execute(
            "SELECT job_state, input_json, progress_json FROM runs WHERE workspace_id = %s AND id = %s FOR UPDATE",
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

        now = datetime.now(UTC)
        now_iso = now.isoformat()
        normal_payload = serialize_normal_snapshot(month_input, normal_snapshot, solver_info=solver_info)
        normal_json = encoded(normal_payload)
        normal_hash = digest(normal_payload)
        validation_payload = {
            "normal": {"verified": True, "errors": [], "checkedAt": now_iso},
            "final": None,
        }
        input_config_dump = month_input.config.model_dump(mode="json", by_alias=True)
        run_id_str = _canon_uuid(run_id)

        def _op(conn: psycopg.Connection[dict[str, Any]]) -> dict[str, Any]:
            run_row = self._load_active_run_matching_input(
                conn, scope, run_id_str, input_config_dump, month_input.policy
            )
            existing_result = conn.execute(
                "SELECT id, finalized_at FROM run_results WHERE workspace_id = %s AND run_id = %s FOR UPDATE",
                (scope, run_id_str),
            ).fetchone()
            if existing_result is not None:
                if existing_result["finalized_at"] is not None:
                    raise Conflict("RESULT_ALREADY_FINALIZED")
                cursor = conn.execute(
                    """UPDATE run_results
                    SET normal_json = %s, validation_json = %s, normal_hash = %s
                    WHERE workspace_id = %s AND run_id = %s AND finalized_at IS NULL""",
                    (normal_json, encoded(validation_payload), normal_hash, scope, run_id_str),
                )
                if cursor.rowcount != 1:
                    raise Conflict("RESULT_ALREADY_FINALIZED")
            else:
                result_id = str(uuid4())
                conn.execute(
                    """INSERT INTO run_results(
                        id, workspace_id, run_id,
                        normal_json, final_json, validation_json,
                        normal_hash, final_hash, created_at, finalized_at
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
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
            cursor = conn.execute(
                """UPDATE runs
                SET progress_json = %s, started_at = COALESCE(started_at, %s)
                WHERE workspace_id = %s AND id = %s AND job_state IN ('QUEUED', 'RUNNING')""",
                (encoded(merged_progress), now, scope, run_id_str),
            )
            if cursor.rowcount != 1:
                raise Conflict("RUN_STATE_CONFLICT")
            row = self._fetch_run_joined(conn, scope, run_id_str)
            assert row is not None
            return format_run_row(row, include_snapshots=True)

        return self._run_write(_op)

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
        if not errors:
            errors = verify_protection(month_input, normal_snapshot, solver_info)
        if errors:
            raise SnapshotValidationError(errors)

        now = datetime.now(UTC)
        now_iso = now.isoformat()
        normal_payload = serialize_normal_snapshot(month_input, normal_snapshot, solver_info=solver_info)
        normal_json = encoded(normal_payload)
        normal_hash = digest(normal_payload)
        final_payload = serialize_final_snapshot(final_snapshot, solver_info=solver_info)
        final_json = encoded(final_payload)
        final_hash = digest(final_payload)
        validation_payload = {
            "normal": {"verified": True, "errors": [], "checkedAt": now_iso},
            "final": {"verified": True, "errors": [], "checkedAt": now_iso},
        }
        input_config_dump = month_input.config.model_dump(mode="json", by_alias=True)
        run_id_str = _canon_uuid(run_id)

        def _op(conn: psycopg.Connection[dict[str, Any]]) -> dict[str, Any]:
            run_row = self._load_active_run_matching_input(
                conn, scope, run_id_str, input_config_dump, month_input.policy
            )
            existing_result = conn.execute(
                "SELECT id, normal_json, finalized_at FROM run_results WHERE workspace_id = %s AND run_id = %s FOR UPDATE",
                (scope, run_id_str),
            ).fetchone()
            if existing_result is not None:
                if existing_result["finalized_at"] is not None:
                    raise Conflict("RESULT_ALREADY_FINALIZED")
                saved_normal = json.loads(existing_result["normal_json"])
                if _normal_core(saved_normal) != _normal_core(normal_payload):
                    raise Conflict("NORMAL_CHECKPOINT_MISMATCH")
                cursor = conn.execute(
                    """UPDATE run_results
                    SET final_json = %s, validation_json = %s, final_hash = %s, finalized_at = %s
                    WHERE workspace_id = %s AND run_id = %s AND finalized_at IS NULL""",
                    (final_json, encoded(validation_payload), final_hash, now, scope, run_id_str),
                )
                if cursor.rowcount != 1:
                    raise Conflict("RESULT_ALREADY_FINALIZED")
            else:
                result_id = str(uuid4())
                conn.execute(
                    """INSERT INTO run_results(
                        id, workspace_id, run_id,
                        normal_json, final_json, validation_json,
                        normal_hash, final_hash, created_at, finalized_at
                    ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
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
            cursor = conn.execute(
                """UPDATE runs
                SET job_state = 'COMPLETED',
                    outcome = 'SOLVED',
                    progress_json = %s,
                    started_at = COALESCE(started_at, %s),
                    finished_at = %s,
                    error_json = NULL
                WHERE workspace_id = %s AND id = %s AND job_state IN ('QUEUED', 'RUNNING')""",
                (encoded(merged_progress), now, now, scope, run_id_str),
            )
            if cursor.rowcount != 1:
                raise Conflict("RUN_STATE_CONFLICT")
            row = self._fetch_run_joined(conn, scope, run_id_str)
            assert row is not None
            return format_run_row(row, include_snapshots=True)

        return self._run_write(_op)

    def get_run(self, scope: str, run_id: str | UUID) -> dict[str, Any] | None:
        rid = _canon_uuid(run_id)

        def _op(conn: psycopg.Connection[dict[str, Any]]):
            row = self._fetch_run_joined(conn, scope, rid)
            return format_run_row(row, include_snapshots=True) if row is not None else None

        return self._run_read(_op)

    def list_runs(
        self,
        scope: str,
        month: str,
        *,
        published_only: bool = False,
        page: int = 1,
        page_size: int = 20,
    ) -> dict[str, Any]:
        validate_list_runs_args(page=page, page_size=page_size)
        published_clause = (
            " AND r.job_state = 'COMPLETED' AND r.outcome = 'SOLVED'"
            " AND rr.final_json IS NOT NULL AND rr.finalized_at IS NOT NULL"
            if published_only
            else ""
        )
        offset = (page - 1) * page_size

        def _op(conn: psycopg.Connection[dict[str, Any]]) -> dict[str, Any]:
            total = int(
                conn.execute(
                    f"""SELECT count(*) AS cnt
                    FROM runs r
                    LEFT JOIN run_results rr ON (rr.workspace_id, rr.run_id) = (r.workspace_id, r.id)
                    WHERE r.workspace_id = %s AND r.month = %s{published_clause}""",
                    (scope, month),
                ).fetchone()["cnt"]
            )
            rows = conn.execute(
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
                WHERE r.workspace_id = %s AND r.month = %s{published_clause}
                ORDER BY r.created_at DESC, r.id DESC
                LIMIT %s OFFSET %s""",
                (scope, month, page_size, offset),
            ).fetchall()
            return {
                "items": [format_run_row(row, include_snapshots=False) for row in rows],
                "page": page,
                "pageSize": page_size,
                "total": total,
            }

        return self._run_read(_op, repeatable_read=True)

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
        run_id_str = _canon_uuid(run_id)
        now = datetime.now(UTC)

        def _op(conn: psycopg.Connection[dict[str, Any]]) -> dict[str, Any] | None:
            existing = conn.execute(
                """SELECT progress_json FROM runs
                WHERE workspace_id = %s AND id = %s AND job_state = 'QUEUED'
                FOR UPDATE""",
                (scope, run_id_str),
            ).fetchone()
            if existing is None:
                return None
            merged = json.loads(existing["progress_json"])
            merged.update({"phase": "NORMAL", "elapsedMs": merged.get("elapsedMs", 0)})
            cursor = conn.execute(
                """UPDATE runs
                SET job_state = 'RUNNING', started_at = COALESCE(started_at, %s), progress_json = %s
                WHERE workspace_id = %s AND id = %s AND job_state = 'QUEUED'""",
                (now, encoded(merged), scope, run_id_str),
            )
            if cursor.rowcount != 1:
                return None
            row = self._fetch_run_joined(conn, scope, run_id_str)
            return format_run_row(row, include_snapshots=True) if row is not None else None

        return self._run_write(_op)

    def claim_next_queued_run(self, *, concurrency=None, consume_dispatch=False) -> tuple[str, dict[str, Any]] | None:
        now = datetime.now(UTC)

        def _op(conn: psycopg.Connection[dict[str, Any]]) -> tuple[str, dict[str, Any]] | None:
            if concurrency is not None:
                self._lock_dispatch(conn)
                if consume_dispatch:
                    conn.execute("""UPDATE solver_dispatch_state SET inflight_dispatches=inflight_dispatches-1
                        WHERE inflight_dispatches>0""")
                active = conn.execute("SELECT COUNT(*) AS n FROM runs WHERE job_state='RUNNING'").fetchone()
                if active["n"] >= concurrency:
                    return None
            candidate = conn.execute(
                """SELECT workspace_id, id, progress_json
                FROM runs
                WHERE job_state = 'QUEUED'
                ORDER BY created_at ASC, id ASC
                LIMIT 1
                FOR UPDATE SKIP LOCKED"""
            ).fetchone()
            if candidate is None:
                return None
            scope = candidate["workspace_id"]
            run_id_str = candidate["id"]
            merged = json.loads(candidate["progress_json"])
            merged.update({"phase": "NORMAL", "elapsedMs": merged.get("elapsedMs", 0)})
            cursor = conn.execute(
                """UPDATE runs
                SET job_state = 'RUNNING', started_at = COALESCE(started_at, %s), progress_json = %s
                WHERE workspace_id = %s AND id = %s AND job_state = 'QUEUED'""",
                (now, encoded(merged), scope, run_id_str),
            )
            if cursor.rowcount != 1:
                return None
            row = self._fetch_run_joined(conn, scope, run_id_str)
            assert row is not None
            return scope, format_run_row(row, include_snapshots=True)

        return self._run_write(_op)

    def has_run_idempotency(self, scope: str, operation: str, key: str) -> bool:
        def _op(conn: psycopg.Connection[dict[str, Any]]) -> bool:
            row = conn.execute(
                "SELECT 1 FROM idempotency_requests WHERE workspace_id = %s AND operation = %s AND request_key = %s",
                (scope, operation, key),
            ).fetchone()
            return row is not None

        return self._run_read(_op)

    def count_queued_runs(self) -> int:
        def _op(conn: psycopg.Connection[dict[str, Any]]) -> int:
            row = conn.execute("SELECT COUNT(*) AS cnt FROM runs WHERE job_state = 'QUEUED'").fetchone()
            return int(row["cnt"]) if row is not None else 0

        return self._run_read(_op)

    def get_queued_position(self, scope: str, run_id: str | UUID) -> int | None:
        """Return 0-indexed FIFO queue position among persistent QUEUED runs, or None if not QUEUED."""
        run_id_str = _canon_uuid(run_id)

        def _op(conn: psycopg.Connection[dict[str, Any]]) -> int | None:
            target = conn.execute(
                "SELECT created_at, id FROM runs WHERE workspace_id = %s AND id = %s AND job_state = 'QUEUED'",
                (scope, run_id_str),
            ).fetchone()
            if target is None:
                return None
            row = conn.execute(
                """SELECT COUNT(*) AS cnt FROM runs
                WHERE job_state = 'QUEUED' AND (created_at, id) < (%s, %s)""",
                (target["created_at"], target["id"]),
            ).fetchone()
            return int(row["cnt"]) if row is not None else 0

        return self._run_read(_op)

    def update_run_progress(
        self,
        scope: str,
        run_id: str | UUID,
        *,
        progress: Mapping[str, Any],
    ) -> bool:
        run_id_str = _canon_uuid(run_id)

        def _op(conn: psycopg.Connection[dict[str, Any]]) -> bool:
            existing = conn.execute(
                """SELECT progress_json FROM runs
                WHERE workspace_id = %s AND id = %s AND job_state = 'RUNNING'
                FOR UPDATE""",
                (scope, run_id_str),
            ).fetchone()
            if existing is None:
                return False
            merged = json.loads(existing["progress_json"])
            merged.update(dict(progress))
            cursor = conn.execute(
                """UPDATE runs
                SET progress_json = %s
                WHERE workspace_id = %s AND id = %s AND job_state = 'RUNNING'""",
                (encoded(merged), scope, run_id_str),
            )
            return cursor.rowcount == 1

        return self._run_write(_op)

    def recover_runs_on_startup(self) -> dict[str, Any]:
        now = datetime.now(UTC)

        def _op(conn: psycopg.Connection[dict[str, Any]]) -> dict[str, Any]:
            interrupted_ids: list[str] = []
            stale_rows = conn.execute(
                """SELECT workspace_id, id, progress_json FROM runs
                WHERE job_state = 'RUNNING'
                ORDER BY created_at ASC, id ASC
                FOR UPDATE SKIP LOCKED"""
            ).fetchall()
            for row in stale_rows:
                merged = json.loads(row["progress_json"])
                merged["phase"] = "INTERRUPTED"
                merged["stopReason"] = "SERVER_RESTARTED"
                cursor = conn.execute(
                    """UPDATE runs
                    SET job_state = 'INTERRUPTED',
                        outcome = NULL,
                        progress_json = %s,
                        finished_at = %s,
                        error_json = %s
                    WHERE workspace_id = %s AND id = %s AND job_state = 'RUNNING'""",
                    (
                        encoded(merged),
                        now,
                        encoded(INTERRUPTED_RUN_ERROR),
                        row["workspace_id"],
                        row["id"],
                    ),
                )
                if cursor.rowcount == 1:
                    interrupted_ids.append(row["id"])

            queued_rows = conn.execute(
                """SELECT workspace_id, id FROM runs
                WHERE job_state = 'QUEUED'
                ORDER BY created_at ASC, id ASC"""
            ).fetchall()
            queued_runs = [{"workspaceId": r["workspace_id"], "runId": r["id"]} for r in queued_rows]
            return {"interruptedRunIds": interrupted_ids, "queuedRuns": queued_runs}

        return self._run_write(_op)

    # ------------------------------------------------------------------
    # Report & Delivery Persistence (parity with ReportDeliveryMixin)
    # ------------------------------------------------------------------

    @staticmethod
    def _fetch_report_joined(
        conn: psycopg.Connection[dict[str, Any]],
        scope: str,
        report_id: str,
        *,
        include_html: bool,
        include_pdf: bool,
    ) -> dict[str, Any] | None:
        extra_cols = (", rep.html" if include_html else "") + (", rep.pdf_bytes" if include_pdf else "")
        return conn.execute(
            f"{_REPORT_META_SELECT.format(extra_cols=extra_cols)} WHERE rep.workspace_id = %s AND rep.id = %s",
            (scope, report_id),
        ).fetchone()

    @staticmethod
    def _fetch_delivery_joined(
        conn: psycopg.Connection[dict[str, Any]],
        scope: str,
        delivery_id: str,
    ) -> dict[str, Any] | None:
        return conn.execute(
            f"{_DELIVERY_SELECT} WHERE d.workspace_id = %s AND d.id = %s",
            (scope, delivery_id),
        ).fetchone()

    def create_report(
        self,
        scope: str,
        *,
        result_id: str | UUID,
        data: Mapping[str, Any],
        template_version: str = DEFAULT_REPORT_TEMPLATE_VERSION,
        data_state: str = "READY",
        html: str | None = None,
        html_state: str = "PENDING",
        pdf_bytes: bytes | bytearray | None = None,
        pdf_state: str = "PENDING",
        error: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        data_json, pdf_blob, error_json = validate_create_report_args(
            data=data,
            template_version=template_version,
            data_state=data_state,
            html=html,
            html_state=html_state,
            pdf_bytes=pdf_bytes,
            pdf_state=pdf_state,
            error=error,
        )
        result_id_str = _canon_uuid(result_id)
        now = datetime.now(UTC)

        def _op(conn: psycopg.Connection[dict[str, Any]]) -> dict[str, Any]:
            ws = conn.execute("SELECT id FROM workspaces WHERE id = %s FOR SHARE", (scope,)).fetchone()
            if ws is None:
                raise NotFound("RESULT_NOT_FOUND")
            res_row = conn.execute(
                """SELECT rr.id, rr.final_json, rr.finalized_at, r.job_state, r.outcome
                FROM run_results rr
                JOIN runs r ON (r.workspace_id, r.id) = (rr.workspace_id, rr.run_id)
                WHERE rr.workspace_id = %s AND rr.id = %s
                FOR UPDATE OF rr""",
                (scope, result_id_str),
            ).fetchone()
            if res_row is None:
                raise NotFound("RESULT_NOT_FOUND")
            if not (
                res_row["job_state"] == "COMPLETED"
                and res_row["outcome"] == "SOLVED"
                and res_row["final_json"] is not None
                and res_row["finalized_at"] is not None
            ):
                raise Conflict("RESULT_NOT_FINALIZED")

            report_id = str(uuid4())
            inserted = conn.execute(
                """INSERT INTO reports(
                    id, workspace_id, result_id, template_version,
                    data_state, html_state, pdf_state, error_json, created_at,
                    data_json, html, pdf_bytes
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (result_id, template_version) DO NOTHING
                RETURNING id""",
                (
                    report_id,
                    scope,
                    result_id_str,
                    template_version,
                    data_state,
                    html_state,
                    pdf_state,
                    error_json,
                    now,
                    data_json,
                    html,
                    pdf_blob,
                ),
            ).fetchone()
            if inserted is None:
                raise Conflict("REPORT_ALREADY_EXISTS")
            row = self._fetch_report_joined(conn, scope, report_id, include_html=False, include_pdf=False)
            assert row is not None
            return format_report_row(row, include_html=False, include_pdf=False)

        return self._run_write(_op)

    def update_report_artifact(
        self,
        scope: str,
        report_id: str | UUID,
        *,
        artifact: ArtifactKind,
        state: str,
        content: str | bytes | bytearray | Mapping[str, Any] | None = None,
        error: Mapping[str, Any] | None = None,
        expected_result_id: str | UUID | None = None,
        expected_states: Sequence[str] | None = None,
    ) -> dict[str, Any]:
        state_col, content_col, immutable_code, encoded_content = validate_update_report_artifact_args(
            artifact=artifact,
            state=state,
            content=content,
            error=error,
            expected_states=expected_states,
        )
        report_id_str = _canon_uuid(report_id)
        expected_res_str = _canon_uuid(expected_result_id) if expected_result_id is not None else None

        def _op(conn: psycopg.Connection[dict[str, Any]]) -> dict[str, Any]:
            existing = conn.execute(
                """SELECT result_id, data_state, html_state, pdf_state, error_json
                FROM reports WHERE workspace_id = %s AND id = %s FOR UPDATE""",
                (scope, report_id_str),
            ).fetchone()
            if existing is None:
                raise NotFound("REPORT_NOT_FOUND")
            if expected_res_str is not None and existing["result_id"] != expected_res_str:
                raise Conflict("REPORT_RESULT_MISMATCH")
            if existing[state_col] == "READY":
                raise Conflict(immutable_code)
            if expected_states is not None:
                if "READY" in expected_states:
                    raise Conflict(immutable_code)
                if existing[state_col] not in expected_states:
                    raise Conflict("REPORT_ARTIFACT_STATE_CONFLICT")
            if artifact in ("html", "pdf") and state in ("BUILDING", "READY") and existing["data_state"] != "READY":
                raise Conflict("REPORT_DATA_NOT_READY")

            err_map: dict[str, Any] = {}
            if existing["error_json"] is not None:
                parsed = json.loads(existing["error_json"])
                if isinstance(parsed, dict):
                    err_map = dict(parsed)
            if state == "FAILED":
                err_map[artifact] = dict(error) if error is not None else {"code": f"{artifact.upper()}_FAILED"}
            else:
                err_map.pop(artifact, None)
            next_error_json = encoded(err_map) if err_map else None

            where_extra = ""
            where_params: list[Any] = [scope, report_id_str]
            if expected_states is not None:
                where_extra = f" AND {state_col} = ANY(%s)"
                where_params.append(list(expected_states))

            if encoded_content is not None:
                cursor = conn.execute(
                    f"""UPDATE reports
                    SET {content_col} = %s, {state_col} = %s, error_json = %s
                    WHERE workspace_id = %s AND id = %s AND {state_col} != 'READY'{where_extra}""",
                    (encoded_content, state, next_error_json, *where_params),
                )
            else:
                cursor = conn.execute(
                    f"""UPDATE reports
                    SET {state_col} = %s, error_json = %s
                    WHERE workspace_id = %s AND id = %s AND {state_col} != 'READY'{where_extra}""",
                    (state, next_error_json, *where_params),
                )
            if cursor.rowcount != 1:
                raise Conflict("REPORT_ARTIFACT_STATE_CONFLICT" if expected_states is not None else immutable_code)

            row = self._fetch_report_joined(conn, scope, report_id_str, include_html=False, include_pdf=False)
            assert row is not None
            return format_report_row(row, include_html=False, include_pdf=False)

        return self._run_write(_op)

    def get_report(
        self,
        scope: str,
        report_id: str | UUID,
        *,
        include_html: bool = False,
        include_pdf: bool = False,
    ) -> dict[str, Any] | None:
        rid = _canon_uuid(report_id)

        def _op(conn: psycopg.Connection[dict[str, Any]]):
            row = self._fetch_report_joined(conn, scope, rid, include_html=include_html, include_pdf=include_pdf)
            return format_report_row(row, include_html=include_html, include_pdf=include_pdf) if row else None

        return self._run_read(_op)

    def get_report_html(self, scope: str, report_id: str | UUID) -> str | None:
        rid = _canon_uuid(report_id)

        def _op(conn: psycopg.Connection[dict[str, Any]]):
            row = conn.execute(
                "SELECT html, html_state FROM reports WHERE workspace_id = %s AND id = %s",
                (scope, rid),
            ).fetchone()
            if row is None:
                raise NotFound("REPORT_NOT_FOUND")
            return row["html"] if row["html_state"] == "READY" else None

        return self._run_read(_op)

    def get_report_pdf(self, scope: str, report_id: str | UUID) -> bytes | None:
        rid = _canon_uuid(report_id)

        def _op(conn: psycopg.Connection[dict[str, Any]]):
            row = conn.execute(
                "SELECT pdf_bytes, pdf_state FROM reports WHERE workspace_id = %s AND id = %s",
                (scope, rid),
            ).fetchone()
            if row is None:
                raise NotFound("REPORT_NOT_FOUND")
            if row["pdf_state"] == "READY" and row["pdf_bytes"] is not None:
                return bytes(row["pdf_bytes"])
            return None

        return self._run_read(_op)

    def list_reports_for_result(self, scope: str, result_id: str | UUID) -> list[dict[str, Any]]:
        res_id = _canon_uuid(result_id)

        def _op(conn: psycopg.Connection[dict[str, Any]]):
            rows = conn.execute(
                f"""{_REPORT_META_SELECT.format(extra_cols='')}
                WHERE rep.workspace_id = %s AND rep.result_id = %s
                ORDER BY rep.created_at ASC, rep.id ASC""",
                (scope, res_id),
            ).fetchall()
            return [format_report_row(row, include_html=False, include_pdf=False) for row in rows]

        return self._run_read(_op)

    def get_report_by_result(
        self,
        scope: str,
        result_id: str | UUID,
        *,
        template_version: str = DEFAULT_REPORT_TEMPLATE_VERSION,
        include_html: bool = False,
        include_pdf: bool = False,
    ) -> dict[str, Any] | None:
        res_id = _canon_uuid(result_id)
        extra_cols = (", rep.html" if include_html else "") + (", rep.pdf_bytes" if include_pdf else "")

        def _op(conn: psycopg.Connection[dict[str, Any]]):
            row = conn.execute(
                f"""{_REPORT_META_SELECT.format(extra_cols=extra_cols)}
                WHERE rep.workspace_id = %s AND rep.result_id = %s AND rep.template_version = %s""",
                (scope, res_id, template_version),
            ).fetchone()
            return format_report_row(row, include_html=include_html, include_pdf=include_pdf) if row else None

        return self._run_read(_op)

    def recover_reports_on_startup(self) -> dict[str, list[str]]:
        def _op(conn: psycopg.Connection[dict[str, Any]]) -> dict[str, list[str]]:
            html_ids = [
                row["id"]
                for row in conn.execute(
                    """SELECT id FROM reports WHERE html_state = 'BUILDING'
                    ORDER BY created_at ASC, id ASC FOR UPDATE SKIP LOCKED"""
                ).fetchall()
            ]
            if html_ids:
                conn.execute(
                    "UPDATE reports SET html_state = 'PENDING' WHERE id = ANY(%s) AND html_state = 'BUILDING'",
                    (html_ids,),
                )
            pdf_ids = [
                row["id"]
                for row in conn.execute(
                    """SELECT id FROM reports WHERE pdf_state = 'BUILDING'
                    ORDER BY created_at ASC, id ASC FOR UPDATE SKIP LOCKED"""
                ).fetchall()
            ]
            if pdf_ids:
                conn.execute(
                    "UPDATE reports SET pdf_state = 'PENDING' WHERE id = ANY(%s) AND pdf_state = 'BUILDING'",
                    (pdf_ids,),
                )
            return {"resetHtmlReportIds": html_ids, "resetPdfReportIds": pdf_ids}

        return self._run_write(_op)

    def lookup_delivery_idempotency(
        self,
        scope: str,
        *,
        report_id: str | UUID,
        recipient: str,
        key: str,
    ) -> dict[str, Any] | None:
        if not isinstance(key, str) or not key:
            raise ValueError("Idempotency key must be a non-empty string")
        recipient_clean = validate_recipient(recipient)
        report_id_str = _canon_uuid(report_id)
        request_hash = digest({"reportId": report_id_str, "recipient": recipient_clean})

        def _op(conn: psycopg.Connection[dict[str, Any]]) -> dict[str, Any] | None:
            replay = conn.execute(
                """SELECT request_hash, response_json FROM idempotency_requests
                WHERE workspace_id = %s AND operation = 'delivery_create' AND request_key = %s""",
                (scope, key),
            ).fetchone()
            if replay is None:
                return None
            if replay["request_hash"] != request_hash:
                raise Conflict("IDEMPOTENCY_CONFLICT")
            receipt = json.loads(replay["response_json"])
            row = self._fetch_delivery_joined(conn, scope, receipt["deliveryId"])
            if row is None:
                raise NotFound("DELIVERY_NOT_FOUND")
            return format_delivery_creation_receipt(row)

        return self._run_read(_op)

    def create_delivery(
        self,
        scope: str,
        *,
        report_id: str | UUID,
        recipient: str,
        key: str,
    ) -> dict[str, Any]:
        if not isinstance(key, str) or not key:
            raise ValueError("Idempotency key must be a non-empty string")
        recipient_clean = validate_recipient(recipient)
        report_id_str = _canon_uuid(report_id)
        request_hash = digest({"reportId": report_id_str, "recipient": recipient_clean})
        now = datetime.now(UTC)

        def _op(conn: psycopg.Connection[dict[str, Any]]) -> dict[str, Any]:
            ws = conn.execute("SELECT id FROM workspaces WHERE id = %s FOR NO KEY UPDATE", (scope,)).fetchone()
            if ws is None:
                raise NotFound("REPORT_NOT_FOUND")
            replay = conn.execute(
                """SELECT request_hash, response_json FROM idempotency_requests
                WHERE workspace_id = %s AND operation = 'delivery_create' AND request_key = %s
                FOR UPDATE""",
                (scope, key),
            ).fetchone()
            if replay is not None:
                if replay["request_hash"] != request_hash:
                    raise Conflict("IDEMPOTENCY_CONFLICT")
                receipt = json.loads(replay["response_json"])
                row = self._fetch_delivery_joined(conn, scope, receipt["deliveryId"])
                if row is None:
                    raise NotFound("DELIVERY_NOT_FOUND")
                return format_delivery_creation_receipt(row)

            rep_row = conn.execute(
                "SELECT id FROM reports WHERE workspace_id = %s AND id = %s",
                (scope, report_id_str),
            ).fetchone()
            if rep_row is None:
                raise NotFound("REPORT_NOT_FOUND")

            delivery_id = str(uuid4())
            try:
                with conn.transaction():
                    conn.execute(
                        """INSERT INTO deliveries(
                            id, workspace_id, report_id, recipient,
                            state, error_json, created_at, sent_at
                        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
                        (delivery_id, scope, report_id_str, recipient_clean, "QUEUED", None, now, None),
                    )
                    inserted_idem = conn.execute(
                        """INSERT INTO idempotency_requests(
                            workspace_id, operation, request_key, request_hash,
                            response_status, response_json, created_at
                        ) VALUES (%s, 'delivery_create', %s, %s, 202, %s, %s)
                        ON CONFLICT (workspace_id, operation, request_key) DO NOTHING
                        RETURNING request_key""",
                        (scope, key, request_hash, encoded({"deliveryId": delivery_id}), now),
                    ).fetchone()
                    if inserted_idem is None:
                        existing_idem = conn.execute(
                            """SELECT request_hash, response_json FROM idempotency_requests
                            WHERE workspace_id = %s AND operation = 'delivery_create' AND request_key = %s""",
                            (scope, key),
                        ).fetchone()
                        if existing_idem is None or existing_idem["request_hash"] != request_hash:
                            raise Conflict("IDEMPOTENCY_CONFLICT")
                        raise _IdempotencyReplay(existing_idem["response_json"])
            except _IdempotencyReplay as rep:
                receipt = json.loads(rep.response_json)
                replay_row = self._fetch_delivery_joined(conn, scope, receipt["deliveryId"])
                if replay_row is None:
                    raise NotFound("DELIVERY_NOT_FOUND")
                return format_delivery_creation_receipt(replay_row)

            row = self._fetch_delivery_joined(conn, scope, delivery_id)
            assert row is not None
            return format_delivery_creation_receipt(row)

        return self._run_write(_op)

    def transition_delivery_state(
        self,
        scope: str,
        delivery_id: str | UUID,
        *,
        expected_states: Sequence[str],
        new_state: str,
        error: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        validate_transition_delivery_args(
            expected_states=expected_states,
            new_state=new_state,
            error=error,
        )
        delivery_id_str = _canon_uuid(delivery_id)
        now = datetime.now(UTC)

        def _op(conn: psycopg.Connection[dict[str, Any]]) -> dict[str, Any]:
            existing = conn.execute(
                "SELECT state FROM deliveries WHERE workspace_id = %s AND id = %s FOR UPDATE",
                (scope, delivery_id_str),
            ).fetchone()
            if existing is None:
                raise NotFound("DELIVERY_NOT_FOUND")
            if any(s in _TERMINAL_DELIVERY_STATES for s in expected_states):
                raise Conflict("DELIVERY_STATE_CONFLICT")
            current = existing["state"]
            if (
                current in _TERMINAL_DELIVERY_STATES
                or current not in expected_states
                or (current, new_state) not in _ALLOWED_DELIVERY_TRANSITIONS
            ):
                raise Conflict("DELIVERY_STATE_CONFLICT")

            sent_at = now if new_state == "SENT" else None
            error_json = encoded(dict(error)) if error is not None else None
            cursor = conn.execute(
                """UPDATE deliveries
                SET state = %s, error_json = %s, sent_at = %s
                WHERE workspace_id = %s AND id = %s AND state = ANY(%s)""",
                (new_state, error_json, sent_at, scope, delivery_id_str, list(expected_states)),
            )
            if cursor.rowcount != 1:
                raise Conflict("DELIVERY_STATE_CONFLICT")
            row = self._fetch_delivery_joined(conn, scope, delivery_id_str)
            assert row is not None
            return format_delivery_row(row)

        return self._run_write(_op)

    def get_delivery(self, scope: str, delivery_id: str | UUID) -> dict[str, Any] | None:
        did = _canon_uuid(delivery_id)

        def _op(conn: psycopg.Connection[dict[str, Any]]):
            row = self._fetch_delivery_joined(conn, scope, did)
            return format_delivery_row(row) if row is not None else None

        return self._run_read(_op)

    def list_deliveries(self, scope: str, report_id: str | UUID) -> list[dict[str, Any]]:
        rid = _canon_uuid(report_id)

        def _op(conn: psycopg.Connection[dict[str, Any]]):
            rows = conn.execute(
                f"""{_DELIVERY_SELECT}
                WHERE d.workspace_id = %s AND d.report_id = %s
                ORDER BY d.created_at ASC, d.seq ASC, d.id ASC""",
                (scope, rid),
            ).fetchall()
            return [format_delivery_row(row) for row in rows]

        return self._run_read(_op)

    def recover_deliveries_on_startup(self) -> dict[str, list[str]]:
        unknown_err = encoded(DELIVERY_INTERRUPTED_UNKNOWN_ERROR)
        failed_err = encoded(DELIVERY_INTERRUPTED_BEFORE_SEND_ERROR)

        def _op(conn: psycopg.Connection[dict[str, Any]]) -> dict[str, list[str]]:
            unknown_ids = [
                row["id"]
                for row in conn.execute(
                    """SELECT id FROM deliveries WHERE state = 'SENDING'
                    ORDER BY created_at ASC, seq ASC, id ASC FOR UPDATE SKIP LOCKED"""
                ).fetchall()
            ]
            if unknown_ids:
                conn.execute(
                    "UPDATE deliveries SET state = 'UNKNOWN', error_json = %s WHERE id = ANY(%s) AND state = 'SENDING'",
                    (unknown_err, unknown_ids),
                )
            failed_ids = [
                row["id"]
                for row in conn.execute(
                    """SELECT id FROM deliveries WHERE state = 'QUEUED'
                    ORDER BY created_at ASC, seq ASC, id ASC FOR UPDATE SKIP LOCKED"""
                ).fetchall()
            ]
            if failed_ids:
                conn.execute(
                    "UPDATE deliveries SET state = 'FAILED', error_json = %s WHERE id = ANY(%s) AND state = 'QUEUED'",
                    (failed_err, failed_ids),
                )
            return {"unknownDeliveryIds": unknown_ids, "failedDeliveryIds": failed_ids}

        return self._run_write(_op)

    # ------------------------------------------------------------------
    # Account Hard Deletion & Authentication Contract Methods
    # ------------------------------------------------------------------

    def delete_account_workspace(self, user_id: str | UUID, workspace_id: str | UUID) -> list[str]:
        """Atomically hard-delete an ACCOUNT workspace and all dependent tables under FOR UPDATE lock."""
        uid = _canon_uuid(user_id)
        wid = _canon_uuid(workspace_id)
        if wid == LOCAL_WORKSPACE:
            raise Conflict("CANNOT_DELETE_LOCAL_WORKSPACE")

        def _op(conn: psycopg.Connection[dict[str, Any]]) -> list[str]:
            ws_row = conn.execute(
                "SELECT kind FROM workspaces WHERE id = %s FOR UPDATE",
                (wid,),
            ).fetchone()
            if ws_row is None or ws_row["kind"] != "ACCOUNT":
                raise NotFound("ACCOUNT_NOT_FOUND")
            user_row = conn.execute(
                "SELECT id FROM users WHERE id = %s AND workspace_id = %s FOR UPDATE",
                (uid, wid),
            ).fetchone()
            if user_row is None:
                raise NotFound("ACCOUNT_NOT_FOUND")

            conn.execute("DELETE FROM auth_sessions WHERE user_id = %s OR workspace_id = %s", (uid, wid))

            for table in ("deliveries", "reports", "run_results"):
                conn.execute(f"DELETE FROM {table} WHERE workspace_id = %s", (wid,))

            deleted_runs = conn.execute(
                "DELETE FROM runs WHERE workspace_id = %s RETURNING id, job_state",
                (wid,),
            ).fetchall()
            active_run_ids = [str(r["id"]) for r in deleted_runs if r["job_state"] == "RUNNING"]

            for table in (
                "monthly_leaves",
                "clinic_settings",
                "configuration_heads",
                "configuration_versions",
                "staff_registry",
                "idempotency_requests",
            ):
                conn.execute(f"DELETE FROM {table} WHERE workspace_id = %s", (wid,))

            conn.execute("DELETE FROM users WHERE id = %s AND workspace_id = %s", (uid, wid))
            conn.execute("DELETE FROM workspaces WHERE id = %s AND kind = 'ACCOUNT'", (wid,))
            return active_run_ids

        return self._run_write(_op)

    def upsert_google_user_and_create_session(
        self,
        *,
        google_sub: str,
        email: str,
        name: str | None,
        picture_url: str | None,
        token_hash: str,
        expires_at: str,
        revoke_token_hash: str | None = None,
    ) -> dict[str, Any]:
        now = datetime.now(UTC)
        expires_dt = datetime.fromisoformat(expires_at)
        session_id = str(uuid4())

        def _op(conn: psycopg.Connection[dict[str, Any]]) -> dict[str, Any]:
            user_id: str | None = None
            workspace_id: str | None = None
            for _ in range(3):
                # Strict lock order: peek workspace_id -> lock workspaces FOR SHARE -> lock users FOR UPDATE.
                peek = conn.execute(
                    "SELECT workspace_id FROM users WHERE google_sub = %s",
                    (google_sub,),
                ).fetchone()
                if peek is not None:
                    candidate_ws = peek["workspace_id"]
                    ws_locked = conn.execute(
                        "SELECT id FROM workspaces WHERE id = %s FOR SHARE",
                        (candidate_ws,),
                    ).fetchone()
                    if ws_locked is not None:
                        existing = conn.execute(
                            "SELECT id, workspace_id FROM users WHERE google_sub = %s AND workspace_id = %s FOR UPDATE",
                            (google_sub, candidate_ws),
                        ).fetchone()
                        if existing is not None:
                            user_id = existing["id"]
                            workspace_id = existing["workspace_id"]
                            conn.execute(
                                "UPDATE users SET email = %s, name = %s, picture_url = %s, updated_at = %s WHERE id = %s",
                                (email, name, picture_url, now, user_id),
                            )
                            break
                    continue

                new_user_id = str(uuid4())
                new_workspace_id = str(uuid4())
                conn.execute(
                    "INSERT INTO workspaces(id, kind, created_at) VALUES (%s, 'ACCOUNT', %s)",
                    (new_workspace_id, now),
                )
                inserted_user = conn.execute(
                    """INSERT INTO users(id, google_sub, email, name, picture_url, workspace_id, created_at, updated_at)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (google_sub) DO NOTHING
                    RETURNING id, workspace_id""",
                    (new_user_id, google_sub, email, name, picture_url, new_workspace_id, now, now),
                ).fetchone()
                if inserted_user is not None:
                    user_id = inserted_user["id"]
                    workspace_id = inserted_user["workspace_id"]
                    break
                # Lost concurrent race on first login: remove orphan workspace and retry in strict lock order.
                conn.execute("DELETE FROM workspaces WHERE id = %s AND kind = 'ACCOUNT'", (new_workspace_id,))

            if user_id is None or workspace_id is None:
                raise Conflict("ACCOUNT_STATE_CONFLICT")

            # Only touch auth_sessions AFTER workspaces and users locks are held.
            if revoke_token_hash:
                conn.execute(
                    "UPDATE auth_sessions SET revoked_at = %s WHERE token_hash = %s AND revoked_at IS NULL",
                    (now, revoke_token_hash),
                )
            conn.execute(
                """INSERT INTO auth_sessions(id, token_hash, user_id, workspace_id, created_at, expires_at, revoked_at)
                VALUES (%s, %s, %s, %s, %s, %s, NULL)""",
                (session_id, token_hash, user_id, workspace_id, now, expires_dt),
            )
            return {
                "sessionId": session_id,
                "userId": user_id,
                "workspaceId": workspace_id,
                "email": email,
                "name": name,
                "pictureUrl": picture_url,
            }

        return self._run_write(_op)

    def get_auth_session_by_hash(self, token_hash: str, *, now: str) -> dict[str, Any] | None:
        now_dt = datetime.fromisoformat(now)

        def _op(conn: psycopg.Connection[dict[str, Any]]) -> dict[str, Any] | None:
            row = conn.execute(
                """SELECT s.id AS session_id, s.user_id, s.workspace_id, s.expires_at,
                          u.email, u.name, u.picture_url
                FROM auth_sessions s
                JOIN users u ON u.id = s.user_id
                WHERE s.token_hash = %s AND s.revoked_at IS NULL AND s.expires_at > %s""",
                (token_hash, now_dt),
            ).fetchone()
            if row is None:
                return None
            return {
                "sessionId": row["session_id"],
                "userId": row["user_id"],
                "workspaceId": row["workspace_id"],
                "email": row["email"],
                "name": row["name"],
                "pictureUrl": row["picture_url"],
            }

        return self._run_read(_op)

    def revoke_auth_session(self, token_hash: str, *, now: str) -> bool:
        now_dt = datetime.fromisoformat(now)

        def _op(conn: psycopg.Connection[dict[str, Any]]) -> bool:
            cursor = conn.execute(
                "UPDATE auth_sessions SET revoked_at = %s WHERE token_hash = %s AND revoked_at IS NULL",
                (now_dt, token_hash),
            )
            return cursor.rowcount > 0

        return self._run_write(_op)

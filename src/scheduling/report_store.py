"""SQLite report, PDF artifact, and delivery intent persistence (T20-23 storage, D-API-05/06/07/09/10)."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from contextlib import AbstractContextManager
from datetime import UTC, datetime
import json
import sqlite3
from typing import TYPE_CHECKING, Any, Literal
from uuid import UUID, uuid4

from .reporting import DEFAULT_REPORT_TEMPLATE_VERSION
from .storage_common import Conflict, NotFound, canon_uuid, digest, encoded

VALID_ARTIFACT_STATES = frozenset({"PENDING", "BUILDING", "READY", "FAILED"})
VALID_DELIVERY_STATES = frozenset({"QUEUED", "SENDING", "SENT", "FAILED", "UNKNOWN"})
_TERMINAL_DELIVERY_STATES = frozenset({"SENT", "FAILED", "UNKNOWN"})
_ALLOWED_DELIVERY_TRANSITIONS = frozenset(
    {
        ("QUEUED", "SENDING"),
        ("QUEUED", "FAILED"),
        ("SENDING", "SENT"),
        ("SENDING", "FAILED"),
        ("SENDING", "UNKNOWN"),
    }
)
ArtifactKind = Literal["data", "html", "pdf"]
_ARTIFACT_SPECS: dict[ArtifactKind, tuple[str, str, str]] = {
    "data": ("data_state", "data_json", "REPORT_DATA_IMMUTABLE"),
    "html": ("html_state", "html", "REPORT_ARTIFACT_ALREADY_READY"),
    "pdf": ("pdf_state", "pdf_bytes", "REPORT_ARTIFACT_ALREADY_READY"),
}
_MAX_RECIPIENT_LENGTH = 320
_UNICODE_LINE_BREAKS = frozenset({"\x85", "\u2028", "\u2029"})

_REPORT_META_SELECT = """SELECT
    rep.id, rep.workspace_id, rep.result_id, rep.template_version,
    rep.data_json, rep.data_state, rep.html_state, rep.pdf_state,
    rep.html IS NOT NULL AS has_html,
    rep.pdf_bytes IS NOT NULL AS has_pdf,
    length(rep.pdf_bytes) AS pdf_size,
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


def _validate_recipient(recipient: str) -> str:
    if not isinstance(recipient, str):
        raise ValueError("recipient must be a string")
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F or ch in _UNICODE_LINE_BREAKS for ch in recipient):
        raise ValueError("recipient must not contain control or line-break characters")
    cleaned = recipient.strip()
    if not cleaned:
        raise ValueError("recipient must be non-empty")
    if len(cleaned) > _MAX_RECIPIENT_LENGTH:
        raise ValueError(f"recipient exceeds maximum length ({_MAX_RECIPIENT_LENGTH})")
    return cleaned


def _validate_initial_report_error(
    error: Mapping[str, Any] | None,
    *,
    states: Mapping[str, str],
) -> str | None:
    if error is None:
        return None
    if not isinstance(error, Mapping):
        raise ValueError("error must be a mapping or None")
    failed_artifacts = {k for k, st in states.items() if st == "FAILED"}
    if not failed_artifacts:
        raise ValueError("error can only be provided when at least one artifact state is FAILED")
    if not error or not set(error).issubset(failed_artifacts):
        raise ValueError("error keys must be a non-empty subset of FAILED artifact names ('data', 'html', 'pdf')")
    normalized: dict[str, Any] = {}
    for key, val in error.items():
        if not isinstance(val, Mapping):
            raise ValueError(f"error[{key!r}] must be a mapping")
        normalized[key] = dict(val)
    return encoded(normalized)


def _format_report_row(row: sqlite3.Row, *, include_html: bool, include_pdf: bool) -> dict[str, Any]:
    item: dict[str, Any] = {
        "reportId": row["id"],
        "resultId": row["result_id"],
        "runId": row["run_id"],
        "configurationId": row["configuration_id"],
        "month": row["month"],
        "templateVersion": row["template_version"],
        "data": json.loads(row["data_json"]),
        "dataState": row["data_state"],
        "htmlState": row["html_state"],
        "pdfState": row["pdf_state"],
        "hasHtml": bool(row["has_html"]),
        "hasPdf": bool(row["has_pdf"]),
        "pdfSize": int(row["pdf_size"]) if row["pdf_size"] is not None else None,
        "error": json.loads(row["error_json"]) if row["error_json"] is not None else None,
        "createdAt": row["created_at"],
    }
    if include_html:
        item["html"] = row["html"] if row["html_state"] == "READY" else None
    if include_pdf:
        raw_pdf = row["pdf_bytes"]
        item["pdfBytes"] = bytes(raw_pdf) if (row["pdf_state"] == "READY" and raw_pdf is not None) else None
    return item


def _format_delivery_row(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "deliveryId": row["id"],
        "reportId": row["report_id"],
        "resultId": row["result_id"],
        "runId": row["run_id"],
        "configurationId": row["configuration_id"],
        "month": row["month"],
        "recipient": row["recipient"],
        "state": row["state"],
        "error": json.loads(row["error_json"]) if row["error_json"] is not None else None,
        "createdAt": row["created_at"],
        "sentAt": row["sent_at"],
    }


def _format_delivery_creation_receipt(row: sqlite3.Row) -> dict[str, Any]:
    """Build canonical 202 creation response from immutable delivery columns."""
    return {
        "deliveryId": row["id"],
        "reportId": row["report_id"],
        "resultId": row["result_id"],
        "runId": row["run_id"],
        "configurationId": row["configuration_id"],
        "month": row["month"],
        "recipient": row["recipient"],
        "state": "QUEUED",
        "error": None,
        "createdAt": row["created_at"],
        "sentAt": None,
    }


class ReportDeliveryMixin:
    """Mixin adding versioned report, HTML/PDF artifact, and delivery intent persistence to Repository."""

    if TYPE_CHECKING:
        def connect(self) -> AbstractContextManager[sqlite3.Connection]: ...

    @staticmethod
    def _fetch_report_joined(
        db: sqlite3.Connection,
        scope: str,
        report_id: str,
        *,
        include_html: bool,
        include_pdf: bool,
    ) -> sqlite3.Row | None:
        extra_cols = (", rep.html" if include_html else "") + (", rep.pdf_bytes" if include_pdf else "")
        return db.execute(
            f"{_REPORT_META_SELECT.format(extra_cols=extra_cols)} WHERE rep.workspace_id=? AND rep.id=?",
            (scope, report_id),
        ).fetchone()

    @staticmethod
    def _fetch_delivery_joined(db: sqlite3.Connection, scope: str, delivery_id: str) -> sqlite3.Row | None:
        return db.execute(
            f"{_DELIVERY_SELECT} WHERE d.workspace_id=? AND d.id=?",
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
        if not isinstance(template_version, str) or not template_version.strip() or template_version != template_version.strip():
            raise ValueError("template_version must be a non-empty trimmed string")
        if not isinstance(data, Mapping):
            raise ValueError("data must be a mapping")
        for label, st in (("data_state", data_state), ("html_state", html_state), ("pdf_state", pdf_state)):
            if st not in VALID_ARTIFACT_STATES:
                raise ValueError(f"Invalid {label}: {st}")
        if data_state != "READY" and (html_state in ("BUILDING", "READY") or pdf_state in ("BUILDING", "READY")):
            raise ValueError("html/pdf cannot be BUILDING or READY before data_state is READY")

        if html_state == "READY":
            if not isinstance(html, str) or len(html) == 0:
                raise ValueError("non-empty html string is required when html_state is READY")
        elif html is not None:
            raise ValueError("html must be None unless html_state is READY")

        if pdf_state == "READY":
            if not isinstance(pdf_bytes, (bytes, bytearray)) or len(pdf_bytes) == 0:
                raise ValueError("non-empty pdf_bytes is required when pdf_state is READY")
        elif pdf_bytes is not None:
            raise ValueError("pdf_bytes must be None unless pdf_state is READY")

        error_json = _validate_initial_report_error(
            error, states={"data": data_state, "html": html_state, "pdf": pdf_state}
        )

        result_id_str = canon_uuid(result_id)
        data_json = encoded(dict(data))
        pdf_blob = bytes(pdf_bytes) if pdf_bytes is not None else None
        now = datetime.now(UTC).isoformat()

        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            res_row = db.execute(
                """SELECT rr.id, rr.final_json, rr.finalized_at, r.job_state, r.outcome
                FROM run_results rr
                JOIN runs r ON (r.workspace_id, r.id) = (rr.workspace_id, rr.run_id)
                WHERE rr.workspace_id=? AND rr.id=?""",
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

            dup = db.execute(
                "SELECT id FROM reports WHERE workspace_id=? AND result_id=? AND template_version=?",
                (scope, result_id_str, template_version),
            ).fetchone()
            if dup is not None:
                raise Conflict("REPORT_ALREADY_EXISTS")

            report_id = str(uuid4())
            db.execute(
                """INSERT INTO reports(
                    id, workspace_id, result_id, template_version,
                    data_state, html_state, pdf_state, error_json, created_at,
                    data_json, html, pdf_bytes
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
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
            )
            row = self._fetch_report_joined(db, scope, report_id, include_html=False, include_pdf=False)
            return _format_report_row(row, include_html=False, include_pdf=False)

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
        if artifact not in _ARTIFACT_SPECS:
            raise ValueError(f"Invalid artifact: {artifact}")
        if state not in VALID_ARTIFACT_STATES:
            raise ValueError(f"Invalid artifact state: {state}")
        if error is not None:
            if state != "FAILED":
                raise ValueError("error can only be provided when state is FAILED")
            if not isinstance(error, Mapping):
                raise ValueError("error must be a mapping or None")
        if expected_states is not None:
            if not expected_states or any(s not in VALID_ARTIFACT_STATES for s in expected_states):
                raise ValueError("expected_states must contain valid artifact states")

        encoded_content: Any = None
        if artifact == "html":
            if state == "READY":
                if not isinstance(content, str) or len(content) == 0:
                    raise ValueError("non-empty html content is required when state is READY")
                encoded_content = content
            elif content is not None:
                raise ValueError("html content must be None unless state is READY")
        elif artifact == "pdf":
            if state == "READY":
                if not isinstance(content, (bytes, bytearray)) or len(content) == 0:
                    raise ValueError("non-empty pdf content is required when state is READY")
                encoded_content = bytes(content)
            elif content is not None:
                raise ValueError("pdf content must be None unless state is READY")
        else:
            if state == "READY":
                if not isinstance(content, Mapping):
                    raise ValueError("data mapping content is required when state is READY")
                encoded_content = encoded(dict(content))
            elif content is not None:
                if not isinstance(content, Mapping):
                    raise ValueError("data content must be a mapping")
                encoded_content = encoded(dict(content))

        state_col, content_col, immutable_code = _ARTIFACT_SPECS[artifact]
        report_id_str = canon_uuid(report_id)
        expected_res_str = canon_uuid(expected_result_id) if expected_result_id is not None else None

        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute(
                """SELECT result_id, data_state, html_state, pdf_state, error_json
                FROM reports
                WHERE workspace_id=? AND id=?""",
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
                placeholders = ",".join("?" for _ in expected_states)
                where_extra = f" AND {state_col} IN ({placeholders})"
                where_params.extend(expected_states)

            if encoded_content is not None:
                cursor = db.execute(
                    f"""UPDATE reports
                    SET {content_col}=?, {state_col}=?, error_json=?
                    WHERE workspace_id=? AND id=? AND {state_col} != 'READY'{where_extra}""",
                    (encoded_content, state, next_error_json, *where_params),
                )
            else:
                cursor = db.execute(
                    f"""UPDATE reports
                    SET {state_col}=?, error_json=?
                    WHERE workspace_id=? AND id=? AND {state_col} != 'READY'{where_extra}""",
                    (state, next_error_json, *where_params),
                )
            if cursor.rowcount != 1:
                raise Conflict("REPORT_ARTIFACT_STATE_CONFLICT" if expected_states is not None else immutable_code)

            row = self._fetch_report_joined(db, scope, report_id_str, include_html=False, include_pdf=False)
            return _format_report_row(row, include_html=False, include_pdf=False)

    def get_report(
        self,
        scope: str,
        report_id: str | UUID,
        *,
        include_html: bool = False,
        include_pdf: bool = False,
    ) -> dict[str, Any] | None:
        with self.connect() as db:
            row = self._fetch_report_joined(
                db,
                scope,
                canon_uuid(report_id),
                include_html=include_html,
                include_pdf=include_pdf,
            )
        if row is None:
            return None
        return _format_report_row(row, include_html=include_html, include_pdf=include_pdf)

    def get_report_html(self, scope: str, report_id: str | UUID) -> str | None:
        with self.connect() as db:
            row = db.execute(
                "SELECT html, html_state FROM reports WHERE workspace_id=? AND id=?",
                (scope, canon_uuid(report_id)),
            ).fetchone()
        if row is None:
            raise NotFound("REPORT_NOT_FOUND")
        return row["html"] if row["html_state"] == "READY" else None

    def get_report_pdf(self, scope: str, report_id: str | UUID) -> bytes | None:
        with self.connect() as db:
            row = db.execute(
                "SELECT pdf_bytes, pdf_state FROM reports WHERE workspace_id=? AND id=?",
                (scope, canon_uuid(report_id)),
            ).fetchone()
        if row is None:
            raise NotFound("REPORT_NOT_FOUND")
        if row["pdf_state"] == "READY" and row["pdf_bytes"] is not None:
            return bytes(row["pdf_bytes"])
        return None

    def list_reports_for_result(self, scope: str, result_id: str | UUID) -> list[dict[str, Any]]:
        with self.connect() as db:
            rows = db.execute(
                f"""{_REPORT_META_SELECT.format(extra_cols='')}
                WHERE rep.workspace_id=? AND rep.result_id=?
                ORDER BY rep.created_at ASC, rep.id ASC""",
                (scope, canon_uuid(result_id)),
            ).fetchall()
        return [_format_report_row(row, include_html=False, include_pdf=False) for row in rows]

    def get_report_by_result(
        self,
        scope: str,
        result_id: str | UUID,
        *,
        template_version: str = DEFAULT_REPORT_TEMPLATE_VERSION,
        include_html: bool = False,
        include_pdf: bool = False,
    ) -> dict[str, Any] | None:
        extra_cols = (", rep.html" if include_html else "") + (", rep.pdf_bytes" if include_pdf else "")
        with self.connect() as db:
            row = db.execute(
                f"""{_REPORT_META_SELECT.format(extra_cols=extra_cols)}
                WHERE rep.workspace_id=? AND rep.result_id=? AND rep.template_version=?""",
                (scope, canon_uuid(result_id), template_version),
            ).fetchone()
        if row is None:
            return None
        return _format_report_row(row, include_html=include_html, include_pdf=include_pdf)

    def recover_reports_on_startup(self) -> dict[str, list[str]]:
        """Reset any interrupted BUILDING HTML/PDF artifacts to PENDING on startup without touching READY or FAILED."""
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            html_ids = [
                row["id"]
                for row in db.execute(
                    "SELECT id FROM reports WHERE html_state='BUILDING' ORDER BY created_at ASC, id ASC"
                ).fetchall()
            ]
            if html_ids:
                db.execute("UPDATE reports SET html_state='PENDING' WHERE html_state='BUILDING'")
            pdf_ids = [
                row["id"]
                for row in db.execute(
                    "SELECT id FROM reports WHERE pdf_state='BUILDING' ORDER BY created_at ASC, id ASC"
                ).fetchall()
            ]
            if pdf_ids:
                db.execute("UPDATE reports SET pdf_state='PENDING' WHERE pdf_state='BUILDING'")
        return {"resetHtmlReportIds": html_ids, "resetPdfReportIds": pdf_ids}

    def lookup_delivery_idempotency(
        self,
        scope: str,
        *,
        report_id: str | UUID,
        recipient: str,
        key: str,
    ) -> dict[str, Any] | None:
        """Return canonical 202 receipt if key was already recorded; raise IDEMPOTENCY_CONFLICT on payload mismatch."""
        if not isinstance(key, str) or not key:
            raise ValueError("Idempotency key must be a non-empty string")
        recipient_clean = _validate_recipient(recipient)
        report_id_str = canon_uuid(report_id)
        request_hash = digest({"reportId": report_id_str, "recipient": recipient_clean})
        with self.connect() as db:
            replay = db.execute(
                """SELECT request_hash, response_json FROM idempotency_requests
                WHERE workspace_id=? AND operation='delivery_create' AND request_key=?""",
                (scope, key),
            ).fetchone()
            if replay is None:
                return None
            if replay["request_hash"] != request_hash:
                raise Conflict("IDEMPOTENCY_CONFLICT")
            receipt = json.loads(replay["response_json"])
            row = self._fetch_delivery_joined(db, scope, receipt["deliveryId"])
            if row is None:
                raise NotFound("DELIVERY_NOT_FOUND")
            return _format_delivery_creation_receipt(row)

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
        recipient_clean = _validate_recipient(recipient)
        report_id_str = canon_uuid(report_id)
        request_hash = digest({"reportId": report_id_str, "recipient": recipient_clean})
        now = datetime.now(UTC).isoformat()

        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            replay = db.execute(
                """SELECT request_hash, response_json FROM idempotency_requests
                WHERE workspace_id=? AND operation='delivery_create' AND request_key=?""",
                (scope, key),
            ).fetchone()
            if replay is not None:
                if replay["request_hash"] != request_hash:
                    raise Conflict("IDEMPOTENCY_CONFLICT")
                receipt = json.loads(replay["response_json"])
                row = self._fetch_delivery_joined(db, scope, receipt["deliveryId"])
                if row is None:
                    raise NotFound("DELIVERY_NOT_FOUND")
                return _format_delivery_creation_receipt(row)

            rep_row = db.execute(
                "SELECT id FROM reports WHERE workspace_id=? AND id=?",
                (scope, report_id_str),
            ).fetchone()
            if rep_row is None:
                raise NotFound("REPORT_NOT_FOUND")

            delivery_id = str(uuid4())
            db.execute(
                """INSERT INTO deliveries(
                    id, workspace_id, report_id, recipient,
                    state, error_json, created_at, sent_at
                ) VALUES (?,?,?,?,?,?,?,?)""",
                (delivery_id, scope, report_id_str, recipient_clean, "QUEUED", None, now, None),
            )
            db.execute(
                "INSERT INTO idempotency_requests VALUES (?,'delivery_create',?,?,202,?,?)",
                (scope, key, request_hash, encoded({"deliveryId": delivery_id}), now),
            )
            row = self._fetch_delivery_joined(db, scope, delivery_id)
            return _format_delivery_creation_receipt(row)

    def transition_delivery_state(
        self,
        scope: str,
        delivery_id: str | UUID,
        *,
        expected_states: Sequence[str],
        new_state: str,
        error: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        if not expected_states or any(s not in VALID_DELIVERY_STATES for s in expected_states):
            raise ValueError("expected_states must contain valid delivery states")
        if new_state not in VALID_DELIVERY_STATES:
            raise ValueError(f"Invalid delivery state: {new_state}")
        if error is not None and not isinstance(error, Mapping):
            raise ValueError("error must be a mapping or None")
        if new_state in ("QUEUED", "SENDING", "SENT") and error is not None:
            raise ValueError(f"Delivery state {new_state} cannot carry an error")

        delivery_id_str = canon_uuid(delivery_id)
        now = datetime.now(UTC).isoformat()

        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute(
                "SELECT state FROM deliveries WHERE workspace_id=? AND id=?",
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
            placeholders = ",".join("?" for _ in expected_states)
            cursor = db.execute(
                f"""UPDATE deliveries
                SET state=?, error_json=?, sent_at=?
                WHERE workspace_id=? AND id=? AND state IN ({placeholders})""",
                (new_state, error_json, sent_at, scope, delivery_id_str, *expected_states),
            )
            if cursor.rowcount != 1:
                raise Conflict("DELIVERY_STATE_CONFLICT")
            row = self._fetch_delivery_joined(db, scope, delivery_id_str)
            return _format_delivery_row(row)

    def get_delivery(self, scope: str, delivery_id: str | UUID) -> dict[str, Any] | None:
        with self.connect() as db:
            row = self._fetch_delivery_joined(db, scope, canon_uuid(delivery_id))
        if row is None:
            return None
        return _format_delivery_row(row)

    def list_deliveries(self, scope: str, report_id: str | UUID) -> list[dict[str, Any]]:
        with self.connect() as db:
            rows = db.execute(
                f"""{_DELIVERY_SELECT}
                WHERE d.workspace_id=? AND d.report_id=?
                ORDER BY d.created_at ASC, d.rowid ASC""",
                (scope, canon_uuid(report_id)),
            ).fetchall()
        return [_format_delivery_row(row) for row in rows]

    def recover_deliveries_on_startup(self) -> dict[str, list[str]]:
        """Mark interrupted SENDING deliveries as UNKNOWN and stale QUEUED as FAILED; never auto-resend on restart."""
        unknown_err = encoded(
            {
                "code": "DELIVERY_INTERRUPTED_UNKNOWN",
                "message": "寄送途中服務中斷，無法確認郵件伺服器是否已接受此封信件，請先確認收件匣後再決定是否重新寄送",
            }
        )
        failed_err = encoded(
            {
                "code": "DELIVERY_INTERRUPTED_BEFORE_SEND",
                "message": "服務重啟時此筆寄送尚未送出，已取消自動補寄，請由管理者明確重新發起",
            }
        )
        with self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            unknown_ids = [
                row["id"]
                for row in db.execute(
                    "SELECT id FROM deliveries WHERE state='SENDING' ORDER BY created_at ASC, id ASC"
                ).fetchall()
            ]
            if unknown_ids:
                db.execute(
                    "UPDATE deliveries SET state='UNKNOWN', error_json=? WHERE state='SENDING'",
                    (unknown_err,),
                )
            failed_ids = [
                row["id"]
                for row in db.execute(
                    "SELECT id FROM deliveries WHERE state='QUEUED' ORDER BY created_at ASC, id ASC"
                ).fetchall()
            ]
            if failed_ids:
                db.execute(
                    "UPDATE deliveries SET state='FAILED', error_json=? WHERE state='QUEUED'",
                    (failed_err,),
                )
        return {"unknownDeliveryIds": unknown_ids, "failedDeliveryIds": failed_ids}

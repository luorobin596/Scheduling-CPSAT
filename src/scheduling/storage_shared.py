"""Dialect-independent storage contract logic shared by SQLite Repository and PostgresRepository."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
import json
from typing import Any, Literal
from uuid import UUID

from .reporting import DEFAULT_REPORT_TEMPLATE_VERSION
from .snapshots import VALID_JOB_STATES, VALID_OUTCOMES, missing_request_staff_ids
from .storage_common import Conflict, NotFound, canon_uuid, digest, encoded

LOCAL_WORKSPACE = str(UUID("d82717a7-af7c-456d-92d3-105747a54145"))
ACTIVE_RUN_STATES = ("QUEUED", "RUNNING")
TERMINAL_RUN_STATES = frozenset({"COMPLETED", "FAILED", "INTERRUPTED"})

VALID_ARTIFACT_STATES = frozenset({"PENDING", "BUILDING", "READY", "FAILED"})
VALID_DELIVERY_STATES = frozenset({"QUEUED", "SENDING", "SENT", "FAILED", "UNKNOWN"})
TERMINAL_DELIVERY_STATES = frozenset({"SENT", "FAILED", "UNKNOWN"})
ALLOWED_DELIVERY_TRANSITIONS = frozenset(
    {
        ("QUEUED", "SENDING"),
        ("QUEUED", "FAILED"),
        ("SENDING", "SENT"),
        ("SENDING", "FAILED"),
        ("SENDING", "UNKNOWN"),
    }
)
ArtifactKind = Literal["data", "html", "pdf"]
ARTIFACT_SPECS: dict[ArtifactKind, tuple[str, str, str]] = {
    "data": ("data_state", "data_json", "REPORT_DATA_IMMUTABLE"),
    "html": ("html_state", "html", "REPORT_ARTIFACT_ALREADY_READY"),
    "pdf": ("pdf_state", "pdf_bytes", "REPORT_ARTIFACT_ALREADY_READY"),
}
MAX_RECIPIENT_LENGTH = 320
_UNICODE_LINE_BREAKS = frozenset({"\x85", "\u2028", "\u2029"})

INTERRUPTED_RUN_ERROR: dict[str, Any] = {
    "code": "RUN_INTERRUPTED",
    "message": "服務重啟，排班工作已中斷",
    "details": [],
}
DELIVERY_INTERRUPTED_UNKNOWN_ERROR: dict[str, Any] = {
    "code": "DELIVERY_INTERRUPTED_UNKNOWN",
    "message": "寄送途中服務中斷，無法確認郵件伺服器是否已接受此封信件，請先確認收件匣後再決定是否重新寄送",
}
DELIVERY_INTERRUPTED_BEFORE_SEND_ERROR: dict[str, Any] = {
    "code": "DELIVERY_INTERRUPTED_BEFORE_SEND",
    "message": "服務重啟時此筆寄送尚未送出，已取消自動補寄，請由管理者明確重新發起",
}

__all__ = [
    "ACTIVE_RUN_STATES",
    "ALLOWED_DELIVERY_TRANSITIONS",
    "ARTIFACT_SPECS",
    "ArtifactKind",
    "Conflict",
    "DEFAULT_REPORT_TEMPLATE_VERSION",
    "DELIVERY_INTERRUPTED_BEFORE_SEND_ERROR",
    "DELIVERY_INTERRUPTED_UNKNOWN_ERROR",
    "INTERRUPTED_RUN_ERROR",
    "LOCAL_WORKSPACE",
    "MAX_RECIPIENT_LENGTH",
    "NotFound",
    "TERMINAL_DELIVERY_STATES",
    "TERMINAL_RUN_STATES",
    "VALID_ARTIFACT_STATES",
    "VALID_DELIVERY_STATES",
    "canon_uuid",
    "digest",
    "encoded",
    "format_clinic_settings_row",
    "format_configuration_version_row",
    "format_delivery_creation_receipt",
    "format_delivery_row",
    "format_iso_utc",
    "format_monthly_leave_row",
    "format_report_row",
    "format_run_creation_receipt",
    "format_run_row",
    "is_published_run",
    "merge_progress",
    "normal_core",
    "validate_create_report_args",
    "validate_initial_report_error",
    "validate_list_runs_args",
    "validate_missing_requests",
    "validate_recipient",
    "validate_run_creation_args",
    "validate_transition_delivery_args",
    "validate_transition_run_state_args",
    "validate_update_report_artifact_args",
]


def format_iso_utc(value: Any) -> str | None:
    """Normalize SQLite TEXT timestamps and PostgreSQL TIMESTAMPTZ datetimes to identical UTC ISO-8601 strings."""
    if value is None:
        return None
    if isinstance(value, datetime):
        dt = value if value.tzinfo is not None else value.replace(tzinfo=UTC)
        return dt.astimezone(UTC).isoformat()
    text = str(value)
    candidate = text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text
    try:
        parsed = datetime.fromisoformat(candidate)
    except ValueError:
        return text
    dt = parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)
    return dt.astimezone(UTC).isoformat()


def normal_core(payload: Mapping[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in payload.items() if k != "solverInfo"}


def is_published_run(run_row: Mapping[str, Any], *, has_final: bool) -> bool:
    return (
        run_row["job_state"] == "COMPLETED"
        and run_row["outcome"] == "SOLVED"
        and has_final
        and run_row["finalized_at"] is not None
    )


def format_configuration_version_row(row: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "configurationId": row["id"],
        "month": row["month"],
        "schemaVersion": row["schema_version"],
        "policyVersion": row["policy_version"],
        "contentHash": row["content_hash"],
        "createdAt": format_iso_utc(row["created_at"]),
        **json.loads(row["content_json"]),
    }


def format_clinic_settings_row(row: Mapping[str, Any]) -> dict[str, Any]:
    payload = json.loads(row["content_json"])
    return {
        "exists": True,
        "schemaVersion": row["schema_version"],
        "policyVersion": row["policy_version"],
        "clinicSettings": payload["clinicSettings"],
        "effectivePolicy": payload["effectivePolicy"],
        "contentHash": row["content_hash"],
        "updatedAt": format_iso_utc(row["updated_at"]),
    }


def format_monthly_leave_row(month: str, row: Mapping[str, Any] | None) -> dict[str, Any]:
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
        "updatedAt": format_iso_utc(row["updated_at"]),
    }


def format_run_row(row: Mapping[str, Any], *, include_snapshots: bool) -> dict[str, Any]:
    if include_snapshots:
        has_normal = row["normal_json"] is not None
        has_final_blob = row["final_json"] is not None
    else:
        has_normal = bool(row["has_normal"])
        has_final_blob = bool(row["has_final"])
    has_final = is_published_run(row, has_final=has_final_blob)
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
        "createdAt": format_iso_utc(row["created_at"]),
        "startedAt": format_iso_utc(row["started_at"]),
        "finishedAt": format_iso_utc(row["finished_at"]),
        "error": json.loads(row["error_json"]) if row["error_json"] is not None else None,
        "resultId": row["result_id"],
        "hasNormalCheckpoint": has_normal,
        "hasFinalSolution": has_final,
        "normalHash": row["normal_hash"],
        "finalHash": row["final_hash"] if has_final else None,
        "finalizedAt": format_iso_utc(row["finalized_at"]) if has_final else None,
    }
    if include_snapshots:
        item["inputSnapshot"] = json.loads(row["input_json"])
        item["normalSnapshot"] = json.loads(row["normal_json"]) if has_normal else None
        item["finalSnapshot"] = json.loads(row["final_json"]) if has_final else None
        item["validation"] = json.loads(row["validation_json"]) if row["validation_json"] is not None else None
    return item


def format_run_creation_receipt(run_row: Mapping[str, Any]) -> dict[str, Any]:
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
        "createdAt": format_iso_utc(run_row["created_at"]),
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


def merge_progress(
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


def validate_run_creation_args(
    *,
    key: str,
    seed: int,
    budget_ms: int,
    accept_missing_requests: bool,
    confirmed_missing_staff_ids: Sequence[str | UUID],
) -> tuple[str, ...]:
    if not isinstance(key, str) or not key:
        raise ValueError("Idempotency key must be a non-empty string")
    if isinstance(seed, bool) or not isinstance(seed, int):
        raise ValueError("seed must be an integer")
    if isinstance(budget_ms, bool) or not isinstance(budget_ms, int) or budget_ms <= 0:
        raise ValueError("budget_ms must be a positive integer")
    if not isinstance(accept_missing_requests, bool):
        raise ValueError("accept_missing_requests must be a boolean")
    return tuple(sorted({str(UUID(str(sid))) for sid in confirmed_missing_staff_ids}))


def validate_missing_requests(
    configuration: Mapping[str, Any],
    *,
    month: str,
    accept_missing_requests: bool,
    confirmed_sorted: tuple[str, ...],
) -> tuple[str, ...]:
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
    return actual_missing


def validate_transition_run_state_args(
    *,
    expected_states: Sequence[str],
    new_state: str,
    outcome: str | None,
) -> None:
    if not expected_states or any(s not in VALID_JOB_STATES for s in expected_states):
        raise ValueError("expected_states must contain valid job states")
    if new_state not in VALID_JOB_STATES:
        raise ValueError(f"Invalid job state: {new_state}")
    if outcome is not None and outcome not in VALID_OUTCOMES:
        raise ValueError(f"Invalid outcome: {outcome}")
    if outcome == "SOLVED":
        raise Conflict("USE_PUBLISH_FINAL_RESULT")
    if new_state in ACTIVE_RUN_STATES and outcome is not None:
        raise ValueError("Active run cannot have a terminal outcome")
    if new_state == "COMPLETED" and outcome is None:
        raise ValueError("COMPLETED run requires an outcome")
    if any(s in TERMINAL_RUN_STATES for s in expected_states):
        raise Conflict("RUN_STATE_CONFLICT")


def validate_list_runs_args(*, page: int, page_size: int) -> None:
    if isinstance(page, bool) or not isinstance(page, int) or page < 1:
        raise ValueError("page must be an integer >= 1")
    if isinstance(page_size, bool) or not isinstance(page_size, int) or not (1 <= page_size <= 100):
        raise ValueError("page_size must be an integer between 1 and 100")


def validate_recipient(recipient: str) -> str:
    if not isinstance(recipient, str):
        raise ValueError("recipient must be a string")
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F or ch in _UNICODE_LINE_BREAKS for ch in recipient):
        raise ValueError("recipient must not contain control or line-break characters")
    cleaned = recipient.strip()
    if not cleaned:
        raise ValueError("recipient must be non-empty")
    if len(cleaned) > MAX_RECIPIENT_LENGTH:
        raise ValueError(f"recipient exceeds maximum length ({MAX_RECIPIENT_LENGTH})")
    return cleaned


def validate_initial_report_error(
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


def validate_create_report_args(
    *,
    data: Mapping[str, Any],
    template_version: str,
    data_state: str,
    html: str | None,
    html_state: str,
    pdf_bytes: bytes | bytearray | None,
    pdf_state: str,
    error: Mapping[str, Any] | None,
) -> tuple[str, bytes | None, str | None]:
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

    error_json = validate_initial_report_error(
        error, states={"data": data_state, "html": html_state, "pdf": pdf_state}
    )
    data_json = encoded(dict(data))
    pdf_blob = bytes(pdf_bytes) if pdf_bytes is not None else None
    return data_json, pdf_blob, error_json


def validate_update_report_artifact_args(
    *,
    artifact: ArtifactKind,
    state: str,
    content: str | bytes | bytearray | Mapping[str, Any] | None,
    error: Mapping[str, Any] | None,
    expected_states: Sequence[str] | None,
) -> tuple[str, str, str, Any]:
    if artifact not in ARTIFACT_SPECS:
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

    state_col, content_col, immutable_code = ARTIFACT_SPECS[artifact]
    return state_col, content_col, immutable_code, encoded_content


def validate_transition_delivery_args(
    *,
    expected_states: Sequence[str],
    new_state: str,
    error: Mapping[str, Any] | None,
) -> None:
    if not expected_states or any(s not in VALID_DELIVERY_STATES for s in expected_states):
        raise ValueError("expected_states must contain valid delivery states")
    if new_state not in VALID_DELIVERY_STATES:
        raise ValueError(f"Invalid delivery state: {new_state}")
    if error is not None and not isinstance(error, Mapping):
        raise ValueError("error must be a mapping or None")
    if new_state in ("QUEUED", "SENDING", "SENT") and error is not None:
        raise ValueError(f"Delivery state {new_state} cannot carry an error")


def format_report_row(row: Mapping[str, Any], *, include_html: bool, include_pdf: bool) -> dict[str, Any]:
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
        "createdAt": format_iso_utc(row["created_at"]),
    }
    if include_html:
        item["html"] = row["html"] if row["html_state"] == "READY" else None
    if include_pdf:
        raw_pdf = row["pdf_bytes"]
        item["pdfBytes"] = bytes(raw_pdf) if (row["pdf_state"] == "READY" and raw_pdf is not None) else None
    return item


def format_delivery_row(row: Mapping[str, Any]) -> dict[str, Any]:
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
        "createdAt": format_iso_utc(row["created_at"]),
        "sentAt": format_iso_utc(row["sent_at"]),
    }


def format_delivery_creation_receipt(row: Mapping[str, Any]) -> dict[str, Any]:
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
        "createdAt": format_iso_utc(row["created_at"]),
        "sentAt": None,
    }

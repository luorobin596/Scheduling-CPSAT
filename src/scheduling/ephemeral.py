"""In-memory ephemeral run and report store for unauthenticated guest sessions.

Guarantees zero SQLite writes for unauthenticated guests while reusing the exact
same CP-SAT worker execution, independent snapshot verifier, and frozen HTML
report rendering pipeline as authenticated workspaces.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import UTC, datetime
import os
import threading
from time import monotonic
from typing import Any
from uuid import UUID, uuid4

from .calendar import expand
from .contracts import Configuration
from .domain import FinalSnapshot, NormalSnapshot
from .policy import POLICY_VERSION, effective_policy
from .storage_shared import DEFAULT_REPORT_TEMPLATE_VERSION, VALID_ARTIFACT_STATES
from .rest import MonthInput
from .snapshots import (
    SnapshotValidationError,
    VALID_JOB_STATES,
    VALID_OUTCOMES,
    build_input_snapshot,
    missing_request_staff_ids,
    serialize_final_snapshot,
    serialize_normal_snapshot,
    verify_final_snapshot,
    verify_protection,
    verify_normal_snapshot,
)
from .storage_common import Conflict, NotFound, canon_uuid, digest

_ACTIVE_RUN_STATES = ("QUEUED", "RUNNING")
_TERMINAL_RUN_STATES = frozenset({"COMPLETED", "FAILED", "INTERRUPTED"})
DEFAULT_GUEST_TTL_SECONDS = 1800
DEFAULT_MAX_GUEST_SESSIONS = 64
DEFAULT_GUEST_QUEUE_HEARTBEAT_SECONDS = 30.0
DEFAULT_GUEST_QUEUE_MAX_WAIT_SECONDS = 300.0


def _normal_core(payload: Mapping[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in payload.items() if k != "solverInfo"}


def _assign_ephemeral_employee_numbers(staff: list[dict[str, Any]]) -> None:
    used = {p["employeeNumber"] for p in staff if p.get("employeeNumber") is not None}
    next_no = 1
    for person in staff:
        if person.get("employeeNumber") is None:
            while next_no in used:
                next_no += 1
            person["employeeNumber"] = next_no
            used.add(next_no)
            next_no += 1


@dataclass
class _GuestSessionBucket:
    session_id: str
    last_accessed: float
    runs: dict[str, dict[str, Any]] = field(default_factory=dict)
    reports: dict[str, dict[str, Any]] = field(default_factory=dict)
    reports_by_result: dict[tuple[str, str], str] = field(default_factory=dict)
    idempotency: dict[tuple[str, str], tuple[str, str]] = field(default_factory=dict)
    queue_meta: dict[str, dict[str, Any]] = field(default_factory=dict)
    expired_queued_runs: dict[str, float] = field(default_factory=dict)

    def has_active_run(self) -> bool:
        return any(r["jobState"] in _ACTIVE_RUN_STATES for r in self.runs.values())


class EphemeralGuestStore:
    """Thread-safe RAM-only store for guest runs and reports, isolated per browser tab session."""

    def __init__(
        self,
        *,
        ttl_seconds: float | None = None,
        max_sessions: int = DEFAULT_MAX_GUEST_SESSIONS,
        queue_heartbeat_seconds: float = DEFAULT_GUEST_QUEUE_HEARTBEAT_SECONDS,
        queue_max_wait_seconds: float = DEFAULT_GUEST_QUEUE_MAX_WAIT_SECONDS,
        clock=monotonic,
    ) -> None:
        if ttl_seconds is None:
            raw = os.environ.get("GUEST_SESSION_TTL_SECONDS", "").strip()
            ttl_seconds = float(raw) if raw and float(raw) > 0 else float(DEFAULT_GUEST_TTL_SECONDS)
        self.ttl_seconds = float(ttl_seconds)
        self.max_sessions = max(1, int(max_sessions))
        self.queue_heartbeat_seconds = max(0.01, float(queue_heartbeat_seconds))
        self.queue_max_wait_seconds = max(0.01, float(queue_max_wait_seconds))
        self._clock = clock
        self._lock = threading.RLock()
        self._sessions: dict[str, _GuestSessionBucket] = {}

    def _prune_stale_queued_locked(self) -> list[str]:
        now = self._clock()
        evicted: list[str] = []
        for bucket in self._sessions.values():
            stale_ids = [
                run_id
                for run_id, run in bucket.runs.items()
                if run["jobState"] == "QUEUED"
                and (meta := bucket.queue_meta.get(run_id)) is not None
                and (
                    (now - float(meta["last_polled_at"])) > self.queue_heartbeat_seconds
                    or (now - float(meta["enqueued_at"])) > self.queue_max_wait_seconds
                )
            ]
            for run_id in stale_ids:
                bucket.runs.pop(run_id, None)
                bucket.queue_meta.pop(run_id, None)
                bucket.expired_queued_runs[run_id] = now
                stale_idem_keys = [k for k, (_h, rid) in bucket.idempotency.items() if rid == run_id]
                for idem_key in stale_idem_keys:
                    bucket.idempotency.pop(idem_key, None)
                evicted.append(run_id)
        return evicted

    def _count_queued_locked(self) -> int:
        return sum(
            1
            for bucket in self._sessions.values()
            for run in bucket.runs.values()
            if run["jobState"] == "QUEUED"
        )

    def _prune_locked(self) -> list[str]:
        self._prune_stale_queued_locked()
        now = self._clock()
        expired_ids = [
            sid
            for sid, bucket in self._sessions.items()
            if (now - bucket.last_accessed) >= self.ttl_seconds and not bucket.has_active_run()
        ]
        for sid in expired_ids:
            del self._sessions[sid]
        return expired_ids

    def _evict_if_full_locked(self, exclude_sid: str) -> None:
        self._prune_locked()
        while len(self._sessions) >= self.max_sessions:
            candidates = [
                (bucket.last_accessed, sid)
                for sid, bucket in self._sessions.items()
                if sid != exclude_sid and not bucket.has_active_run()
            ]
            if not candidates:
                break
            candidates.sort()
            del self._sessions[candidates[0][1]]

    def _get_or_create_bucket_locked(self, session_id: str) -> _GuestSessionBucket:
        sid = canon_uuid(session_id)
        self._prune_locked()
        bucket = self._sessions.get(sid)
        if bucket is None:
            self._evict_if_full_locked(sid)
            bucket = _GuestSessionBucket(session_id=sid, last_accessed=self._clock())
            self._sessions[sid] = bucket
        else:
            bucket.last_accessed = self._clock()
        return bucket

    def _get_bucket_locked(self, session_id: str) -> _GuestSessionBucket | None:
        try:
            sid = canon_uuid(session_id)
        except ValueError:
            return None
        self._prune_locked()
        bucket = self._sessions.get(sid)
        if bucket is not None:
            bucket.last_accessed = self._clock()
        return bucket

    def clear_session(self, session_id: str) -> set[str]:
        """Immediately purge a guest session from RAM. Returns any active run IDs to cancel."""
        try:
            sid = canon_uuid(session_id)
        except ValueError:
            return set()
        with self._lock:
            bucket = self._sessions.pop(sid, None)
            if bucket is None:
                return set()
            return {
                run_id
                for run_id, run in bucket.runs.items()
                if run["jobState"] in _ACTIVE_RUN_STATES
            }

    def prune_expired(self) -> int:
        with self._lock:
            return len(self._prune_locked())

    def session_count(self) -> int:
        with self._lock:
            self._prune_locked()
            return len(self._sessions)

    def has_run_idempotency(self, scope: str, operation: str, key: str) -> bool:
        try:
            sid = canon_uuid(scope)
        except ValueError:
            return False
        with self._lock:
            self._prune_locked()
            bucket = self._sessions.get(sid)
            if bucket is None:
                return False
            return (operation, key) in bucket.idempotency

    def count_queued_runs(self) -> int:
        with self._lock:
            self._prune_locked()
            return self._count_queued_locked()

    def get_queued_position(self, scope: str, run_id: str | UUID) -> int | None:
        """Return 0-indexed FIFO position among live non-expired QUEUED guest runs, or None if not QUEUED."""
        try:
            sid = canon_uuid(scope)
            rid = canon_uuid(run_id)
        except ValueError:
            return None
        with self._lock:
            self._prune_locked()
            candidates: list[tuple[str, str, str]] = []
            for bucket_sid, bucket in self._sessions.items():
                for r_id, run in bucket.runs.items():
                    if run["jobState"] == "QUEUED":
                        candidates.append((run["createdAt"], r_id, bucket_sid))
            candidates.sort(key=lambda item: (item[0], item[1]))
            for idx, (_ts, r_id, bucket_sid) in enumerate(candidates):
                if bucket_sid == sid and r_id == rid:
                    return idx
            return None

    def was_queued_run_expired(self, scope: str, run_id: str | UUID) -> bool:
        try:
            sid = canon_uuid(scope)
            rid = canon_uuid(run_id)
        except ValueError:
            return False
        with self._lock:
            self._prune_locked()
            bucket = self._sessions.get(sid)
            if bucket is None:
                return False
            return rid in bucket.expired_queued_runs

    # ------------------------------------------------------------------
    # Guest run creation & lifecycle (matching Repository store contract)
    # ------------------------------------------------------------------

    def create_guest_run(
        self,
        session_id: str,
        *,
        configuration_model: Configuration,
        key: str,
        seed: int = 0,
        budget_ms: int = 60_000,
        accept_missing_requests: bool = False,
        confirmed_missing_staff_ids: Sequence[str | UUID] = (),
        client_ip: str | None = None,
        max_queued: int | None = None,
        replay_tracker: list[bool] | None = None,
    ) -> dict[str, Any]:
        if not isinstance(key, str) or not key:
            raise ValueError("Idempotency key must be a non-empty string")
        if isinstance(seed, bool) or not isinstance(seed, int):
            raise ValueError("seed must be an integer")
        if isinstance(budget_ms, bool) or not isinstance(budget_ms, int) or budget_ms <= 0:
            raise ValueError("budget_ms must be a positive integer")
        if not isinstance(accept_missing_requests, bool):
            raise ValueError("accept_missing_requests must be a boolean")

        expand(configuration_model)
        configuration = configuration_model.model_dump(mode="json", by_alias=True)
        _assign_ephemeral_employee_numbers(configuration["staff"])
        policy = effective_policy(configuration)
        month = configuration["period"]["month"]
        mode = configuration["mode"]
        if mode != "COMFORT":
            raise ValueError("MODE_NOT_AVAILABLE")

        confirmed_sorted = tuple(sorted({str(UUID(str(sid))) for sid in confirmed_missing_staff_ids}))
        request_hash = digest(
            {
                "configuration": configuration,
                "seed": seed,
                "budgetMs": budget_ms,
                "acceptMissingRequests": accept_missing_requests,
                "confirmedMissingStaffIds": list(confirmed_sorted),
            }
        )
        normalized_ip = (client_ip or "").strip()

        with self._lock:
            bucket = self._get_or_create_bucket_locked(session_id)
            replay = bucket.idempotency.get(("guest_run_create", key))
            if replay is not None:
                prev_hash, prev_run_id = replay
                if prev_hash != request_hash:
                    raise Conflict("IDEMPOTENCY_CONFLICT")
                existing_run = bucket.runs.get(prev_run_id)
                if existing_run is None:
                    raise NotFound("RUN_NOT_FOUND")
                if replay_tracker is not None:
                    replay_tracker.append(True)
                return deepcopy(existing_run)

            if bucket.has_active_run():
                raise Conflict("GUEST_CONCURRENT_RUN_LIMIT")

            if normalized_ip:
                for other_bucket in self._sessions.values():
                    for other_rid, other_run in other_bucket.runs.items():
                        if other_run["jobState"] in _ACTIVE_RUN_STATES:
                            meta = other_bucket.queue_meta.get(other_rid)
                            if meta is not None and meta.get("client_ip") == normalized_ip:
                                raise Conflict("GUEST_CONCURRENT_RUN_LIMIT", details={"scope": "ip"})

            if max_queued is not None and self._count_queued_locked() >= max_queued:
                raise Conflict("SERVICE_BUSY")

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
                schema_version=1,
                policy_version=POLICY_VERSION,
                seed=seed,
                budget_ms=budget_ms,
                accept_missing_requests=accept_missing_requests,
                confirmed_missing_staff_ids=confirmed_sorted,
                missing_staff_ids=actual_missing,
            )
            now = datetime.now(UTC).isoformat()
            now_mono = self._clock()
            run_id = str(uuid4())
            run_record: dict[str, Any] = {
                "runId": run_id,
                "configurationId": None,
                "month": month,
                "mode": mode,
                "seed": seed,
                "budgetMs": budget_ms,
                "jobState": "QUEUED",
                "outcome": None,
                "progress": {"phase": "QUEUED", "provenPrefix": 0, "stopReason": None},
                "inputHash": digest(input_snapshot),
                "createdAt": now,
                "startedAt": None,
                "finishedAt": None,
                "error": None,
                "resultId": None,
                "hasNormalCheckpoint": False,
                "hasFinalSolution": False,
                "normalHash": None,
                "finalHash": None,
                "finalizedAt": None,
                "inputSnapshot": input_snapshot,
                "normalSnapshot": None,
                "finalSnapshot": None,
                "validation": None,
            }
            bucket.runs[run_id] = run_record
            bucket.queue_meta[run_id] = {
                "enqueued_at": now_mono,
                "last_polled_at": now_mono,
                "client_ip": normalized_ip,
            }
            bucket.idempotency[("guest_run_create", key)] = (request_hash, run_id)
            if replay_tracker is not None:
                replay_tracker.append(False)
            return deepcopy(run_record)

    def claim_next_queued_run(self) -> tuple[str, dict[str, Any]] | None:
        now = datetime.now(UTC).isoformat()
        with self._lock:
            self._prune_locked()
            candidates: list[tuple[str, str, str, _GuestSessionBucket, dict[str, Any]]] = []
            for sid, bucket in self._sessions.items():
                for run_id, run in bucket.runs.items():
                    if run["jobState"] == "QUEUED":
                        candidates.append((run["createdAt"], run_id, sid, bucket, run))
            if not candidates:
                return None
            candidates.sort(key=lambda item: (item[0], item[1]))
            _, _, sid, bucket, run = candidates[0]
            bucket.last_accessed = self._clock()
            run["jobState"] = "RUNNING"
            run["startedAt"] = run["startedAt"] or now
            run["progress"] = {**run["progress"], "phase": "RUNNING"}
            return sid, deepcopy(run)

    def update_run_progress(
        self,
        scope: str,
        run_id: str | UUID,
        *,
        progress: Mapping[str, Any],
    ) -> dict[str, Any]:
        rid = canon_uuid(run_id)
        with self._lock:
            bucket = self._get_bucket_locked(scope)
            if bucket is None or rid not in bucket.runs:
                raise NotFound("RUN_NOT_FOUND")
            run = bucket.runs[rid]
            if run["jobState"] != "RUNNING":
                raise Conflict("RUN_STATE_CONFLICT")
            merged = dict(run["progress"])
            merged.update(dict(progress))
            run["progress"] = merged
            return deepcopy(run)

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

        rid = canon_uuid(run_id)
        now = datetime.now(UTC).isoformat()
        with self._lock:
            bucket = self._get_bucket_locked(scope)
            if bucket is None or rid not in bucket.runs:
                raise NotFound("RUN_NOT_FOUND")
            run = bucket.runs[rid]
            if run["jobState"] in _TERMINAL_RUN_STATES or run["jobState"] not in expected_states:
                raise Conflict("RUN_STATE_CONFLICT")
            merged = dict(run["progress"])
            if progress is not None:
                merged.update(dict(progress))
            run["jobState"] = new_state
            run["outcome"] = outcome
            run["progress"] = merged
            run["startedAt"] = run["startedAt"] or (now if new_state == "RUNNING" else None)
            run["finishedAt"] = now if new_state in _TERMINAL_RUN_STATES else None
            run["error"] = dict(error) if error is not None else None
            if new_state in _TERMINAL_RUN_STATES:
                bucket.queue_meta.pop(rid, None)
            return deepcopy(run)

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
        rid = canon_uuid(run_id)
        errors = verify_normal_snapshot(month_input, normal_snapshot)
        if errors:
            raise SnapshotValidationError(errors)
        now = datetime.now(UTC).isoformat()
        normal_payload = serialize_normal_snapshot(month_input, normal_snapshot, solver_info=solver_info)
        normal_hash = digest(normal_payload)
        validation_payload = {
            "normal": {"verified": True, "errors": [], "checkedAt": now},
            "final": None,
        }
        input_config_dump = month_input.config.model_dump(mode="json", by_alias=True)

        with self._lock:
            bucket = self._get_bucket_locked(scope)
            if bucket is None or rid not in bucket.runs:
                raise NotFound("RUN_NOT_FOUND")
            run = bucket.runs[rid]
            if run["jobState"] not in _ACTIVE_RUN_STATES:
                raise Conflict("RUN_STATE_CONFLICT")
            frozen = run["inputSnapshot"]
            if frozen["configuration"] != input_config_dump or frozen["effectivePolicy"] != month_input.policy:
                raise Conflict("INPUT_SNAPSHOT_MISMATCH")
            if run["hasFinalSolution"]:
                raise Conflict("RESULT_ALREADY_FINALIZED")
            if run["hasNormalCheckpoint"]:
                if _normal_core(run["normalSnapshot"]) != _normal_core(normal_payload):
                    raise Conflict("NORMAL_CHECKPOINT_CONFLICT")
            else:
                run["resultId"] = str(uuid4())
                run["normalSnapshot"] = normal_payload
                run["normalHash"] = normal_hash
                run["hasNormalCheckpoint"] = True
                run["validation"] = validation_payload
            merged = dict(run["progress"])
            merged["phase"] = "NORMAL"
            merged["provenPrefix"] = normal_snapshot.proven_prefix
            if solver_info is not None and "stopReason" in solver_info:
                merged["stopReason"] = solver_info["stopReason"]
            if progress is not None:
                merged.update(dict(progress))
            run["progress"] = merged
            run["startedAt"] = run["startedAt"] or now
            return deepcopy(run)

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
        rid = canon_uuid(run_id)
        errors = verify_final_snapshot(month_input, normal_snapshot, final_snapshot)
        if not errors:
            errors = verify_protection(month_input, normal_snapshot, solver_info)
        if errors:
            raise SnapshotValidationError(errors)
        now = datetime.now(UTC).isoformat()
        normal_payload = serialize_normal_snapshot(month_input, normal_snapshot, solver_info=solver_info)
        final_payload = serialize_final_snapshot(final_snapshot, solver_info=solver_info)
        normal_hash = digest(normal_payload)
        final_hash = digest(final_payload)
        validation_payload = {
            "normal": {"verified": True, "errors": [], "checkedAt": now},
            "final": {"verified": True, "errors": [], "checkedAt": now},
        }
        input_config_dump = month_input.config.model_dump(mode="json", by_alias=True)

        with self._lock:
            bucket = self._get_bucket_locked(scope)
            if bucket is None or rid not in bucket.runs:
                raise NotFound("RUN_NOT_FOUND")
            run = bucket.runs[rid]
            if run["jobState"] not in _ACTIVE_RUN_STATES:
                raise Conflict("RUN_STATE_CONFLICT")
            frozen = run["inputSnapshot"]
            if frozen["configuration"] != input_config_dump or frozen["effectivePolicy"] != month_input.policy:
                raise Conflict("INPUT_SNAPSHOT_MISMATCH")
            if run["hasFinalSolution"]:
                raise Conflict("RESULT_ALREADY_FINALIZED")
            if run["hasNormalCheckpoint"] and _normal_core(run["normalSnapshot"]) != _normal_core(normal_payload):
                raise Conflict("NORMAL_CHECKPOINT_CONFLICT")

            run["resultId"] = run["resultId"] or str(uuid4())
            run["normalSnapshot"] = run["normalSnapshot"] or normal_payload
            run["normalHash"] = run["normalHash"] or normal_hash
            run["hasNormalCheckpoint"] = True
            run["finalSnapshot"] = final_payload
            run["finalHash"] = final_hash
            run["hasFinalSolution"] = True
            run["finalizedAt"] = now
            run["validation"] = validation_payload
            run["jobState"] = "COMPLETED"
            run["outcome"] = "SOLVED"
            run["startedAt"] = run["startedAt"] or now
            run["finishedAt"] = now
            run["error"] = None
            bucket.queue_meta.pop(rid, None)
            merged = dict(run["progress"])
            merged["phase"] = "COMPLETED"
            merged["provenPrefix"] = normal_snapshot.proven_prefix
            if solver_info is not None and "stopReason" in solver_info:
                merged["stopReason"] = solver_info["stopReason"]
            if progress is not None:
                merged.update(dict(progress))
            run["progress"] = merged
            return deepcopy(run)

    def get_run(self, scope: str, run_id: str | UUID) -> dict[str, Any] | None:
        try:
            rid = canon_uuid(run_id)
        except ValueError:
            return None
        with self._lock:
            bucket = self._get_bucket_locked(scope)
            if bucket is None:
                return None
            run = bucket.runs.get(rid)
            if run is not None and run["jobState"] == "QUEUED" and rid in bucket.queue_meta:
                bucket.queue_meta[rid]["last_polled_at"] = self._clock()
            return deepcopy(run) if run is not None else None

    def list_runs(
        self,
        scope: str,
        month: str,
        *,
        published_only: bool = False,
        page: int = 1,
        page_size: int = 20,
    ) -> dict[str, Any]:
        with self._lock:
            bucket = self._get_bucket_locked(scope)
            if bucket is None:
                return {"items": [], "page": page, "pageSize": page_size, "total": 0}
            filtered = [
                r
                for r in bucket.runs.values()
                if r["month"] == month and (not published_only or r["hasFinalSolution"])
            ]
            filtered.sort(key=lambda r: (r["createdAt"], r["runId"]), reverse=True)
            total = len(filtered)
            offset = (page - 1) * page_size
            items = [deepcopy(r) for r in filtered[offset : offset + page_size]]
            return {"items": items, "page": page, "pageSize": page_size, "total": total}

    # ------------------------------------------------------------------
    # Ephemeral report storage (matching ReportDeliveryMixin contract)
    # ------------------------------------------------------------------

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
        pdf_state: str = "PENDING",
        error: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        if data_state not in VALID_ARTIFACT_STATES or html_state not in VALID_ARTIFACT_STATES or pdf_state not in VALID_ARTIFACT_STATES:
            raise ValueError("Invalid artifact state")
        res_id = canon_uuid(result_id)
        now = datetime.now(UTC).isoformat()

        with self._lock:
            bucket = self._get_bucket_locked(scope)
            if bucket is None:
                raise NotFound("RESULT_NOT_FOUND")
            owner_run = next((r for r in bucket.runs.values() if r.get("resultId") == res_id), None)
            if owner_run is None:
                raise NotFound("RESULT_NOT_FOUND")
            if not owner_run["hasFinalSolution"]:
                raise Conflict("RESULT_NOT_FINALIZED")
            key = (res_id, template_version)
            if key in bucket.reports_by_result:
                raise Conflict("REPORT_ALREADY_EXISTS")

            report_id = str(uuid4())
            rec: dict[str, Any] = {
                "reportId": report_id,
                "resultId": res_id,
                "runId": owner_run["runId"],
                "configurationId": owner_run["configurationId"],
                "month": owner_run["month"],
                "templateVersion": template_version,
                "dataState": data_state,
                "htmlState": html_state,
                "pdfState": pdf_state,
                "hasHtml": bool(html_state == "READY" and html),
                "hasPdf": False,
                "pdfSize": None,
                "error": dict(error) if error is not None else None,
                "createdAt": now,
                "data": deepcopy(dict(data)),
                "html": html if html_state == "READY" else None,
            }
            bucket.reports[report_id] = rec
            bucket.reports_by_result[key] = report_id
            return self._format_report_copy(rec, include_html=True)

    @staticmethod
    def _format_report_copy(rec: Mapping[str, Any], *, include_html: bool) -> dict[str, Any]:
        out = {
            "reportId": rec["reportId"],
            "resultId": rec["resultId"],
            "runId": rec["runId"],
            "configurationId": rec["configurationId"],
            "month": rec["month"],
            "templateVersion": rec["templateVersion"],
            "dataState": rec["dataState"],
            "htmlState": rec["htmlState"],
            "pdfState": rec["pdfState"],
            "hasHtml": bool(rec["htmlState"] == "READY" and rec.get("html")),
            "hasPdf": False,
            "pdfSize": None,
            "error": deepcopy(rec["error"]),
            "createdAt": rec["createdAt"],
            "data": deepcopy(rec["data"]),
        }
        if include_html:
            out["html"] = rec.get("html")
        return out

    def get_report(
        self,
        scope: str,
        report_id: str | UUID,
        *,
        include_html: bool = False,
        include_pdf: bool = False,
    ) -> dict[str, Any] | None:
        del include_pdf
        try:
            rid = canon_uuid(report_id)
        except ValueError:
            return None
        with self._lock:
            bucket = self._get_bucket_locked(scope)
            if bucket is None:
                return None
            rec = bucket.reports.get(rid)
            return self._format_report_copy(rec, include_html=include_html) if rec is not None else None

    def get_report_by_result(
        self,
        scope: str,
        result_id: str | UUID,
        *,
        template_version: str = DEFAULT_REPORT_TEMPLATE_VERSION,
        include_html: bool = False,
        include_pdf: bool = False,
    ) -> dict[str, Any] | None:
        del include_pdf
        try:
            res_id = canon_uuid(result_id)
        except ValueError:
            return None
        with self._lock:
            bucket = self._get_bucket_locked(scope)
            if bucket is None:
                return None
            report_id = bucket.reports_by_result.get((res_id, template_version))
            if report_id is None:
                return None
            rec = bucket.reports.get(report_id)
            return self._format_report_copy(rec, include_html=include_html) if rec is not None else None

    def update_report_artifact(
        self,
        scope: str,
        report_id: str | UUID,
        *,
        artifact: str,
        state: str,
        html: str | None = None,
        pdf_bytes: bytes | None = None,
        error: Mapping[str, Any] | None = None,
        expected_result_id: str | UUID | None = None,
        expected_states: Sequence[str] | None = None,
    ) -> dict[str, Any]:
        del pdf_bytes
        if artifact != "html":
            raise ValueError(f"Unsupported artifact: {artifact}")
        if state not in VALID_ARTIFACT_STATES:
            raise ValueError(f"Invalid artifact state: {state}")
        rid = canon_uuid(report_id)
        exp_res = canon_uuid(expected_result_id) if expected_result_id is not None else None

        with self._lock:
            bucket = self._get_bucket_locked(scope)
            if bucket is None or rid not in bucket.reports:
                raise NotFound("REPORT_NOT_FOUND")
            rec = bucket.reports[rid]
            if exp_res is not None and rec["resultId"] != exp_res:
                raise Conflict("REPORT_RESULT_MISMATCH")
            if expected_states is not None and rec["htmlState"] not in expected_states:
                raise Conflict("REPORT_STATE_CONFLICT")
            rec["htmlState"] = state
            rec["html"] = html if state == "READY" else None
            rec["hasHtml"] = bool(state == "READY" and html)
            err_map = dict(rec["error"] or {})
            if state == "FAILED" and error is not None:
                err_map["html"] = dict(error)
            else:
                err_map.pop("html", None)
            rec["error"] = err_map or None
            return self._format_report_copy(rec, include_html=True)

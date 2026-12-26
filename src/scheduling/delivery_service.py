"""Snapshot-bound email delivery coordinator with idempotency, background SMTP dispatch, and restart safety (D-API-01/07/09/11).

Zero OR-Tools imports. Every delivery reads strictly from its frozen report_id's data and pdf_bytes,
executes SMTP I/O outside any SQLite transaction, and never auto-resends on restart or read/download.
"""

from __future__ import annotations

from collections import OrderedDict
from concurrent.futures import Future, ThreadPoolExecutor
import logging
import threading
from typing import Any, Literal
from uuid import UUID

from .mail import (
    EnvSmtpMailSender,
    MailDeliveryAmbiguousError,
    MailDeliveryDefiniteFailure,
    MailNotConfiguredError,
    MailSenderProtocol,
    build_report_email,
    validate_email_recipient,
)
from .repository import Conflict, NotFound, Repository

logger = logging.getLogger(__name__)

_SubmitOutcome = Literal["submitted", "already_scheduled", "stopping"]
_MAX_CANCELLED_DELIVERY_IDS = 1024


class DeliveryService:
    """Coordinates explicit manager-initiated report deliveries with strict at-most-once dispatch per intent."""

    def __init__(
        self,
        repository: Repository,
        *,
        mail_sender: MailSenderProtocol | None = None,
        max_workers: int = 2,
    ) -> None:
        self.repository = repository
        self._mail_sender: MailSenderProtocol = mail_sender or EnvSmtpMailSender()
        self._max_workers = max(1, int(max_workers))
        self._lock = threading.Lock()
        self._executor: ThreadPoolExecutor | None = None
        self._stopping = False
        self._scheduled_ids: set[str] = set()
        self._futures_by_scope: dict[str, dict[str, Future[None]]] = {}
        self._cancelled_delivery_ids: OrderedDict[str, None] = OrderedDict()
        self.last_recovery: dict[str, list[str]] | None = None

    def start(self) -> dict[str, list[str]]:
        """Mark stale SENDING as UNKNOWN and stale QUEUED as FAILED on startup; start worker pool."""
        with self._lock:
            self._stopping = False
            self._scheduled_ids.clear()
            self._futures_by_scope.clear()
            self._cancelled_delivery_ids.clear()
            if self._executor is None:
                self._executor = ThreadPoolExecutor(
                    max_workers=self._max_workers,
                    thread_name_prefix="scheduling-delivery",
                )
        self.last_recovery = self.repository.recover_deliveries_on_startup()
        return self.last_recovery

    def stop(self) -> None:
        """Stop accepting new deliveries and wait for any in-flight SMTP sends to finish."""
        with self._lock:
            self._stopping = True
            executor = self._executor
            self._executor = None
        if executor is not None:
            executor.shutdown(wait=True, cancel_futures=False)

    def cancel_workspace_deliveries(self, scope: str) -> int:
        """Cancel queued futures for a deleted workspace and mark in-flight ones skipped before SMTP I/O."""
        cancelled = 0
        with self._lock:
            scope_futures = self._futures_by_scope.pop(scope, {})
            for delivery_id, fut in scope_futures.items():
                if fut.cancel():
                    self._scheduled_ids.discard(delivery_id)
                else:
                    self._cancelled_delivery_ids[delivery_id] = None
                    self._cancelled_delivery_ids.move_to_end(delivery_id)
                cancelled += 1
            while len(self._cancelled_delivery_ids) > _MAX_CANCELLED_DELIVERY_IDS:
                self._cancelled_delivery_ids.popitem(last=False)
        return cancelled

    def _is_stopping(self) -> bool:
        with self._lock:
            return self._stopping

    def _submit_once(self, delivery_id: str, scope: str, report_id: str, recipient: str) -> _SubmitOutcome:
        with self._lock:
            if delivery_id in self._scheduled_ids:
                return "already_scheduled"
            if self._stopping:
                return "stopping"
            if self._executor is None:
                self._executor = ThreadPoolExecutor(
                    max_workers=self._max_workers,
                    thread_name_prefix="scheduling-delivery",
                )
            try:
                fut = self._executor.submit(self._execute_delivery, scope, delivery_id, report_id, recipient)
            except RuntimeError:
                return "stopping"
            self._scheduled_ids.add(delivery_id)
            self._futures_by_scope.setdefault(scope, {})[delivery_id] = fut
            return "submitted"

    def create_and_dispatch(
        self,
        scope: str,
        report_id: str | UUID,
        *,
        recipient: str,
        idempotency_key: str,
    ) -> dict[str, Any]:
        """Validate recipient/report, replay existing key first, or persist new intent and dispatch send."""
        clean_recipient = validate_email_recipient(recipient)
        if not isinstance(idempotency_key, str) or not idempotency_key.strip():
            raise ValueError("Idempotency-Key 不可為空白")

        report = self.repository.get_report(scope, report_id)
        if report is None:
            raise NotFound("REPORT_NOT_FOUND")

        # 1. Check idempotency replay BEFORE readiness/SMTP checks so replays of already-created
        #    intents always return the original 202 receipt (or 409 IDEMPOTENCY_CONFLICT) per D-API-07.
        replayed = self.repository.lookup_delivery_idempotency(
            scope,
            report_id=report["reportId"],
            recipient=clean_recipient,
            key=idempotency_key,
        )
        if replayed is not None:
            return replayed

        # 2. New delivery creation checks.
        if report["dataState"] != "READY" or report["htmlState"] != "READY":
            raise Conflict("REPORT_NOT_READY")
        if not self._mail_sender.is_configured or not self._mail_sender.from_address:
            raise Conflict("MAIL_NOT_CONFIGURED")
        if self._is_stopping():
            raise Conflict("DELIVERY_SERVICE_STOPPING")

        receipt = self.repository.create_delivery(
            scope,
            report_id=report["reportId"],
            recipient=clean_recipient,
            key=idempotency_key,
        )
        delivery_id = str(receipt["deliveryId"])

        # Dispatch at most once; if shutdown raced right after create_delivery persisted a brand-new
        # QUEUED row, immediately mark QUEUED -> FAILED so it is never orphaned.
        current = self.repository.get_delivery(scope, delivery_id)
        if current is not None and current["state"] == "QUEUED":
            outcome = self._submit_once(delivery_id, scope, str(report["reportId"]), clean_recipient)
            if outcome == "stopping":
                try:
                    self.repository.transition_delivery_state(
                        scope,
                        delivery_id,
                        expected_states=("QUEUED",),
                        new_state="FAILED",
                        error={
                            "code": "DELIVERY_INTERRUPTED_BEFORE_SEND",
                            "message": "服務正在關閉，此筆寄送尚未送出，請於重啟後由管理者重新發起",
                        },
                    )
                except (Conflict, NotFound):
                    pass
        return receipt

    def _execute_delivery(self, scope: str, delivery_id: str, report_id: str, recipient: str) -> None:
        try:
            with self._lock:
                if delivery_id in self._cancelled_delivery_ids:
                    self._cancelled_delivery_ids.pop(delivery_id, None)
                    return

            # 1. Atomically claim QUEUED -> SENDING before any external I/O.
            try:
                self.repository.transition_delivery_state(
                    scope,
                    delivery_id,
                    expected_states=("QUEUED",),
                    new_state="SENDING",
                )
            except (Conflict, NotFound):
                return

            # 2. Load frozen report data strictly by report_id.
            report = self.repository.get_report(scope, report_id)
            if report is None or report["dataState"] != "READY" or report["htmlState"] != "READY":
                self._mark_terminal(
                    scope,
                    delivery_id,
                    new_state="FAILED",
                    error={"code": "REPORT_NOT_READY", "message": "選定版本的網頁報告尚未就緒"},
                )
                return

            from_addr = self._mail_sender.from_address
            if not self._mail_sender.is_configured or not from_addr:
                self._mark_terminal(
                    scope,
                    delivery_id,
                    new_state="FAILED",
                    error={"code": "MAIL_NOT_CONFIGURED", "message": "尚未設定 SMTP 郵件伺服器"},
                )
                return

            try:
                msg = build_report_email(
                    report_data=report["data"],
                    from_address=from_addr,
                    recipient=recipient,
                )
            except Exception as exc:
                logger.warning("Delivery %s failed building email (%s)", delivery_id, type(exc).__name__)
                self._mark_terminal(
                    scope,
                    delivery_id,
                    new_state="FAILED",
                    error={"code": "MAIL_BUILD_FAILED", "message": "組裝郵件內容失敗，請檢查報告資料與收件設定"},
                )
                return

            # 3. Second cancellation check immediately before external SMTP I/O.
            with self._lock:
                if delivery_id in self._cancelled_delivery_ids:
                    self._cancelled_delivery_ids.pop(delivery_id, None)
                    return

            # Execute SMTP send outside any SQLite transaction.
            try:
                self._mail_sender.send(msg)
            except MailNotConfiguredError as exc:
                self._mark_terminal(
                    scope,
                    delivery_id,
                    new_state="FAILED",
                    error={"code": exc.code, "message": str(exc)},
                )
                return
            except MailDeliveryDefiniteFailure as exc:
                logger.warning("Delivery %s failed definitively before acceptance: %s", delivery_id, exc.code)
                self._mark_terminal(
                    scope,
                    delivery_id,
                    new_state="FAILED",
                    error={"code": exc.code, "message": str(exc)},
                )
                return
            except MailDeliveryAmbiguousError as exc:
                logger.warning("Delivery %s ended in UNKNOWN state: %s", delivery_id, exc.code)
                self._mark_terminal(
                    scope,
                    delivery_id,
                    new_state="UNKNOWN",
                    error={"code": exc.code, "message": str(exc)},
                )
                return
            except Exception as exc:
                # Never persist raw exception text (could contain internal or sensitive info).
                logger.warning("Delivery %s hit unexpected %s during send; marking UNKNOWN", delivery_id, type(exc).__name__)
                self._mark_terminal(
                    scope,
                    delivery_id,
                    new_state="UNKNOWN",
                    error={
                        "code": "DELIVERY_UNKNOWN_ERROR",
                        "message": f"寄送過程發生未預期錯誤（{type(exc).__name__}），無法確認是否送達",
                    },
                )
                return

            # 4. SMTP accepted the message -> commit SENT.
            self._mark_terminal(scope, delivery_id, new_state="SENT", error=None)
        except Exception:
            logger.exception("Unhandled error in delivery background worker for %s", delivery_id)
        finally:
            with self._lock:
                self._scheduled_ids.discard(delivery_id)
                self._cancelled_delivery_ids.pop(delivery_id, None)
                scope_map = self._futures_by_scope.get(scope)
                if scope_map is not None:
                    scope_map.pop(delivery_id, None)
                    if not scope_map:
                        self._futures_by_scope.pop(scope, None)

    def _mark_terminal(
        self,
        scope: str,
        delivery_id: str,
        *,
        new_state: str,
        error: dict[str, Any] | None,
    ) -> None:
        try:
            self.repository.transition_delivery_state(
                scope,
                delivery_id,
                expected_states=("SENDING",),
                new_state=new_state,
                error=error,
            )
        except (Conflict, NotFound):
            pass
        except Exception:
            logger.exception("Failed persisting terminal delivery state %s for %s", new_state, delivery_id)

"""Application-layer background run coordinator (D-API-01 / D-API-09).

Runs inside the parent web process (zero OR-Tools imports). Responsible for:
- Startup recovery (stale RUNNING -> INTERRUPTED, re-queue QUEUED)
- FIFO conditional claiming from SQLite
- Spawning isolated worker processes with serialized input snapshots
- Receiving progress/checkpoint/result messages and running independent verification
  before every checkpoint save or atomic final publish
"""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Callable, Mapping
import logging
import multiprocessing
import pickle
from queue import Empty
import threading
from time import monotonic
from typing import Any

from .storage_common import Conflict, NotFound
from .snapshots import (
    SnapshotValidationError,
    deserialize_final_snapshot,
    deserialize_normal_snapshot,
    reconstruct_month_input,
)

logger = logging.getLogger(__name__)

_BENIGN_STATE_CONFLICTS = frozenset({"RUN_STATE_CONFLICT", "RESULT_ALREADY_FINALIZED"})
_MAX_CANCELLED_RUN_IDS = 1024
_CLAIM_FAILURE_BACKOFFS = (1.0, 2.0, 5.0, 15.0, 30.0)
_PUBLISH_TRANSIENT_BACKOFFS = (0.5, 1.5)


def _is_transient_db_error(exc: BaseException) -> bool:
    """Return True for transient SQLite busy/locked or PostgreSQL transient/pool errors."""
    # Only load a driver if the corresponding backend actually raised an error.
    if type(exc).__module__ == "sqlite3":
        import sqlite3
        return (getattr(exc, "sqlite_errorcode", 0) & 255) in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)
    if not type(exc).__module__.startswith("psycopg"):
        return False
    try:
        from .pg_repository import is_transient_pg_api_error
    except ImportError:  # pragma: no cover - psycopg is installed in standard environments
        return False
    return is_transient_pg_api_error(exc)


def _default_worker_entry(payload: Mapping[str, Any], event_queue: Any) -> None:
    """Lazy spawn entrypoint so importing scheduling.runner never imports ortools in the parent process."""
    from .worker import solve_run_worker

    solve_run_worker(payload, event_queue)


def _terminate_process(proc: Any, *, term_timeout: float = 2.0, kill_timeout: float = 1.0) -> None:
    """Terminate a child process and fall back to SIGKILL if it does not exit promptly."""
    if not proc.is_alive():
        return
    try:
        proc.terminate()
        proc.join(timeout=term_timeout)
        if proc.is_alive():
            proc.kill()
            proc.join(timeout=kill_timeout)
    except Exception:
        logger.debug("Failed terminating worker process cleanly", exc_info=True)


class RunExecutor:
    """Single-worker local background run coordinator supporting both persistent and ephemeral guest runs."""

    def __init__(
        self,
        repository: Any,
        *,
        heartbeat: bool = False,
        ephemeral_store: Any = None,
        worker_target: Callable[[Mapping[str, Any], Any], None] | None = None,
        poll_interval: float = 0.05,
        hard_timeout_grace_seconds: float = 15.0,
        claim_failure_backoffs: tuple[float, ...] = _CLAIM_FAILURE_BACKOFFS,
        on_run_published: Callable[[str, str], None] | None = None,
        on_ephemeral_run_published: Callable[[str, str], None] | None = None,
    ) -> None:
        self.heartbeat = heartbeat
        self.repository = repository
        self.ephemeral_store = ephemeral_store
        self.worker_target = worker_target or _default_worker_entry
        self.poll_interval = poll_interval
        self.hard_timeout_grace_seconds = max(0.0, float(hard_timeout_grace_seconds))
        self._claim_failure_backoffs = claim_failure_backoffs or _CLAIM_FAILURE_BACKOFFS
        self.on_run_published = on_run_published
        self.on_ephemeral_run_published = on_ephemeral_run_published
        self._stop_event = threading.Event()
        self._draining = threading.Event()
        self._wake_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._active_lock = threading.Lock()
        self._active_process: Any = None
        self._active_run_id: str | None = None
        self._cancelled_run_ids: OrderedDict[str, None] = OrderedDict()
        self._started = False
        self.last_recovery: dict[str, Any] | None = None

    def start(self) -> dict[str, Any]:
        """Run startup recovery and launch the pure event-driven background dispatcher thread."""
        if self._started:
            return self.last_recovery or {"interruptedRunIds": [], "queuedRuns": []}
        self._stop_event.clear()
        self._draining.clear()
        self.last_recovery = self.repository.recover_runs_on_startup()
        self._thread = threading.Thread(target=self._dispatch_loop, name="scheduling-run-executor", daemon=True)
        self._started = True
        self._thread.start()
        if self.last_recovery["queuedRuns"]:
            self._wake_event.set()
        return self.last_recovery

    def is_alive(self) -> bool:
        """Return True when the background dispatcher thread is active and not stopping/draining."""
        return bool(
            self._started
            and not self._stop_event.is_set()
            and not self._draining.is_set()
            and self._thread is not None
            and self._thread.is_alive()
        )

    def is_draining(self) -> bool:
        """Return True once graceful shutdown/draining has started."""
        return self._draining.is_set() or self._stop_event.is_set()

    def notify(self) -> None:
        """Wake dispatcher immediately when a new run is enqueued."""
        self._wake_event.set()

    def cancel_runs(self, run_ids: set[str]) -> None:
        """Best-effort non-blocking SIGTERM for active worker processes; dispatcher thread owns join/kill."""
        if not run_ids:
            return
        with self._active_lock:
            for rid in run_ids:
                rid_str = str(rid)
                self._cancelled_run_ids[rid_str] = None
                self._cancelled_run_ids.move_to_end(rid_str)
            while len(self._cancelled_run_ids) > _MAX_CANCELLED_RUN_IDS:
                self._cancelled_run_ids.popitem(last=False)
            if self._active_run_id in run_ids and self._active_process is not None:
                proc = self._active_process
                if proc.is_alive():
                    try:
                        proc.terminate()
                    except Exception:
                        logger.debug("Failed signalling worker termination", exc_info=True)

    def stop(self, *, drain_timeout: float = 60.0, timeout: float | None = None) -> None:
        """Gracefully drain any in-flight solve up to drain_timeout before force-terminating."""
        if not self._started:
            return
        effective_drain = max(0.0, float(timeout if timeout is not None else drain_timeout))
        # Phase 1: Stop claiming new runs and wake idle dispatcher immediately; allow active worker to finish.
        self._draining.set()
        self._wake_event.set()
        if self._thread is not None and effective_drain > 0.0:
            self._thread.join(timeout=effective_drain)

        # Phase 2: If an active worker exceeded drain_timeout, force-stop and terminate cleanly (<= 4.5s).
        if self._thread is not None and self._thread.is_alive():
            with self._active_lock:
                self._stop_event.set()
                proc = self._active_process
            self._wake_event.set()
            if proc is not None and proc.is_alive():
                try:
                    proc.terminate()
                except Exception:
                    pass
            self._thread.join(timeout=3.0)
            with self._active_lock:
                proc = self._active_process
            if proc is not None and proc.is_alive():
                _terminate_process(proc, term_timeout=0.5, kill_timeout=1.0)
        else:
            self._stop_event.set()
        self._started = False

    def _claim_next(self) -> tuple[Any, Callable[[str, str], None] | None, str, dict[str, Any]] | None:
        claimed = self.repository.claim_next_queued_run()
        if claimed is not None:
            scope, run = claimed
            return self.repository, self.on_run_published, scope, run
        if self.ephemeral_store is not None:
            guest_claimed = self.ephemeral_store.claim_next_queued_run()
            if guest_claimed is not None:
                scope, run = guest_claimed
                return self.ephemeral_store, self.on_ephemeral_run_published, scope, run
        return None

    def _dispatch_loop(self) -> None:
        consecutive_claim_failures = 0
        while not self._stop_event.is_set() and not self._draining.is_set():
            claimed_store: Any = None
            claimed_scope: str | None = None
            claimed_run_id: str | None = None
            try:
                # Clear before claiming so any concurrent notify() after claim starts is never lost.
                self._wake_event.clear()
                claimed = self._claim_next()
                consecutive_claim_failures = 0
                if claimed is None:
                    if self._stop_event.is_set() or self._draining.is_set():
                        break
                    # Pure event-driven wait: zero DB queries while idle (lets serverless Postgres auto-sleep).
                    self._wake_event.wait()
                    continue
                claimed_store, publish_hook, claimed_scope, run = claimed
                claimed_run_id = str(run["runId"])
                self._execute_claimed_run(claimed_store, publish_hook, claimed_scope, run)
            except Exception as exc:
                delay = self._claim_failure_backoffs[
                    min(consecutive_claim_failures, len(self._claim_failure_backoffs) - 1)
                ]
                consecutive_claim_failures += 1
                logger.exception(
                    "Unhandled error in run executor dispatch loop (failure #%d, backing off %.1fs)",
                    consecutive_claim_failures,
                    delay,
                )
                if (
                    claimed_store is not None
                    and claimed_scope is not None
                    and claimed_run_id is not None
                    and not self._stop_event.is_set()
                ):
                    try:
                        claimed_store.transition_run_state(
                            claimed_scope,
                            claimed_run_id,
                            expected_states=("RUNNING",),
                            new_state="FAILED",
                            outcome="INTERNAL_ERROR",
                            progress={"phase": "FAILED", "stopReason": "DISPATCHER_ERROR"},
                            error={
                                "code": "INTERNAL_ERROR",
                                "message": f"排班排程器發生非預期錯誤：{exc}",
                                "details": [{"type": type(exc).__name__, "message": str(exc)}],
                            },
                        )
                    except Exception:
                        logger.debug("Best-effort transition to FAILED after dispatcher error failed", exc_info=True)
                if self._stop_event.is_set() or self._draining.is_set():
                    break
                self._wake_event.wait(timeout=delay)

    def _execute_claimed_run(
        self,
        store: Any,
        publish_hook: Callable[[str, str], None] | None,
        scope: str,
        run: Mapping[str, Any],
    ) -> None:
        run_id = str(run["runId"])
        input_snapshot = run["inputSnapshot"]
        payload = {
            "runId": run_id,
            "inputSnapshot": input_snapshot,
            "seed": run["seed"],
            "budgetMs": run["budgetMs"],
        }

        ctx = multiprocessing.get_context("spawn")
        event_queue = ctx.Queue()
        proc = ctx.Process(target=self.worker_target, args=(payload, event_queue), daemon=True)

        started = monotonic()
        budget_ms = int(run["budgetMs"])
        hard_deadline = started + (budget_ms / 1000.0) + self.hard_timeout_grace_seconds
        hard_timed_out = False
        terminal_recorded = False

        def _handle_event(event: Mapping[str, Any]) -> bool:
            """Process one worker message; returns True if the run reached a terminal state."""
            nonlocal terminal_recorded
            etype = event.get("type")

            if etype == "progress":
                progress_update = dict(event.get("progress") or {})
                progress_update.setdefault("elapsedMs", int((monotonic() - started) * 1000))
                try:
                    updated = store.update_run_progress(scope, run_id, progress=progress_update)
                except (NotFound, Conflict):
                    terminal_recorded = True
                    return True
                except Exception as exc:
                    if _is_transient_db_error(exc):
                        logger.warning(
                            "Transient DB error updating progress for run %s (%s); continuing solve",
                            run_id,
                            type(exc).__name__,
                        )
                        return False
                    raise
                if not updated:
                    terminal_recorded = True
                    return True
                return False

            if etype == "normal_checkpoint":
                try:
                    normal_payload = event["normalPayload"]
                    month_input = reconstruct_month_input(input_snapshot, normal_payload)
                    normal_snapshot = deserialize_normal_snapshot(normal_payload)
                    solver_info = event.get("solverInfo")
                    progress_update = dict(event.get("progress") or {})
                    progress_update.setdefault("elapsedMs", int((monotonic() - started) * 1000))
                    if solver_info is not None:
                        progress_update["solverInfo"] = solver_info
                    store.save_normal_checkpoint(
                        scope,
                        run_id,
                        month_input,
                        normal_snapshot,
                        solver_info=solver_info,
                        progress=progress_update,
                    )
                    return False
                except Conflict as exc:
                    if exc.code in _BENIGN_STATE_CONFLICTS:
                        terminal_recorded = True
                        return True
                    self._record_validation_failure(store, scope, run_id, started, exc)
                    terminal_recorded = True
                    return True
                except NotFound:
                    terminal_recorded = True
                    return True
                except (SnapshotValidationError, KeyError, ValueError, TypeError) as exc:
                    self._record_validation_failure(store, scope, run_id, started, exc)
                    terminal_recorded = True
                    return True
                except Exception as exc:
                    if _is_transient_db_error(exc):
                        logger.warning(
                            "Transient DB error saving normal checkpoint for run %s (%s); continuing solve",
                            run_id,
                            type(exc).__name__,
                        )
                        return False
                    raise

            if etype == "final_result":
                try:
                    incoming_progress = dict(event.get("progress") or {})
                    incoming_stage = incoming_progress.get("objectiveStage")
                    verifying_progress = dict(incoming_progress)
                    verifying_progress["phase"] = "VERIFYING"
                    verifying_progress["objectiveStage"] = "VERIFYING"
                    verifying_progress.setdefault("elapsedMs", int((monotonic() - started) * 1000))
                    try:
                        if not store.update_run_progress(scope, run_id, progress=verifying_progress):
                            terminal_recorded = True
                            return True
                    except Exception as exc:
                        if _is_transient_db_error(exc):
                            logger.warning(
                                "Transient DB error marking VERIFYING for run %s (%s); proceeding to publish",
                                run_id,
                                type(exc).__name__,
                            )
                        else:
                            raise

                    normal_payload = event["normalPayload"]
                    final_payload = event["finalPayload"]
                    month_input = reconstruct_month_input(input_snapshot, normal_payload)
                    normal_snapshot = deserialize_normal_snapshot(normal_payload)
                    final_snapshot = deserialize_final_snapshot(final_payload)
                    solver_info = event.get("solverInfo")

                    done_progress = dict(incoming_progress)
                    done_progress["phase"] = "COMPLETED"
                    done_progress["objectiveStage"] = (
                        incoming_stage if incoming_stage and incoming_stage != "VERIFYING" else "COMPLETED"
                    )
                    done_progress["elapsedMs"] = int((monotonic() - started) * 1000)
                    if solver_info is not None:
                        done_progress["solverInfo"] = solver_info

                    published = False
                    for attempt in range(len(_PUBLISH_TRANSIENT_BACKOFFS) + 1):
                        try:
                            store.publish_final_result(
                                scope,
                                run_id,
                                month_input,
                                normal_snapshot,
                                final_snapshot,
                                solver_info=solver_info,
                                progress=done_progress,
                            )
                            published = True
                            break
                        except Conflict as exc:
                            if attempt > 0 and exc.code in _BENIGN_STATE_CONFLICTS:
                                # Previous transient publish error may have committed before the response dropped.
                                existing = None
                                try:
                                    existing = store.get_run(scope, run_id)
                                except Exception:
                                    existing = None
                                published = bool(existing and existing.get("hasFinalSolution"))
                                if not published:
                                    raise
                                break
                            raise
                        except Exception as exc:
                            if (
                                _is_transient_db_error(exc)
                                and attempt < len(_PUBLISH_TRANSIENT_BACKOFFS)
                                and not self._stop_event.is_set()
                            ):
                                logger.warning(
                                    "Transient DB error publishing final result for run %s (%s); retrying (%d/%d)",
                                    run_id,
                                    type(exc).__name__,
                                    attempt + 1,
                                    len(_PUBLISH_TRANSIENT_BACKOFFS),
                                )
                                self._stop_event.wait(timeout=_PUBLISH_TRANSIENT_BACKOFFS[attempt])
                                continue
                            raise

                    if published and publish_hook is not None:
                        try:
                            publish_hook(scope, run_id)
                        except Exception:
                            logger.warning(
                                "Post-publish report hook failed for run %s; published schedule unaffected",
                                run_id,
                                exc_info=True,
                            )
                    terminal_recorded = True
                    return True
                except Conflict as exc:
                    if exc.code in _BENIGN_STATE_CONFLICTS:
                        terminal_recorded = True
                        return True
                    self._record_validation_failure(store, scope, run_id, started, exc)
                    terminal_recorded = True
                    return True
                except NotFound:
                    terminal_recorded = True
                    return True
                except (SnapshotValidationError, KeyError, ValueError, TypeError) as exc:
                    self._record_validation_failure(store, scope, run_id, started, exc)
                    terminal_recorded = True
                    return True

            if etype == "terminal_outcome":
                job_state = str(event.get("jobState", "COMPLETED"))
                outcome = event.get("outcome")
                progress_update = dict(event.get("progress") or {})
                progress_update.setdefault("elapsedMs", int((monotonic() - started) * 1000))
                if event.get("solverInfo") is not None:
                    progress_update["solverInfo"] = event["solverInfo"]
                if event.get("diagnostics") is not None:
                    progress_update["diagnostics"] = list(event["diagnostics"])
                err_obj = event.get("error")
                for attempt in range(len(_PUBLISH_TRANSIENT_BACKOFFS) + 1):
                    try:
                        store.transition_run_state(
                            scope,
                            run_id,
                            expected_states=("RUNNING",),
                            new_state=job_state,
                            outcome=outcome,
                            progress=progress_update,
                            error=err_obj,
                        )
                        break
                    except Conflict as exc:
                        if exc.code not in _BENIGN_STATE_CONFLICTS:
                            self._record_validation_failure(store, scope, run_id, started, exc)
                        break
                    except NotFound:
                        break
                    except (ValueError, TypeError) as exc:
                        self._record_validation_failure(store, scope, run_id, started, exc)
                        break
                    except Exception as exc:
                        if (
                            _is_transient_db_error(exc)
                            and attempt < len(_PUBLISH_TRANSIENT_BACKOFFS)
                            and not self._stop_event.is_set()
                        ):
                            logger.warning(
                                "Transient DB error recording terminal outcome for run %s (%s); retrying (%d/%d)",
                                run_id,
                                type(exc).__name__,
                                attempt + 1,
                                len(_PUBLISH_TRANSIENT_BACKOFFS),
                            )
                            self._stop_event.wait(timeout=_PUBLISH_TRANSIENT_BACKOFFS[attempt])
                            continue
                        raise
                terminal_recorded = True
                return True

            return False

        try:
            with self._active_lock:
                if self._stop_event.is_set() or run_id in self._cancelled_run_ids:
                    self._cancelled_run_ids.pop(run_id, None)
                    return
                self._active_process = proc
                self._active_run_id = run_id
                # Start inside _active_lock so cancel_runs() never sees an unstarted process.
                proc.start()

            next_beat = monotonic() + 10
            while not self._stop_event.is_set():
                if self.heartbeat and monotonic() >= next_beat:
                    if not store.touch_run_heartbeat(scope, run_id):
                        _terminate_process(proc)
                        return
                    next_beat = monotonic() + 10
                remaining = hard_deadline - monotonic()
                if remaining <= 0.0:
                    hard_timed_out = True
                    _terminate_process(proc, term_timeout=1.0, kill_timeout=1.0)
                    break
                try:
                    event = event_queue.get(timeout=min(self.poll_interval, remaining))
                except Empty:
                    with self._active_lock:
                        if run_id in self._cancelled_run_ids:
                            break
                    if monotonic() >= hard_deadline:
                        hard_timed_out = True
                        _terminate_process(proc, term_timeout=1.0, kill_timeout=1.0)
                        break
                    if not proc.is_alive():
                        break
                    continue
                except (EOFError, OSError, ValueError, pickle.UnpicklingError):
                    break
                if _handle_event(event):
                    if proc.is_alive():
                        with self._active_lock:
                            cancelled_now = run_id in self._cancelled_run_ids
                        if not cancelled_now:
                            proc.join(timeout=1.0)
                        _terminate_process(proc, term_timeout=0.5, kill_timeout=0.5)
                    break

            with self._active_lock:
                was_cancelled = run_id in self._cancelled_run_ids

            # Drain any events enqueued immediately before process exit (unless stopping/cancelled/hard-timed-out).
            if not hard_timed_out and not self._stop_event.is_set() and not was_cancelled and not terminal_recorded:
                while True:
                    try:
                        event = event_queue.get_nowait()
                    except (Empty, EOFError, OSError, ValueError, pickle.UnpicklingError):
                        break
                    if _handle_event(event):
                        break

            if self._stop_event.is_set() or was_cancelled:
                _terminate_process(proc, term_timeout=0.5, kill_timeout=0.5)
                with self._active_lock:
                    self._cancelled_run_ids.pop(run_id, None)
                return

            if hard_timed_out and not terminal_recorded:
                try:
                    store.transition_run_state(
                        scope,
                        run_id,
                        expected_states=("RUNNING",),
                        new_state="FAILED",
                        outcome="INTERNAL_ERROR",
                        progress={
                            "phase": "FAILED",
                            "elapsedMs": int((monotonic() - started) * 1000),
                            "stopReason": "WORKER_HARD_TIMEOUT",
                        },
                        error={
                            "code": "WORKER_HARD_TIMEOUT",
                            "message": "求解子行程逾時未回應，已強制終止並釋放運算資源",
                            "details": [
                                {"budgetMs": budget_ms, "graceSeconds": self.hard_timeout_grace_seconds}
                            ],
                        },
                    )
                except (Conflict, NotFound):
                    pass
                terminal_recorded = True
                return

            proc.join(timeout=2.0)
            if proc.is_alive():
                _terminate_process(proc, term_timeout=1.0, kill_timeout=1.0)

            with self._active_lock:
                was_cancelled = run_id in self._cancelled_run_ids
                self._cancelled_run_ids.pop(run_id, None)

            if not terminal_recorded and not was_cancelled:
                exit_code = proc.exitcode
                try:
                    store.transition_run_state(
                        scope,
                        run_id,
                        expected_states=("RUNNING",),
                        new_state="FAILED",
                        outcome="INTERNAL_ERROR",
                        progress={
                            "phase": "FAILED",
                            "elapsedMs": int((monotonic() - started) * 1000),
                            "stopReason": "WORKER_EXITED",
                        },
                        error={
                            "code": "WORKER_EXITED",
                            "message": "求解工作行程異常終止",
                            "details": [{"exitCode": exit_code}],
                        },
                    )
                except (Conflict, NotFound):
                    pass
        finally:
            try:
                if proc.is_alive():
                    _terminate_process(proc, term_timeout=0.5, kill_timeout=0.5)
            except Exception:
                logger.debug("Failed cleaning up worker process in finally", exc_info=True)
            with self._active_lock:
                self._active_process = None
                self._active_run_id = None
            try:
                event_queue.cancel_join_thread()
                event_queue.close()
            except Exception:
                pass

    def _record_validation_failure(
        self, store: Any, scope: str, run_id: str, started: float, exc: Exception
    ) -> None:
        details = (
            [{"message": err} for err in exc.errors]
            if isinstance(exc, SnapshotValidationError)
            else [{"message": str(exc)}]
        )
        try:
            store.transition_run_state(
                scope,
                run_id,
                expected_states=("RUNNING",),
                new_state="FAILED",
                outcome="INTERNAL_ERROR",
                progress={
                    "phase": "FAILED",
                    "elapsedMs": int((monotonic() - started) * 1000),
                    "objectiveStage": "VERIFYING",
                    "stopReason": "VALIDATION_FAILED",
                },
                error={
                    "code": "VALIDATION_FAILED",
                    "message": "獨立驗證器拒絕此排班結果，已取消發布",
                    "details": details,
                },
            )
        except (Conflict, NotFound):
            pass

"""Isolated multiprocessing spawn worker for full-month CP-SAT solving and backfill (D-API-01 / D-API-09).

This module MUST NOT open SQLite connections or import FastAPI. It receives only a
serialized input snapshot dictionary and sends structured progress/checkpoint/result
messages back to the parent application process via a multiprocessing queue.
"""

from __future__ import annotations

from collections.abc import Mapping
from time import monotonic
from typing import Any

from .backfill import apply_month_backfill, freeze_normal_snapshot
from .calendar import RequestConflict
from .snapshots import serialize_final_snapshot, serialize_normal_snapshot
from .solver import optimize_normal_month


def _serialize_diagnostics(diagnostics) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for d in diagnostics:
        item: dict[str, Any] = {
            "code": d.code,
            "ruleId": d.rule_id,
            "message": d.message,
        }
        if d.date is not None:
            item["date"] = d.date.isoformat()
        if d.shift_id is not None:
            item["shiftId"] = str(d.shift_id)
        if d.role_id is not None:
            item["roleId"] = str(d.role_id)
        if d.original_staff_id is not None:
            item["staffId"] = str(d.original_staff_id)
        if d.details:
            item["details"] = dict(d.details)
        items.append(item)
    return items


def _serialize_layers(layers) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for layer in layers:
        result.append(
            {
                "layer": layer.layer,
                "name": layer.name,
                "status": layer.status,
                "elapsedSeconds": round(float(layer.elapsed_seconds), 4),
                **({"byBound": True} if layer.by_bound else {}),
            }
        )
    return result


def solve_run_worker(payload: Mapping[str, Any], event_queue: Any) -> None:
    """Execute Round-1 normal optimization and Round-2 backfill in an isolated spawn child process."""
    started = monotonic()

    def _elapsed_ms() -> int:
        return int(max(0.0, monotonic() - started) * 1000)

    try:
        input_snapshot = payload["inputSnapshot"]
        seed = int(payload["seed"])
        budget_ms = int(payload["budgetMs"])
        total_budget_seconds = max(0.05, budget_ms / 1000.0)
        per_attempt_seconds = min(5.0, total_budget_seconds)

        def _on_progress(update: dict[str, Any]) -> None:
            event_queue.put(
                {
                    "type": "progress",
                    "progress": {
                        "phase": update.get("phase", "NORMAL"),
                        "elapsedMs": _elapsed_ms(),
                        "attemptNumber": int(update.get("attemptNumber", 0)),
                        "objectiveStage": update.get("objectiveStage"),
                        "provenPrefix": int(update.get("provenPrefix", 0)),
                        "stopReason": None,
                    },
                }
            )

        normal_res = optimize_normal_month(
            input_snapshot["configuration"],
            policy=input_snapshot["effectivePolicy"],
            seed=seed,
            total_budget_seconds=total_budget_seconds,
            per_attempt_seconds=per_attempt_seconds,
            on_progress=_on_progress,
            joint=input_snapshot.get("modelVersion") in ("comfort-cpsat-v2", "comfort-cpsat-v3"),
            ac_priority=input_snapshot.get("modelVersion") == "comfort-cpsat-v3",
        )

        diagnostics = _serialize_diagnostics(normal_res.diagnostics)
        attempt_count = len(normal_res.pre_rest_attempts)
        solver_info: dict[str, Any] = {
            "status": normal_res.status,
            "stopReason": normal_res.stop_reason,
            "proofScope": normal_res.proof_scope,
            "provenPrefix": normal_res.proven_prefix,
            "saturdayPairProven": normal_res.saturday_pair_proven,
            "layers": _serialize_layers(normal_res.layers),
        }

        if normal_res.extra_info is not None:
            solver_info["backfill"] = normal_res.extra_info
            solver_info["normalStatus"] = normal_res.status
            if normal_res.status == "OPTIMAL" and normal_res.extra_info[
                "status"
            ] not in ("OPTIMAL", "NOT_APPLICABLE"):
                solver_info.update(status="FEASIBLE", stopReason="BACKFILL_TIME_LIMIT")
        if normal_res.status in ("OPTIMAL", "FEASIBLE"):
            normal_snapshot = freeze_normal_snapshot(
                normal_res.month_input,
                normal_res.actual_assignments,
                normal_res.virtual_assignments,
                role_closures=normal_res.role_closures,
                substitution_needs=normal_res.substitution_needs,
                proven_prefix=normal_res.proven_prefix,
                saturday_pair_proven=normal_res.saturday_pair_proven,
                ac_priority=normal_res.ac_priority,
            )
            normal_payload = serialize_normal_snapshot(
                normal_res.month_input,
                normal_snapshot,
                solver_info=solver_info,
            )
            event_queue.put(
                {
                    "type": "normal_checkpoint",
                    "normalPayload": normal_payload,
                    "solverInfo": solver_info,
                    "progress": {
                        "phase": "NORMAL",
                        "elapsedMs": _elapsed_ms(),
                        "attemptNumber": attempt_count,
                        "objectiveStage": "NORMAL_CHECKPOINT",
                        "provenPrefix": normal_res.proven_prefix,
                        "stopReason": normal_res.stop_reason,
                    },
                }
            )

            event_queue.put(
                {
                    "type": "progress",
                    "progress": {
                        "phase": "EXTRA",
                        "elapsedMs": _elapsed_ms(),
                        "attemptNumber": attempt_count,
                        "objectiveStage": "BACKFILL",
                        "provenPrefix": normal_res.proven_prefix,
                        "stopReason": normal_res.stop_reason,
                    },
                }
            )

            sched = apply_month_backfill(normal_res, seed=seed)
            if sched.normal_snapshot is None or sched.final_snapshot is None:
                raise RuntimeError("Backfill did not produce normal and final snapshots")
            final_payload = serialize_final_snapshot(
                sched.final_snapshot,
                solver_info=solver_info,
            )
            final_stage = (
                "ALL_LAYERS_PROVEN_OPTIMAL"
                if solver_info["status"] == "OPTIMAL"
                else "BACKFILL_TIME_LIMIT" if normal_res.status == "OPTIMAL"
                else f"PARTIAL_PREFIX_{normal_res.proven_prefix}"
            )
            event_queue.put(
                {
                    "type": "final_result",
                    "normalPayload": normal_payload,
                    "finalPayload": final_payload,
                    "solverInfo": solver_info,
                    "progress": {
                        "phase": "VERIFYING",
                        "elapsedMs": _elapsed_ms(),
                        "attemptNumber": attempt_count,
                        "objectiveStage": final_stage,
                        "provenPrefix": normal_res.proven_prefix,
                        "stopReason": normal_res.stop_reason,
                    },
                }
            )
            return

        if normal_res.status == "INFEASIBLE":
            event_queue.put(
                {
                    "type": "terminal_outcome",
                    "jobState": "COMPLETED",
                    "outcome": "INFEASIBLE",
                    "solverInfo": solver_info,
                    "diagnostics": diagnostics,
                    "progress": {
                        "phase": "COMPLETED",
                        "elapsedMs": _elapsed_ms(),
                        "attemptNumber": attempt_count,
                        "objectiveStage": "FEASIBILITY",
                        "provenPrefix": 0,
                        "stopReason": normal_res.stop_reason,
                    },
                }
            )
            return

        if normal_res.status == "NO_SOLUTION_FOUND":
            event_queue.put(
                {
                    "type": "terminal_outcome",
                    "jobState": "COMPLETED",
                    "outcome": "NO_SOLUTION_FOUND",
                    "solverInfo": solver_info,
                    "diagnostics": diagnostics,
                    "progress": {
                        "phase": "COMPLETED",
                        "elapsedMs": _elapsed_ms(),
                        "attemptNumber": attempt_count,
                        "objectiveStage": "FEASIBILITY",
                        "provenPrefix": 0,
                        "stopReason": normal_res.stop_reason,
                    },
                }
            )
            return

        # MODEL_NUMERIC_LIMIT / MODEL_INVALID
        event_queue.put(
            {
                "type": "terminal_outcome",
                "jobState": "FAILED",
                "outcome": "MODEL_ERROR",
                "solverInfo": solver_info,
                "diagnostics": diagnostics,
                "error": {
                    "code": "MODEL_ERROR",
                    "message": "排班模型無法建立或超出安全數值範圍",
                    "details": diagnostics,
                },
                "progress": {
                    "phase": "FAILED",
                    "elapsedMs": _elapsed_ms(),
                    "attemptNumber": attempt_count,
                    "objectiveStage": "MODEL_BUILD",
                    "provenPrefix": 0,
                    "stopReason": normal_res.stop_reason,
                },
            }
        )
    except RequestConflict as exc:
        event_queue.put(
            {
                "type": "terminal_outcome",
                "jobState": "FAILED",
                "outcome": "INVALID_INPUT",
                "solverInfo": {"status": "INVALID_INPUT", "stopReason": "REQUEST_AVAILABILITY_CONFLICT"},
                "diagnostics": [exc.details],
                "error": {
                    "code": "REQUEST_AVAILABILITY_CONFLICT",
                    "message": exc.details.get("message", "排休與常態可用時段衝突"),
                    "details": [exc.details],
                },
                "progress": {
                    "phase": "FAILED",
                    "elapsedMs": _elapsed_ms(),
                    "attemptNumber": 0,
                    "objectiveStage": "INPUT_VALIDATION",
                    "provenPrefix": 0,
                    "stopReason": "REQUEST_AVAILABILITY_CONFLICT",
                },
            }
        )
    except ValueError as exc:
        event_queue.put(
            {
                "type": "terminal_outcome",
                "jobState": "FAILED",
                "outcome": "INVALID_INPUT",
                "solverInfo": {"status": "INVALID_INPUT", "stopReason": "INVALID_INPUT"},
                "diagnostics": [{"code": "INVALID_INPUT", "ruleId": "API-REQ-007", "message": str(exc)}],
                "error": {
                    "code": "INVALID_INPUT",
                    "message": str(exc),
                    "details": [{"message": str(exc)}],
                },
                "progress": {
                    "phase": "FAILED",
                    "elapsedMs": _elapsed_ms(),
                    "attemptNumber": 0,
                    "objectiveStage": "INPUT_VALIDATION",
                    "provenPrefix": 0,
                    "stopReason": "INVALID_INPUT",
                },
            }
        )
    except Exception as exc:  # pragma: no cover - defensive catch inside child process
        event_queue.put(
            {
                "type": "terminal_outcome",
                "jobState": "FAILED",
                "outcome": "INTERNAL_ERROR",
                "solverInfo": {"status": "INTERNAL_ERROR", "stopReason": "WORKER_EXCEPTION"},
                "diagnostics": [],
                "error": {
                    "code": "INTERNAL_ERROR",
                    "message": f"求解程序發生非預期錯誤：{exc}",
                    "details": [{"type": type(exc).__name__, "message": str(exc)}],
                },
                "progress": {
                    "phase": "FAILED",
                    "elapsedMs": _elapsed_ms(),
                    "attemptNumber": 0,
                    "objectiveStage": None,
                    "provenPrefix": 0,
                    "stopReason": "WORKER_EXCEPTION",
                },
            }
        )

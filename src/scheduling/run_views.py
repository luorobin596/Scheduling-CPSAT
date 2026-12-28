from datetime import UTC, datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import Field

from .contracts import Configuration, Payload
from .reporting import DEFAULT_REPORT_TEMPLATE_VERSION


class CreateGuestRun(Payload):
    turnstile_token: str | None = Field(default=None, max_length=2048)
    configuration: Configuration
    accept_missing_requests: bool = Field(default=False, strict=True)
    confirmed_missing_staff_ids: list[UUID] = Field(default_factory=list)
    seed: int = Field(default=0, strict=True)
    budget_ms: int | None = Field(default=None, strict=True, gt=0)
    mode: Literal["COMFORT"] | None = None


def _format_report_summary(report: dict[str, Any]) -> dict[str, Any]:
    rid = report["reportId"]
    return {
        "reportId": rid,
        "resultId": report["resultId"],
        "runId": report["runId"],
        "configurationId": report["configurationId"],
        "month": report["month"],
        "templateVersion": report["templateVersion"],
        "dataState": report["dataState"],
        "htmlState": report["htmlState"],
        "pdfState": report["pdfState"],
        "hasHtml": bool(report.get("hasHtml", report["htmlState"] == "READY")),
        "hasPdf": bool(report.get("hasPdf", report["pdfState"] == "READY")),
        "pdfSize": report.get("pdfSize"),
        "error": report.get("error"),
        "createdAt": report.get("createdAt"),
        "htmlUrl": f"/api/reports/{rid}",
        "printUrl": f"/api/reports/{rid}?print=1",
    }


def _compute_elapsed_ms(run: dict[str, Any], progress: dict[str, Any]) -> int:
    raw = progress.get("elapsedMs")
    raw_ms = raw if isinstance(raw, int) and not isinstance(raw, bool) and raw >= 0 else None
    wall_ms: int | None = None
    started_at = run.get("startedAt")
    if started_at:
        try:
            start_dt = datetime.fromisoformat(started_at)
            end_dt = datetime.fromisoformat(run["finishedAt"]) if run.get("finishedAt") else datetime.now(UTC)
            wall_ms = max(0, int((end_dt - start_dt).total_seconds() * 1000))
        except ValueError:
            wall_ms = None
    if run.get("jobState") in ("RUNNING", "INTERRUPTED"):
        if raw_ms is not None and wall_ms is not None:
            return max(raw_ms, wall_ms)
        return wall_ms if wall_ms is not None else (raw_ms or 0)
    if raw_ms is not None:
        return raw_ms
    return wall_ms if wall_ms is not None else 0


def _format_run_summary(run: dict[str, Any]) -> dict[str, Any]:
    progress = run.get("progress") or {}
    solver_info = progress.get("solverInfo")
    if solver_info is None and run.get("normalSnapshot"):
        solver_info = run["normalSnapshot"].get("solverInfo")
    proven_prefix = progress.get("provenPrefix", 0)
    if not isinstance(proven_prefix, int) or isinstance(proven_prefix, bool):
        proven_prefix = 0
    return {
        "runId": run["runId"],
        "configurationId": run["configurationId"],
        "month": run["month"],
        "mode": run["mode"],
        "seed": run["seed"],
        "budgetMs": run["budgetMs"],
        "effectiveBudgetMs": run["budgetMs"],
        "jobState": run["jobState"],
        "outcome": run["outcome"],
        "phase": progress.get("phase") or run["jobState"],
        "elapsedMs": _compute_elapsed_ms(run, progress),
        "attemptNumber": int(progress.get("attemptNumber", 0) or 0),
        "objectiveStage": progress.get("objectiveStage"),
        "provenPrefixLength": proven_prefix,
        "stopReason": progress.get("stopReason"),
        "solverInfo": solver_info,
        "hasNormalCheckpoint": bool(run["hasNormalCheckpoint"]),
        "hasFinalSolution": bool(run["hasFinalSolution"]),
        "resultId": run["resultId"],
        "createdAt": run["createdAt"],
        "startedAt": run["startedAt"],
        "finishedAt": run["finishedAt"],
        "statusUrl": f"/api/runs/{run['runId']}",
    }


def _format_run_view(
    run: dict[str, Any],
    *,
    store: Any,
    scope: str,
    queue_ahead: int | None = None,
    queue_tier: str | None = None,
) -> dict[str, Any]:
    progress = run.get("progress") or {}
    summary = _format_run_summary(run)
    input_snapshot = run.get("inputSnapshot") or {}
    has_final = bool(run["hasFinalSolution"])
    solution = (
        {
            "normal": run.get("normalSnapshot"),
            "final": run.get("finalSnapshot"),
            "validation": run.get("validation"),
        }
        if has_final
        else None
    )
    report_summary = None
    if has_final and run.get("resultId"):
        default_rep = store.get_report_by_result(
            scope, run["resultId"], template_version=DEFAULT_REPORT_TEMPLATE_VERSION
        )
        if default_rep is not None:
            report_summary = _format_report_summary(default_rep)

    return {
        **summary,
        "queueAhead": queue_ahead,
        "queueTier": queue_tier,
        "inputHash": run["inputHash"],
        "normalHash": run["normalHash"],
        "finalHash": run["finalHash"],
        "finalizedAt": run["finalizedAt"],
        "error": run["error"],
        "diagnostics": list(progress.get("diagnostics") or []),
        "missingRequestsConfirmation": input_snapshot.get("missingRequestsConfirmation"),
        "inputSnapshot": input_snapshot,
        "solution": solution,
        "report": report_summary,
    }

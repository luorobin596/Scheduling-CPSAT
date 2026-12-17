"""Versioned report generation and snapshot-bound HTML retry service (D-API-01/09).

Zero OR-Tools and zero Playwright imports. Every report and retry operation is strictly bound
to its immutable (result_id, template_version) and frozen report data — never querying a
"latest" run and never triggering a new scheduling run.
"""

from __future__ import annotations

from collections.abc import Sequence
import logging
from typing import Any, get_args
from uuid import UUID

from .reporting import (
    DEFAULT_REPORT_TEMPLATE_VERSION,
    ReportTemplateVersion,
    build_report_data,
    render_report_html,
)
from .repository import Conflict, NotFound, Repository

logger = logging.getLogger(__name__)

SUPPORTED_REPORT_TEMPLATE_VERSIONS = frozenset(get_args(ReportTemplateVersion))


class ReportService:
    """Coordinates frozen report creation (data -> html), snapshot-bound retry, and startup recovery."""

    def __init__(self, repository: Any) -> None:
        self.repository = repository
        self.last_recovery: dict[str, list[str]] | None = None

    def start(self) -> dict[str, list[str]]:
        """Recover stale BUILDING report artifacts to PENDING on startup."""
        if hasattr(self.repository, "recover_reports_on_startup"):
            self.last_recovery = self.repository.recover_reports_on_startup()
        else:
            self.last_recovery = {"requeuedHtmlReportIds": []}
        return self.last_recovery

    def stop(self) -> None:
        """No-op hook retained for uniform service lifecycle management."""
        return None

    def ensure_report_for_run(
        self,
        scope: str,
        run_id: str | UUID,
        *,
        template_version: str = DEFAULT_REPORT_TEMPLATE_VERSION,
    ) -> dict[str, Any]:
        """Ensure a versioned frozen HTML report exists for this specific finalized run."""
        if template_version not in SUPPORTED_REPORT_TEMPLATE_VERSIONS:
            raise ValueError(f"Unsupported template_version: {template_version!r}")

        run = self.repository.get_run(scope, run_id)
        if run is None:
            raise NotFound("RUN_NOT_FOUND")
        if not (
            run.get("hasFinalSolution")
            and run.get("resultId")
            and run.get("normalSnapshot") is not None
            and run.get("finalSnapshot") is not None
        ):
            raise Conflict("RESULT_NOT_FINALIZED")

        result_id = str(run["resultId"])
        existing = self.repository.get_report_by_result(
            scope, result_id, template_version=template_version, include_html=True
        )
        if existing is not None:
            return self._advance_pending_artifacts(scope, existing)

        report_data = build_report_data(run, template_version=template_version)
        html_error: dict[str, Any] | None = None
        html_content: str | None = None
        html_state = "READY"
        try:
            html_content = render_report_html(report_data)
        except Exception as exc:
            html_state = "FAILED"
            html_error = {"html": {"code": "HTML_RENDER_FAILED", "message": str(exc)}}

        try:
            created = self.repository.create_report(
                scope,
                result_id=result_id,
                data=report_data,
                template_version=template_version,
                data_state="READY",
                html=html_content if html_state == "READY" else None,
                html_state=html_state,
                pdf_state="PENDING",
                error=html_error,
            )
        except Conflict as exc:
            if exc.code != "REPORT_ALREADY_EXISTS":
                raise
            raced = self.repository.get_report_by_result(
                scope, result_id, template_version=template_version, include_html=True
            )
            if raced is None:
                raise
            return self._advance_pending_artifacts(scope, raced)

        return self._strip_heavy_fields(created)

    def retry_report_artifacts(
        self,
        scope: str,
        report_id: str | UUID,
        *,
        artifacts: Sequence[str] | None = None,
    ) -> dict[str, Any]:
        """Rebuild FAILED or PENDING HTML strictly from this report's frozen data snapshot."""
        requested = tuple(artifacts) if artifacts is not None else ("html",)
        valid_targets = {"html"}
        if not requested or any(a not in valid_targets for a in requested):
            raise ValueError("artifacts must be a non-empty subset of ('html',)")

        report = self.repository.get_report(scope, report_id, include_html=True)
        if report is None:
            raise NotFound("REPORT_NOT_FOUND")
        if report["dataState"] != "READY":
            raise Conflict("REPORT_DATA_NOT_READY")

        rid = str(report["reportId"])
        result_id = str(report["resultId"])

        if "html" in requested and report["htmlState"] in ("PENDING", "FAILED"):
            report, _ = self._render_html_from_frozen_data(
                scope, rid, result_id, report["data"], allowed_from=("PENDING", "FAILED")
            )

        return self._strip_heavy_fields(report)

    def _advance_pending_artifacts(
        self,
        scope: str,
        report: dict[str, Any],
    ) -> dict[str, Any]:
        rid = str(report["reportId"])
        result_id = str(report["resultId"])
        current = report

        if current["htmlState"] == "PENDING" and current["dataState"] == "READY":
            current, _ = self._render_html_from_frozen_data(
                scope, rid, result_id, current["data"], allowed_from=("PENDING",)
            )
        return self._strip_heavy_fields(current)

    def _render_html_from_frozen_data(
        self,
        scope: str,
        report_id: str,
        result_id: str,
        frozen_data: dict[str, Any],
        *,
        allowed_from: Sequence[str],
    ) -> tuple[dict[str, Any], str | None]:
        try:
            self.repository.update_report_artifact(
                scope,
                report_id,
                artifact="html",
                state="BUILDING",
                expected_result_id=result_id,
                expected_states=allowed_from,
            )
        except Conflict:
            latest = self.repository.get_report(scope, report_id, include_html=True)
            if latest is None:
                raise NotFound("REPORT_NOT_FOUND")
            return latest, latest.get("html")

        try:
            html_content = render_report_html(frozen_data)
        except Exception as exc:
            logger.warning("HTML render failed for report %s (result %s): %s", report_id, result_id, exc)
            try:
                failed = self.repository.update_report_artifact(
                    scope,
                    report_id,
                    artifact="html",
                    state="FAILED",
                    error={"code": "HTML_RENDER_FAILED", "message": str(exc)},
                    expected_result_id=result_id,
                    expected_states=("BUILDING",),
                )
                return failed, None
            except Conflict:
                latest = self.repository.get_report(scope, report_id, include_html=True)
                if latest is None:
                    raise NotFound("REPORT_NOT_FOUND")
                return latest, latest.get("html")

        try:
            updated = self.repository.update_report_artifact(
                scope,
                report_id,
                artifact="html",
                state="READY",
                content=html_content,
                expected_result_id=result_id,
                expected_states=("BUILDING",),
            )
            return updated, html_content
        except Conflict:
            latest = self.repository.get_report(scope, report_id, include_html=True)
            if latest is None:
                raise NotFound("REPORT_NOT_FOUND")
            return latest, latest.get("html")

    @staticmethod
    def _strip_heavy_fields(report: dict[str, Any]) -> dict[str, Any]:
        cleaned = dict(report)
        cleaned.pop("html", None)
        cleaned.pop("pdfBytes", None)
        return cleaned

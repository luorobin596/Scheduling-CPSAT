"""Versioned report generation, background PDF rendering, and snapshot-bound retry service (D-API-01/09/10).

Zero OR-Tools imports. Every report and retry operation is strictly bound to its immutable
(result_id, template_version) and frozen report data/HTML — never querying a "latest" run
and never triggering a new scheduling run.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
import logging
import threading
from typing import Any, get_args
from uuid import UUID

from .reporting import (
    DEFAULT_REPORT_TEMPLATE_VERSION,
    ReportRenderError,
    ReportTemplateVersion,
    build_report_data,
    render_html_to_pdf,
    render_report_html,
)
from .repository import Conflict, NotFound, Repository

logger = logging.getLogger(__name__)

SUPPORTED_REPORT_TEMPLATE_VERSIONS = frozenset(get_args(ReportTemplateVersion))


class ReportService:
    """Coordinates frozen report creation, background PDF rendering, retry, and startup recovery."""

    def __init__(
        self,
        repository: Repository,
        *,
        pdf_renderer: Callable[[str], bytes] | None = None,
        max_workers: int = 2,
    ) -> None:
        self.repository = repository
        self._pdf_renderer = pdf_renderer or render_html_to_pdf
        self._max_workers = max(1, int(max_workers))
        self._lock = threading.Lock()
        self._executor: ThreadPoolExecutor | None = None
        self._stopping = False
        self.last_recovery: dict[str, list[str]] | None = None

    def start(self) -> dict[str, list[str]]:
        """Recover stale BUILDING report artifacts to PENDING and start background worker pool."""
        with self._lock:
            self._stopping = False
            if self._executor is None:
                self._executor = ThreadPoolExecutor(
                    max_workers=self._max_workers,
                    thread_name_prefix="scheduling-report",
                )
        self.last_recovery = self.repository.recover_reports_on_startup()
        return self.last_recovery

    def stop(self) -> None:
        """Stop accepting new background renders and wait for in-flight PDF renders to finish."""
        with self._lock:
            self._stopping = True
            executor = self._executor
            self._executor = None
        if executor is not None:
            executor.shutdown(wait=True, cancel_futures=False)

    def _is_stopping(self) -> bool:
        with self._lock:
            return self._stopping

    def _submit_background(self, fn: Callable[..., Any], *args: Any) -> bool:
        """Enqueue a background task atomically under lock; returns False if stopping."""
        with self._lock:
            if self._stopping:
                return False
            if self._executor is None:
                self._executor = ThreadPoolExecutor(
                    max_workers=self._max_workers,
                    thread_name_prefix="scheduling-report",
                )
            try:
                self._executor.submit(fn, *args)
            except RuntimeError:
                return False
            return True

    def ensure_report_for_run(
        self,
        scope: str,
        run_id: str | UUID,
        *,
        template_version: str = DEFAULT_REPORT_TEMPLATE_VERSION,
        background_pdf: bool = True,
    ) -> dict[str, Any]:
        """Ensure a versioned report exists for this specific finalized run and schedule PDF rendering."""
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
            return self._advance_pending_artifacts(scope, existing, background_pdf=background_pdf)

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
            return self._advance_pending_artifacts(scope, raced, background_pdf=background_pdf)

        if html_state == "READY" and html_content is not None:
            return self._trigger_pdf_render(
                scope,
                created["reportId"],
                result_id,
                html_content,
                allowed_from=("PENDING",),
                background=background_pdf,
            )
        return created

    def retry_report_artifacts(
        self,
        scope: str,
        report_id: str | UUID,
        *,
        artifacts: Sequence[str] | None = None,
        background_pdf: bool = True,
    ) -> dict[str, Any]:
        """Rebuild FAILED or PENDING HTML/PDF strictly from this report's frozen data/HTML snapshot."""
        requested = tuple(artifacts) if artifacts is not None else ("html", "pdf")
        valid_targets = {"html", "pdf"}
        if not requested or any(a not in valid_targets for a in requested):
            raise ValueError("artifacts must be a non-empty subset of ('html', 'pdf')")

        report = self.repository.get_report(scope, report_id, include_html=True)
        if report is None:
            raise NotFound("REPORT_NOT_FOUND")
        if report["dataState"] != "READY":
            raise Conflict("REPORT_DATA_NOT_READY")

        rid = str(report["reportId"])
        result_id = str(report["resultId"])
        html_content = report.get("html")

        if "html" in requested and report["htmlState"] in ("PENDING", "FAILED"):
            report, html_content = self._render_html_from_frozen_data(
                scope, rid, result_id, report["data"], allowed_from=("PENDING", "FAILED")
            )

        if "pdf" in requested and report["pdfState"] in ("PENDING", "FAILED"):
            if report["htmlState"] != "READY" or not html_content:
                refreshed = self.repository.get_report(scope, rid, include_html=True)
                if refreshed is None:
                    raise NotFound("REPORT_NOT_FOUND")
                report = refreshed
                html_content = refreshed.get("html")
            if report["htmlState"] == "READY" and html_content:
                report = self._trigger_pdf_render(
                    scope,
                    rid,
                    result_id,
                    html_content,
                    allowed_from=("PENDING", "FAILED"),
                    background=background_pdf,
                )
        return self._strip_heavy_fields(report)

    def _advance_pending_artifacts(
        self,
        scope: str,
        report: dict[str, Any],
        *,
        background_pdf: bool,
    ) -> dict[str, Any]:
        rid = str(report["reportId"])
        result_id = str(report["resultId"])
        html_content = report.get("html")
        current = report

        if current["htmlState"] == "PENDING" and current["dataState"] == "READY":
            current, html_content = self._render_html_from_frozen_data(
                scope, rid, result_id, current["data"], allowed_from=("PENDING",)
            )
        if current["htmlState"] == "READY" and html_content and current["pdfState"] == "PENDING":
            current = self._trigger_pdf_render(
                scope,
                rid,
                result_id,
                html_content,
                allowed_from=("PENDING",),
                background=background_pdf,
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

    def _trigger_pdf_render(
        self,
        scope: str,
        report_id: str,
        result_id: str,
        frozen_html: str,
        *,
        allowed_from: Sequence[str],
        background: bool,
    ) -> dict[str, Any]:
        if background and self._is_stopping():
            latest = self.repository.get_report(scope, report_id)
            if latest is None:
                raise NotFound("REPORT_NOT_FOUND")
            return latest

        # Atomically claim PENDING/FAILED -> BUILDING before dispatching to avoid duplicate concurrent renders.
        try:
            claimed = self.repository.update_report_artifact(
                scope,
                report_id,
                artifact="pdf",
                state="BUILDING",
                expected_result_id=result_id,
                expected_states=allowed_from,
            )
        except Conflict:
            latest = self.repository.get_report(scope, report_id)
            if latest is None:
                raise NotFound("REPORT_NOT_FOUND")
            return latest

        if background:
            submitted = self._submit_background(self._finish_pdf_render, scope, report_id, result_id, frozen_html)
            if not submitted:
                # Shutdown raced after claiming BUILDING: roll back cleanly to PENDING so it is never orphaned.
                try:
                    return self.repository.update_report_artifact(
                        scope,
                        report_id,
                        artifact="pdf",
                        state="PENDING",
                        expected_result_id=result_id,
                        expected_states=("BUILDING",),
                    )
                except (Conflict, NotFound):
                    latest = self.repository.get_report(scope, report_id)
                    if latest is None:
                        raise NotFound("REPORT_NOT_FOUND")
                    return latest
            return claimed

        self._finish_pdf_render(scope, report_id, result_id, frozen_html)
        latest = self.repository.get_report(scope, report_id)
        if latest is None:
            raise NotFound("REPORT_NOT_FOUND")
        return latest

    def _finish_pdf_render(self, scope: str, report_id: str, result_id: str, frozen_html: str) -> None:
        try:
            pdf_bytes = self._pdf_renderer(frozen_html)
            if not isinstance(pdf_bytes, (bytes, bytearray)) or not bytes(pdf_bytes).startswith(b"%PDF-"):
                raise ReportRenderError("PDF renderer returned invalid PDF bytes")
            self.repository.update_report_artifact(
                scope,
                report_id,
                artifact="pdf",
                state="READY",
                content=bytes(pdf_bytes),
                expected_result_id=result_id,
                expected_states=("BUILDING",),
            )
        except Exception as exc:
            logger.warning("PDF render failed for report %s (result %s): %s", report_id, result_id, exc)
            try:
                self.repository.update_report_artifact(
                    scope,
                    report_id,
                    artifact="pdf",
                    state="FAILED",
                    error={"code": "PDF_RENDER_FAILED", "message": str(exc)},
                    expected_result_id=result_id,
                    expected_states=("BUILDING",),
                )
            except (Conflict, NotFound):
                pass

    @staticmethod
    def _strip_heavy_fields(report: dict[str, Any]) -> dict[str, Any]:
        cleaned = dict(report)
        cleaned.pop("html", None)
        cleaned.pop("pdfBytes", None)
        return cleaned

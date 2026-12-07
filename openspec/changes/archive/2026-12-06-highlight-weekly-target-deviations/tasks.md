# Tasks

## 1. Report Data & HTML/PDF Template (`report-3`)

- [x] 1.1 Update `src/scheduling/reporting.py` to add `report-3` as `DEFAULT_REPORT_TEMPLATE_VERSION` (`Literal["report-1", "report-2", "report-3"]`), highlight `actual != target` in red (`gap-highlight`) for `晚`/`AC`/`早` in Table 3-1, include both under-target (`-N`) and over-target (`+N`) items in `weeklyTargets.softTargetGaps` (Table 3-2) for `report-3` while preserving legacy `report-1` and `report-2` rendering under `StrictUndefined`; add/update tests in `tests/test_render_version_reports.py` covering under-target, over-target (`+N`), exact-match green banner, and legacy `report-1`/`report-2` compatibility, and verify `uv run pytest tests/test_render_version_reports.py` passes.

## 2. Email HTML Body Alignment & Full Verification

- [x] 2.1 Update `src/scheduling/mail.py` section 三 so the email HTML body renders signed deviation differences (`-N` / `+N`) and updated deviation heading/banner matching `report-3` while remaining `StrictUndefined`-safe for legacy payloads; add/update email rendering assertions in `tests/test_deliver_selected_report.py` and verify `uv run pytest tests/test_render_version_reports.py tests/test_deliver_selected_report.py tests/test_report_deliveries.py` passes.

## Workflow follow-up

- Sync `specs/schedule-view/spec.md` and archive `2026-12-06-highlight-weekly-target-deviations` after review.

# Design

## Context

See `proposal.md` (Why).

Currently:
- `src/scheduling/reporting.py` supports `ReportTemplateVersion = Literal["report-1", "report-2"]` with `DEFAULT_REPORT_TEMPLATE_VERSION = "report-2"`. Frozen reports in SQLite are keyed by `(result_id, template_version)` (`report_store.py`).
- In `build_report_data`, `weeklyTargets.rows[*].weeks[*]` stores `lateDeficit`, `acDeficit`, `earlyDeficit` (`max(0, target - actual)`), and `weeklyTargets.softTargetGaps` only appends entries where `act_val < tgt_val`.
- `_REPORT_HTML_TEMPLATE` (rendered with Jinja2 `StrictUndefined`) highlights only `w.*Deficit > 0` in Table 3-1 and renders `-{{ gap.deficit }}` in Table 3-2.
- `src/scheduling/mail.py` renders `weeklyTargets.softTargetGaps` in section 三 of the email HTML body using `-{{ gap.deficit }}`.

## Goals / Non-Goals

**Goals:**
- Introduce `report-3` as `DEFAULT_REPORT_TEMPLATE_VERSION` (`Literal["report-1", "report-2", "report-3"]`) so existing frozen `report-1` / `report-2` rows stay immutable while any run generates the new deviation-aligned `report-3`.
- Highlight `actual != target` (both under-target and over-target) in red (`gap-highlight`) for all three metrics (`晚`, `AC`, `早`) in `report-3` Table 3-1.
- Align `weeklyTargets.softTargetGaps` (Table 3-2 + email HTML body) 1:1 with Table 3-1's red highlights by collecting all entries with `actual != target`, showing `-N` for under-target and `+N` for over-target.
- Preserve 100% backward-compatible rendering of legacy frozen `report-1` and `report-2` JSON payloads under Jinja2 `StrictUndefined`.

**Non-Goals:**
- Do NOT change solver objectives, scoring, SQLite schema, or `reportSchemaVersion`.
- Do NOT mutate existing frozen `report-1` or `report-2` rows in SQLite.

## Decisions

### 1. Bump `DEFAULT_REPORT_TEMPLATE_VERSION` from `"report-2"` to `"report-3"`
- **Choice**: Extend `ReportTemplateVersion = Literal["report-1", "report-2", "report-3"]` and set `DEFAULT_REPORT_TEMPLATE_VERSION = "report-3"`.
- **Rationale**: Mirrors commit `5a8551b` (`report-1` → `report-2`). Because `report_store.py` caches frozen reports by `(result_id, template_version)`, bumping to `report-3` ensures existing runs immediately generate the updated deviation-highlighted report without mutating previously frozen `report-2` artifacts.
- **Template gating**:
  - `report-1`: legacy week headers, no boundary shading, under-target only (`actual < target`).
  - `report-2`: week date ranges + boundary shading, under-target only (`actual < target`).
  - `report-3`: week date ranges + boundary shading + two-sided (`actual != target`) red highlights and aligned signed deviation list (`-N` / `+N`).

### 2. Backward-Compatible JSON Shape & `StrictUndefined`-Safe Jinja2
- In `build_report_data`:
  - Keep existing keys (`lateDeficit`, `acDeficit`, `earlyDeficit`, `softTargetGaps`, and `deficit` on each gap item).
  - For `report-3`, include `lateExcess`/`acExcess`/`earlyExcess` (`max(0, actual - target)`) and collect every `(late, ac, early)` where `act_val != tgt_val` into `softTargetGaps` with `deficit = max(0, tgt_val - act_val)`, `excess = max(0, act_val - tgt_val)`, and `delta = act_val - tgt_val`.
- In both `_REPORT_HTML_TEMPLATE` (`reporting.py`) and `_EMAIL_HTML_TEMPLATE` (`mail.py`):
  - Compute signed diff in template from always-present fields (`{% set diff = gap.actual - gap.target %}`) and format `+{{ diff }}` when `diff > 0` else `{{ diff }}` (`-N`).
  - Highlight in Table 3-1 for `report-3` using `w.lateActual != w.lateTarget`, `w.acActual != w.acTarget`, `w.earlyActual != w.earlyTarget` (while legacy `report-1`/`report-2` keep `w.*Deficit > 0`).
  - This guarantees legacy frozen `report-1`/`report-2` JSON stored in SQLite (which lack `excess`/`delta` keys) renders with zero `StrictUndefined` errors.

## Risks / Trade-offs

- **Existing tests asserting `templateVersion == "report-2"` or heading text `"未達軟目標"`**:
  - `tests/test_render_version_reports.py` asserts `data["templateVersion"] == "report-2"` and `"未達軟目標" in html`. → Update expected default template version to `"report-3"`, include `"未達軟目標／超標"` in `report-3` wording (or update assertions explicitly), and keep dedicated legacy checks for `report-1` and `report-2`.
- **SQLite lookups of default report in `_format_run_view`**:
  - `api.py` automatically reads `DEFAULT_REPORT_TEMPLATE_VERSION`, so existing runs with only `report-2` will offer generating `report-3` cleanly while `GET /api/reports/{oldReportId}` continues serving legacy `report-1`/`report-2`.

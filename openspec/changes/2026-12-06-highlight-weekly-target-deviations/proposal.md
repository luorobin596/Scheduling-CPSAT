# Proposal

## Why

目前報告的「三、完整週班型目標」區塊（表格 3-1 與明細表 3-2）僅在「實際 < 目標」（少排）時標示紅字並列入明細；當員工實際天數超過個人調整後目標（例如 `AC 2/1`、`晚 4/3`、`早 3/2`）時，不僅表格 3-1 沒有醒目標示，明細表 3-2 甚至會顯示綠色「無缺口」橫幅，造成管理者無法一眼核對超標偏差。

## What Changes

- 新增預設報告範本版本 `report-3`（同時保留既有 `report-1` 與 `report-2` 的凍結重現相容性）。
- 在 `report-3` 的「三、完整週班型目標」表格 3-1 中，凡晚班、AC、早班任一項滿足 `實際 != 目標`（少排或超排），皆以紅字（`gap-highlight`）醒目標示。
- 使明細表 3-2（`weeklyTargets.softTargetGaps`，同時涵蓋 HTML/PDF 報告與郵件 HTML 內文）與表格 3-1 紅字完全對齊：同時收錄少排（差額顯示 `-N`）與超標（差額顯示 `+N`），僅於全部週次與班型皆精準等於目標時才顯示綠色無偏差橫幅。
- 補齊 `report-3` 資料結構、HTML/PDF 渲染、郵件內文與舊版 `report-1`/`report-2` 相容性測試。

## Capabilities

### New Capabilities

（無新增能力；僅擴充既有報告呈現規格。）

### Modified Capabilities

- `schedule-view`: 更新 `UI-REQ-018`「合法班表未達軟目標」驗收情境，明確規範當某人某週實際達成少於或超過個人調整後週目標（`實際 != 目標`）時，週班型總表皆應標紅字且與軟目標偏差明細完全對齊（少排標 `-N`、超標標 `+N`）。

## Impact

- 規格：[openspec/specs/schedule-view/spec.md](../../../specs/schedule-view/spec.md)（`UI-REQ-018`）
- 報告建構與 HTML/PDF 渲染：[src/scheduling/reporting.py](../../../../src/scheduling/reporting.py)
- 郵件 HTML 內文渲染：[src/scheduling/mail.py](../../../../src/scheduling/mail.py)
- 報告測試與寄送測試：[tests/test_render_version_reports.py](../../../../tests/test_render_version_reports.py)、[tests/test_deliver_selected_report.py](../../../../tests/test_deliver_selected_report.py)
- 不影響排班演算法、SQLite schema，且保留 `report-1`、`report-2` 既有凍結報告的向後相容渲染。

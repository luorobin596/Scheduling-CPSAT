# 後端多情境排班運算能力測試矩陣

## Why

現行測試主要涵蓋小型人工驗證與單一診所（2026-12、骨科每班 3 人、5 位正職）的驗收流程，尚缺乏跨人力規模、休假異質性、多職務代班、營業結構、政策週目標與極端邊界的系統性後端測試矩陣，難以量化評估 CP-SAT 排班引擎在不同診所參數下的穩定性、公平性、週目標達成度與診斷品質。

## What Changes

1. 定義涵蓋 A～F 六大群組（共 26 個子情境）的後端兩階段運算測試矩陣（正常班 19 層字典序最佳化＋動態回補＋獨立驗證）。
2. 修正週目標政策對照情境（E1），確保 `acTarget + otherLateTarget + earlyTarget <= len(applicableWeekdays)`（週一～五合計不得超過 5 天）。
3. 建立獨立測試分支與可重複執行的後端 pytest 測試套件（`tests/test_backend_scenario_matrix.py`）及結構化報表輸出，執行完整測試並記錄證據。

## Out of Scope

- 不涉及前端 UI、API 路由、SQLite 持久化、HTML／PDF 報告渲染與 SMTP 郵件寄送。
- 不修改現有正式排班演算法規則；若測試揭露引擎限制或診斷缺口，僅如實記錄於測試報告中供後續提案評估。
- 不涵蓋 `release-scope` 所列尚未開放之模式（時數達標型、跨月銜接、每週固定休診超過週末）。

## Capabilities

### New Capabilities

本次不新增獨立產品能力，屬於後端運算核心的驗證與壓測擴充。

### Modified Capabilities

- `comfort-scheduling`：補充後端多情境矩陣驗證需求（`CPF-REQ-028`）與對應驗收情境，要求引擎於各類合法診所參數變動下維持兩階段獨立驗證通過、公平性與週目標可觀測，並於無解／不可行邊界安全拒絕且不誤交付。

## Impact

- 新增 `tests/test_backend_scenario_matrix.py`（後端純運算測試，直接呼叫 `solve_full_month`、`violations`、`score` 與 `Configuration`）。
- 測試於獨立分支執行，不影響 `main` 分支既有功能與既有測試集。

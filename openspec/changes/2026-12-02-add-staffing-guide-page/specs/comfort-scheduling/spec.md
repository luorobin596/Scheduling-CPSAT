# comfort-scheduling Specification（Delta：人數建議對照表可排保證）

## ADDED Requirements

### Requirement: CPF-REQ-032 人數建議對照表可排保證回歸驗證

對照表所列每一組「每節需求人數 N 與建議正職人數 P」於頁面明載之適用前提（標準營業結構、固定 4 小時班別、單日同時全休 ≤ `P - 2`）下，後端運算核心 SHALL 100% 可排出通過獨立驗證之合法月班表（含 0 休假基準與安全休假案例）。

#### Scenario: CPF-AC-032 表內全部 9 組建議人數皆通過 0 休假與安全休假可排驗證

- **WHEN** 執行 `tests/test_staffing_guide_guarantee.py` 針對表內 9 組 `(N, P)` 分別測試 0 休假與符合安全上限之隨機休假
- **THEN** 全數案例皆回傳 `OPTIMAL` 或 `FEASIBLE`，獨立 `violations == []` 且分數重算一致。

# 優化第 4 層精確比例離散度（L04）於異質容量下之收斂效能

## Why

[後端多情境矩陣實測](../2026-12-01-backend-scenario-matrix-testing/matrix-report.md)顯示：當 5 位以上正職請假天數各不相同（如 B1：0/5/7/9/12 天）時，L01–L03 合計僅需 2.3 秒即證完最優，但 L04（`normal_ratio_dispersion`）因未在 L03 鎖定後縮緊差值與平方上界，又一律展開為 `BASE=1024` 進位 `carry` 鏈，導致 L04 耗盡 120 秒預算仍停在 `3/19` 層，並完全餓死後續 L05–L19（含所有週目標缺口層）。

## What Changes

本 change 屬對已封存之 [2026-11-27-optimize-month-fairness](../archive/2026-11-27-optimize-month-fairness/proposal.md) 的**數學等價效能優化**（不改變任何 19 層分數定義與獨立重算結果）：
1. L03 證完最優整數差 `S` 後，動態對每對 `(i, j)` 加上精確隱含界 `|diff_ij| <= S // scale_ij` 與 `square_ij <= max_abs_diff_ij²`。
2. 縮緊後上界在 CP-SAT 單一整數目標安全範圍內（`<= 10^14`）時，直接採單一線性加權平方和目標，避免不必要的 1024 進位 `carry` 鏈；超界才退回多數位分解。
3. 小範圍 `diff_ij²`（`|diff_ij| <= 64`）改用精確查表（`add_allowed_assignments`）取代鬆弛較差的乘法約束。

## Dependencies

- **前置條件（Prerequisites）**：
  - 已封存：[2026-11-27-optimize-month-fairness](../archive/2026-11-27-optimize-month-fairness/proposal.md)（19 層字典序與精確分數編碼）。
  - 基線證據：[2026-12-01-backend-scenario-matrix-testing](../2026-12-01-backend-scenario-matrix-testing/proposal.md)（提供 B1 60s/120s 瓶頸基線）。
- **被以下驗證 change 依賴（Downstream Dependents）**：
  - [2026-12-02-verify-pairwise-clinic-matrix](../2026-12-02-verify-pairwise-clinic-matrix/proposal.md)（Layer 2：成對參數矩陣驗證）。
  - [2026-12-02-verify-random-leave-fuzz](../2026-12-02-verify-random-leave-fuzz/proposal.md)（Layer 3：隨機休假模糊壓測）。

## Out of Scope

- 不更改 19 層字典序順序、精確分數數學定義或 `scoring.py` 重算規則。
- 不涉及無解診斷（另見 `2026-12-02-add-actionable-infeasibility-diagnostics`）、前端、API 或資料庫。

## Capabilities

### Modified Capabilities

- `comfort-scheduling`：新增 `CPF-REQ-029`（L04 精確比例離散度於異質容量下之數學等價收斂要求）。

## Impact

- 修改 `src/scheduling/exact_ratio.py`、`src/scheduling/solver.py`。
- 既有全部核心測試（`test_solver_oracle.py`、`test_month_optimization.py`、`test_scoring.py`、`test_backend_scenario_matrix.py`）須 100% 通過且分數精確一致。

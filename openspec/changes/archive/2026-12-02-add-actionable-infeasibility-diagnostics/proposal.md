# 新增單日名額超額與人力短缺之可行動無解診斷

## Why

[後端多情境矩陣實測](../2026-12-01-backend-scenario-matrix-testing/matrix-report.md)顯示：當診所設定因「某日可排名額少於必須上班之正職人數（例如 N=3 配 6 人在週六總名額僅 5）」或「少人力休假撞期致當日可用正職不足以涵蓋最低正職需求（例如 A2：N=2 配 3 人同日撞休）」而無解時，引擎僅回報籠統的 `HARD_CONSTRAINTS_INFEASIBLE` 且 `date=None, details={}`，無法指引管理者該調整哪一天的人力或排休。

## What Changes

本 change 為排班運算核心之**新增診斷功能**：
1. 新增兩類結構化診斷碼：`DAILY_CAPACITY_EXCEEDED_BY_STAFF` 與 `DAILY_STAFF_SHORTAGE_FOR_MINIMUM`，附帶具體 `date` 與量化 `details`（可用／必須上班人數、開放名額上限或最低需求）。
2. 於前置分析階段（`_pre_rest_independent_analysis`）先檢查零預排休即必然無解之單日人力短缺，短回路快速回報 `INFEASIBLE`。
3. 於預排休重試全數失敗時，彙整實際觸發之單日具體診斷回傳於 `diagnostics`，取代空白細節之籠統錯誤（保留未命中時的 `HARD_CONSTRAINTS_INFEASIBLE` 後備）。

## Dependencies

- **前置條件（Prerequisites）**：
  - 已封存：[2026-11-27-solve-legal-normal-month](../archive/2026-11-27-solve-legal-normal-month/proposal.md)（合法正常班與預排休組合重試）。
  - 基線證據：[2026-12-01-backend-scenario-matrix-testing](../2026-12-01-backend-scenario-matrix-testing/proposal.md)（提供 A2、F3a 籠統診斷實測基線）。
- **被以下驗證 change 依賴（Downstream Dependents）**：
  - [2026-12-02-verify-infeasible-boundary-diagnostics](../2026-12-02-verify-infeasible-boundary-diagnostics/proposal.md)（Layer 1：不可行邊界測試）。
  - [2026-12-02-verify-random-leave-fuzz](../2026-12-02-verify-random-leave-fuzz/proposal.md)（Layer 3：隨機休假壓測中遇不可行撞期之診斷驗證）。

## Out of Scope

- 不更改硬條件本身（仍維持 `CPF-REQ-004`、`CPF-REQ-006`、`CPF-REQ-020`），僅增強無解時之診斷資訊。
- 不涉及 L04 收斂優化（另見 `2026-12-02-optimize-ratio-dispersion-convergence`）、前端文案呈現或 API 路由變更。

## Capabilities

### Modified Capabilities

- `comfort-scheduling`：新增 `CPF-REQ-030`（單日名額超額與人力短缺之可行動無解診斷）。

## Impact

- 修改 `src/scheduling/normal.py`（單日供需前置分析與失敗診斷彙整）。
- 既有硬條件與預排休測試（`test_hard_constraints.py`、`test_rest.py`、`test_backend_scenario_matrix.py`）須維持 100% 通過。

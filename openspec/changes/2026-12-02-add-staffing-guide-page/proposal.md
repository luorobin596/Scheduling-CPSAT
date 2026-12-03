# 新增獨立「人數建議對照表」頁面與可排保證驗證

## Why

正職人數超過單日最低開放名額（例如週六總名額 `2N - 1`）或過少遇休假撞期時，排班會因硬條件衝突而無解。為協助其他診所管理者在填寫設定前快速掌握「每班需求人數 N」與「正職員工人數」的安全範圍，需於排班主頁之外提供獨立的「人數建議對照表」頁面，且表內所有建議組合皆須經自動化測試保證可排出合法班表。

## What Changes

1. **獨立前端頁面 `/staffing-guide`（`configuration-ui`）**：
   - 於頂部導覽列新增「人數建議」入口（`/staffing-guide`），與排班設定頁（`/settings`）及班表頁（`/schedules`）並列，不干擾主流程。
   - **區塊一｜標準診所建議人數對照表（N=2～6）**：清楚列出每節需求 N、週六名額（`2N - 1`）、保證可排上限、建議正職人數區間（供給約 80%～100%）、以及單日同時全天休安全上限，並明載適用前提。
   - **區塊二｜依目前診所設定即時試算**：自動讀取已保存設定（`GET /api/configuration`），依該診所實際營業日與各班上限／需求，即時計算該診所專屬的「單日名額硬上限」、「建議正職區間」與「目前設定正職人數是否超限／偏緊」提示。
2. **SPA 路由放行（`scheduling-service`）**：於 `src/scheduling/api.py` 補上 `/staffing-guide` 靜態頁面入口，支援直接重新整理。
3. **對照表可排保證自動化回歸測試（`comfort-scheduling`）**：新增 `tests/test_staffing_guide_guarantee.py`，以同一份對照表定義對每一列 `(N, 建議人數)` 執行「0 休假基準」與「符合安全休假上限之隨機休假」兩階段求解，驗證 100% 合法可排、獨立驗證 0 違規。

## Dependencies

- **前置條件（Prerequisites）**：
  - [2026-12-02-fix-shift-paid-minutes-to-240](../2026-12-02-fix-shift-paid-minutes-to-240/proposal.md)（首版固定每班 4 小時／240 分鐘）。
  - [2026-12-02-optimize-ratio-dispersion-convergence](../2026-12-02-optimize-ratio-dispersion-convergence/proposal.md)（L04 收斂強化）。
- **被以下 change 依賴（Downstream Dependents）**：無。

## Out of Scope

- 不修改排班演算法規則、SQLite 資料表結構或報告／寄送流程。
- 不因人數超出建議範圍而強制阻擋設定保存（設定頁仍由既有檢核與可行動無解診斷負責）。

## Capabilities

### Modified Capabilities

- `configuration-ui`：新增 `UI-REQ-018`（獨立人數建議對照表與依現況即時試算頁面）。
- `comfort-scheduling`：新增 `CPF-REQ-032`（人數建議對照表可排保證回歸驗證）。

## Impact

- 前端：新增 `web/src/StaffingGuide.tsx`、`web/src/staffingGuideData.ts`，更新 `web/src/App.tsx`。
- 後端：`src/scheduling/api.py` 新增 `/staffing-guide` SPA 路由。
- 測試：新增 `tests/test_staffing_guide_guarantee.py` 與 `tests/browser/test_staffing_guide.py`。

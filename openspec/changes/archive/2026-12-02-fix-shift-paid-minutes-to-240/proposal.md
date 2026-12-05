# 首版固定各班別為 4 小時（240 分鐘）且依起時間自動計算訖時間

## Why

[Layer 2 Pairwise 實測](../2026-12-02-verify-pairwise-clinic-matrix/proposal.md)與[Go/No-Go 報表](../2026-12-02-verify-multi-clinic-go-no-go/go-no-go-report.md)證明：當診所各班別計薪分鐘不一致（例如早 210／午 240／晚 270 分）且規模達 5～10 人時，工時最小公約數大幅細化，導致第 3、4 層精確比例最佳化收斂顯著變慢（中位數停在第 5 層）；反之在各班固定 4 小時（240 分鐘）下，4～8 人診所皆能穩定收斂至 `proven >= 16`。

為確保多診所網頁版上線初期的排班品質與收斂速度，首版將各班別時長與計薪統一固定為 **4 小時（240 分鐘）**，前端僅需輸入起時間即自動帶出訖時間（`startTime + 4 小時`），將「自訂各班不同計薪時數」移列未來擴充範圍。

## What Changes

1. **資料契約與後端驗證（`schedule-data`）**：保留 `shifts[].paidMinutes` 欄位以維持既有快照結構，但首版契約檢核強制要求每班 `paidMinutes == 240` 且 `endTime - startTime == 240` 分鐘（同日不跨午夜）。
2. **前端設定頁（`configuration-ui`）**：移除各班別獨立的「計薪時數」輸入框，於「班別與計薪」區統一唯讀顯示「每節固定 4 小時（240 分鐘）」；使用者輸入起時間（`startTime`）後自動計算並唯讀填入訖時間（`startTime + 4 小時`），若跨午夜（起時間晚於 `19:59`）則顯示錯誤並阻擋保存。
3. **版本範圍（`release-scope`）**：將「各班別自訂或非等長之班別時數與計薪」列為未來擴充項目。
4. **測試集同步**：更新前後端單元測試、契約測試與多情境矩陣測試（原 D3／Layer 2 非均等班長組改為驗證契約拒絕）。

## Dependencies

- **前置條件（Prerequisites）**：
  - [2026-12-02-verify-multi-clinic-go-no-go](../2026-12-02-verify-multi-clinic-go-no-go/proposal.md)（提供非均等班長收斂瓶頸的量化依據）。
- **被以下 change 依賴（Downstream Dependents）**：
  - 後續多診所網頁上線前之最終回歸與重新執行 Layer 2／Layer 4 Go/No-Go 驗證。

## Out of Scope

- 不修改 19 層公平性演算法本身（`solver.py` 與 `scoring.py` 仍保留一般化 `paid_minutes` 計算能力，以利未來版本重新開放）。
- 不涉及 SQLite schema migration、PDF 模板或寄送流程變更。

## Capabilities

### Modified Capabilities

- `configuration-ui`：更新 `UI-REQ-001`（固定 4 小時、移除計薪輸入框、輸入起時間自動算訖時間）。
- `schedule-data`：更新 `API-REQ-001`（首版強制每班 `paidMinutes == 240` 且 `endTime - startTime == 240`）。
- `comfort-scheduling`：於 `CPF-REQ-001` 補註首版輸入契約固定每節 240 分鐘（核心仍保留依 `paid_minutes` 累加之能力）。
- `release-scope`：新增未來擴充項目（自訂／非等長各班時數與計薪）。

## Impact

- 後端：`src/scheduling/contracts.py`
- 前端：`web/src/BusinessSettings.tsx`、`web/src/configuration.ts`（及前端建置產物）
- 測試：`tests/conftest.py`、`tests/test_contracts.py`、`tests/test_configuration.py`、`tests/test_month_optimization.py`、`tests/test_backend_scenario_matrix.py`、`tests/test_layer2_pairwise_matrix.py` 等

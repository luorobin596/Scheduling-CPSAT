# Tasks：首版固定每班 4 小時（240 分鐘）與自動計算訖時間

## 1. 後端契約驗證
- [x] 1.1 修改 `src/scheduling/contracts.py`：`Shift` 強制檢核 `paid_minutes == 240` 且 `end_time - start_time == 240`（同日不跨午夜），回報明確中文驗證錯誤。
- [x] 1.2 更新後端契約與既有測試 fixture（`tests/conftest.py`、`tests/test_contracts.py`、`tests/test_hard_constraints.py`、`tests/test_rest.py`、`tests/test_month_optimization.py`），190/190 後端單元與服務測試全數通過。

## 2. 前端設定頁與驗證
- [x] 2.1 修改 `web/src/BusinessSettings.tsx` 與 `web/src/configuration.ts`：移除各班計薪輸入框、顯示固定 4 小時唯讀說明、輸入起時間自動計算並唯讀填入訖時間（`+4 小時`），超過 `19:59` 提示跨午夜錯誤並阻擋保存。
- [x] 2.2 執行前端建置（`tsc --noEmit && vite build`）零錯誤，更新並執行 Playwright 瀏覽器測試（`tests/browser/test_business.py`、`tests/browser/test_coverage.py`）7/7 通過。

## 3. 多情境矩陣同步
- [x] 3.1 更新 `tests/test_backend_scenario_matrix.py`（D3 改驗證契約拒絕，通過）與 `tests/test_layer2_pairwise_matrix.py`（移除首版不支援之非均等班長維度）。

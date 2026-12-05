# 設計說明：首版固定每班 4 小時（240 分鐘）與自動計算訖時間（design.md）

## 1. 後端資料契約（`src/scheduling/contracts.py`）

- 定義常數 `FIXED_SHIFT_MINUTES = 240`。
- `Shift` 模型維持既有欄位（`shiftId`, `name`, `startTime`, `endTime`, `paidMinutes`），保持 SQLite 歷史快照與 API 結構 100% 相容。
- 新增驗證規則：
  1. `paid_minutes` 必須等於 `240`（否則回報 `首版每班計薪時數固定為 4 小時（240 分鐘）`）。
  2. `clock_minutes(end_time) - clock_minutes(start_time)` 必須等於 `240`（同日且不得跨午夜；即 `start_time` 最晚為 `19:59`，對應 `end_time = 23:59`）。
- 運算核心（`solver.py`, `scoring.py`, `backfill.py`）維持讀取 `shift.paid_minutes`，不硬編碼 `240`，保留未來版本開放不同班長的擴充性。

## 2. 前端設定頁（`web/src/BusinessSettings.tsx`, `web/src/configuration.ts`）

- 移除各班別的「計薪時數」輸入框與 `paidText` 狀態。
- 在「班別與計薪」區塊標題下方新增唯讀政策說明：「首版每班時長與計薪固定為 4 小時（240 分鐘）；輸入開始時間後自動計算結束時間。」
- 每個班別列顯示：
  - 班別名稱（可編輯）
  - 開始時間（`<input type="time">` 可編輯）
  - 結束時間（唯讀顯示／disabled `<input type="time">`，於變更開始時間時自動計算 `startTime + 240 分鐘`）
- **跨午夜處理**：
  - 若使用者輸入的 `startTime` 晚於 `19:59`（即 `clockMinutes(startTime) + 240 >= 1440`），將結束時間清空或標示無效，並於該班別顯示明確紅字錯誤「首版不支援跨午夜時段，開始時間最晚為 19:59」，同時阻擋提交保存。
- 新增班別或套用範本時，預設 `paidMinutes: 240`；送出保存前前端驗證（`validateConfiguration`）同步檢查 `paidMinutes === 240` 與 `clockMinutes(endTime) - clockMinutes(startTime) === 240`。

## 3. 既有測試與矩陣調整

- 既有使用 `paidMinutes: 180` / `181` 或非 4 小時起訖時間（如 `08:00–11:00`）的測試 fixture（如 `tests/conftest.py`、`tests/test_month_optimization.py`、`tests/test_contracts.py`、`tests/test_configuration.py`）統一調整為 4 小時（240 分鐘），並補上「非 240 分鐘／起訖差非 4 小時遭契約拒絕」之負向測試。
- `tests/test_backend_scenario_matrix.py` 的 D3（非均等班長）改為驗證契約明確拒絕；`tests/test_layer2_pairwise_matrix.py` 移除 `UNEVEN_210_240_270` 維度值（改測 `STD_240`、`SPECIAL_CLOSURE_1D`、`WEEKEND_BOTH_CLOSED`），並重新跑 Layer 2 與 Layer 4 確認 Go/No-Go 狀態。

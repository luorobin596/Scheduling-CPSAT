# schedule-data Specification（Delta：首版固定每班 4 小時契約檢核）

## MODIFIED Requirements

### Requirement: API-REQ-001 營業時段與固定四小時計薪契約

系統 SHALL 保留班別資料結構中之 `startTime`、`endTime` 與 `paidMinutes` 欄位，使用同日起訖時間判斷重疊並使用 `paidMinutes` 計算工時；首版資料契約 SHALL 強制要求每一班別之 `paidMinutes == 240` 且 `endTime - startTime == 240` 分鐘（同日不跨午夜），不符者於設定檢核階段拒絕。

#### Scenario: API-AC-001 拒絕非四小時計薪或起訖差非四小時之班別設定

- **WHEN** 請求提交某班別 `08:00–12:00` 但 `paidMinutes = 180`，或提交 `08:00–11:00`（時長 3 小時）
- **THEN** 契約驗證拒絕該設定並回傳具體中文欄位錯誤，不寫入資料庫亦不發起排班工作；提交 `08:00–12:00` 且 `paidMinutes = 240` 則通過檢核，並仍依起訖時間偵測與另一班 `11:30–15:30` 之時段重疊。

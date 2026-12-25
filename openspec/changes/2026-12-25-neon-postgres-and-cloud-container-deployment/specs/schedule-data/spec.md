# Spec Delta

## ADDED Requirements

### Requirement: API-REQ-018 Neon PostgreSQL 正式持久化儲存與相容工廠

系統 SHALL 支援以 `DATABASE_URL` 連接託管 PostgreSQL（初期規劃為 Neon，支援 SSL `sslmode=require` 與自動休眠喚醒短暫重試），完整承載帳號、工作空間、三層分離儲存（診所設定、當月排休、多版本排班與凍結快照）與報告等所有持久化表結構及等價外鍵／唯一／檢查約束，且與既有 SQLite 實作遵守相同資料契約。本機開發與快速單元測試未設定 `DATABASE_URL` 時 SHALL 維持支援 SQLite。

#### Scenario: 透過 DATABASE_URL 在 PostgreSQL 執行完整三層分離與跨帳號隔離契約

- **WHEN** 服務以 `DATABASE_URL=postgresql://...` 啟動，自動套用 PostgreSQL Schema 遷移後，對兩組帳號執行診所設定覆寫、當月排休覆寫、同月多版本排班、歷史快照讀回與帳號硬刪除
- **THEN** 所有 CRUD、外鍵隔離、唯一約束、交易回滾與帳號刪除行為與既定資料契約完全一致，服務重啟後資料完整保留且不寫入任何本機 SQLite 檔案。

#### Scenario: 處理 Neon Free 自動休眠冷啟連線

- **WHEN** 託管 Neon PostgreSQL 因閒置進入休眠，服務收到久未連線後的第一筆已登入請求
- **THEN** 連線池自動偵測失效連線並進行有上限之短暫重試喚醒，請求正常完成而不因單次閒置斷線直接失敗。

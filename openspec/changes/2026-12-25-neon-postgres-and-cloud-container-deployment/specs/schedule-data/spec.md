# Spec Delta

## MODIFIED Requirements

### Requirement: API-REQ-003 本機資料可於重啟後讀回（已核准）

系統 SHALL 透過持久化關聯式資料庫（本機開發與快速回歸採 SQLite，正式網站環境透過 `DATABASE_URL` 採託管 PostgreSQL）保存已登入工作空間（`ACCOUNT`）與相容模式工作空間（`LOCAL`）之診所設定、每月排休、排班版本與凍結報告（`data_json` 與列印友善 `html`，並保留舊有 `pdf_state`／`pdf_bytes` 欄位向下相容但不再生產新 `pdf_bytes`），使管理者在服務重啟或跨次登入後取得原資料；同時 MUST 保證未登入訪客的設定、排休、排班結果與報告不寫入任何持久化資料庫。

#### Scenario: API-AC-003 關閉應用後取回月班表

- **WHEN** 已登入管理者完成一版排班，關閉服務後重新啟動並以同一帳號存取
- **THEN** 無論持久化後端為本機 SQLite 或正式託管 PostgreSQL，皆能讀到該工作空間唯一一份診所設定、對應月份之當月排休，以及各歷史版本之班表與凍結 HTML 報告，且各項引用均屬該工作空間。

#### Scenario: 重啟後以舊版報告查核附件及寄送

- **WHEN** 同一已登入工作空間在同一月份先後保存兩版凍結 HTML 報告；管理者曾對第一版發起寄送，之後重啟服務
- **THEN** 依第一版報告識別取得原始凍結 HTML 網頁報告、對應結果與該次收件人及寄送狀態；第二版報告不會列出第一版的寄送紀錄。

#### Scenario: 未登入訪客重啟後資料庫無任何紀錄

- **WHEN** 未登入訪客完成一次排班並檢視班表與網頁報告，隨後關閉分頁或重啟服務
- **THEN** 檢查持久化資料庫（SQLite 或 PostgreSQL）之診所設定、當月排休、排班工作、結果與報告資料表皆不包含該訪客的任何紀錄。

## ADDED Requirements

### Requirement: API-REQ-018 託管 PostgreSQL 正式持久化儲存與逐位元契約等價

系統 SHALL 支援以 `DATABASE_URL`（pooled 連線池，停用自動準備語句並設 `min_size=0` 與閒置逾時以利自動休眠）與 `DATABASE_URL_DIRECT`（編號遷移直連，採交易級 `pg_advisory_xact_lock` 與 `lock_timeout`）連接託管 PostgreSQL，完整承載帳號認證、工作空間、三層分離儲存、歷史版本與報告契約。快照 JSON 欄位 MUST 以保留字元順序之文字／JSON 型別保存以維持 Canonical SHA-256 逐位元等價，Check-Then-Write 寫入 MUST 使用行鎖或衝突忽略回傳防競態，且休眠喚醒重試 MUST 僅限連線建立與寫入前，絕不重試非冪等提交。

#### Scenario: PostgreSQL 執行完整三層分離、認證、帳號刪除與 Canonical SHA-256 契約等價

- **WHEN** 服務以 `DATABASE_URL=postgresql://...` 啟動，依序套用編號遷移後，對兩組帳號執行 OAuth 使用者建立、診所設定覆寫、當月排休覆寫、同月多版本排班、凍結快照雜湊複驗與帳號硬刪除
- **THEN** 所有 CRUD、外鍵隔離、唯一約束、交易回滾、遞增序號排序與帳號硬刪除皆與資料契約完全等價，快照讀回之 Canonical SHA-256 逐位元吻合，且不建立本機 SQLite 檔案。

#### Scenario: 自動休眠冷啟重試僅限連線與寫入前且資料庫瞬斷轉 503

- **WHEN** 託管 PostgreSQL 因閒置休眠致首次取線瞬斷；另於模擬資料庫持續不可用時收到請求
- **THEN** 休眠喚醒透過連線檢查與寫入前短暫重試透明恢復（絕不重試非冪等 `COMMIT`）；若重試後仍逾時或連線失敗，API 回傳明確 `503 Service Unavailable`（`DATABASE_BUSY`）而不洩漏內部連線細節。

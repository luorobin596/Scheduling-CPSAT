# Spec Delta

## ADDED Requirements

### Requirement: API-REQ-019 Cloud Run Jobs 雙軌排班執行、租約回收與同步隔離訪客求解

服務 SHALL 保留既有 `inline` 模式，並支援 `cloud_run_job` 模式。在 `cloud_run_job` 模式下，已登入排班工作寫入資料庫後 MUST 由派發器啟動有界排空之 Cloud Run Job（維持 `num_search_workers = 1`、並行上限與發布後立即產出凍結報告）；Web 擴容啟動時不得全域中斷進行中工作，改依 `heartbeat_at` 租約逾時惰性回收孤兒 `RUNNING` 工作。未登入訪客排班 MUST 轉發至獨立隔離服務同步求解（上限 45 秒），直接回傳班表與報告且資料庫零寫入訪客設定、名單或班表。

#### Scenario: Cloud Run 模式有界排空已登入工作且 Web 擴容不誤殺健康 Job

- **WHEN** 系統處於 `cloud_run_job` 模式且全站並行 Job 上限為 2，三間已登入診所先後建立排班工作，同時 Web 服務冷啟動擴容出第 2 個容器
- **THEN** 派發器最多同時啟動 2 個求解 Job 依佇列順序連續認領並產出凍結 HTML 報告至佇列清空；第 2 個 Web 容器啟動時不會將進行中的健康 Job 標記為 `INTERRUPTED`。

#### Scenario: 孤兒 RUNNING 工作逾租約門檻後自動回收並釋放單工作空間鎖

- **WHEN** 某筆已登入 `RUNNING` 工作因容器異常中止，超過 `budgetMs + 租約寬限秒數` 未更新 `heartbeat_at`
- **THEN** 系統於下次查詢、建單或派發時將該工作回收標記為 `FAILED`（`WORKER_LEASE_EXPIRED`），自動釋放該診所單工作空間活躍鎖與佇列位置，讓診所可重新發起排班。

#### Scenario: 雲端訪客經隔離服務同步求解且資料庫零名單與班表寫入

- **WHEN** 雲端同步訪客模式啟用且未登入訪客提交合法排班請求（`budgetMs <= 45000`）
- **THEN** Web API 轉發至獨立隔離之內部訪客服務執行求解、獨立驗證與 HTML 報告渲染，並以 `200 OK` 直接回傳完整 `{runView, reportHtml}`；持久化資料庫不寫入任何訪客診所設定、員工名單、排休或班表紀錄。

### Requirement: API-REQ-020 資料庫持久化日／月配額、全站熔斷與訪客 Turnstile 驗證

服務 SHALL 在持久化資料庫實施不受縮容歸零影響之配額：已登入單工作空間預設每日 10 次（滑動 24 小時）與每月 40 次（台北曆月，排除 `INTERNAL_ERROR` 與 `INTERRUPTED`），超限回傳 `429 QUOTA_EXCEEDED`；全站已登入預設每日 100 次（台北曆日），超限回傳 `503 SYSTEM_DAILY_QUOTA_REACHED`。雲端訪客排班 SHALL 以匿名日計數器限制全站預設每日 30 次（`503 SYSTEM_DAILY_QUOTA_REACHED`，5xx／忙線失敗自動釋放），並於設定金鑰時強制驗證 Cloudflare Turnstile 權杖，失敗回傳 `403 TURNSTILE_VERIFICATION_FAILED`。

#### Scenario: 單診所達每日或每月配額遭拒且系統異常不誤扣

- **WHEN** 某已登入診所過去 24 小時內已有 10 筆非系統異常之排班工作（另有 2 筆為 `INTERNAL_ERROR` 或 `INTERRUPTED`），再以新 `Idempotency-Key` 送出排班
- **THEN** 第 11 筆請求被拒絕並回傳 `429 QUOTA_EXCEEDED`；若僅有 9 筆正常／使用者可預期結果工作加 2 筆系統異常工作，則該次請求仍可受理，不誤扣系統異常次數，且同 `Idempotency-Key` 重播維持回放。

#### Scenario: 多帳號刷量觸發全站每日總熔斷保護帳單上限

- **WHEN** 當日台北時間內多個不同已登入診所累計有效排班工作已達全站每日總上限（預設 100 次）
- **THEN** 後續新建立之已登入排班請求回傳 `503 SYSTEM_DAILY_QUOTA_REACHED`，不再派發任何求解 Job，並提示明日額度重置。

#### Scenario: 雲端訪客缺少有效 Turnstile 權杖或達全站訪客每日上限遭拒

- **WHEN** 系統已設定 Turnstile 驗證金鑰，訪客送出缺少或無效權杖之排班請求；或當日匿名訪客計數已達全站每日上限（預設 30 次）
- **THEN** 無效權杖請求直接回傳 `403 TURNSTILE_VERIFICATION_FAILED`（不消耗訪客日額度亦不呼叫求解服務）；達全站上限時回傳 `503 SYSTEM_DAILY_QUOTA_REACHED` 且資料庫僅保存匿名整數計數不含任何個資。

# Spec Delta

## ADDED Requirements

### Requirement: API-REQ-016 登入優先運算調度、剩餘資源保留與排隊等待預估

排班服務 SHALL 支援可配置之並行求解槽位（`SCHEDULING_SOLVER_SLOTS`），並嚴格優先分配運算資源給已登入診所工作空間：已登入工作可使用全部求解槽位並依高優先級 FIFO 認領；未登入訪客工作僅於已登入佇列為空且保留登入專用槽位（當總槽位 ≥ 2 時至少保留 1 槽給登入者）後之剩餘資源執行。當工作處於 `QUEUED` 時，`GET /api/runs/{runId}` SHALL 回傳 `queuePosition`、`estimatedWaitSeconds` 與 `queueTier`。服務亦 SHALL 提供佇列深度上限（滿載回 `503 SERVICE_BUSY` 並附 `Retry-After`）及緊急降載開關 `GUEST_SCHEDULING_ENABLED`。

#### Scenario: 已登入工作優先於佇列中的未登入訪客取得運算槽位

- **WHEN** 求解槽位正忙，佇列中先後有一筆未登入訪客工作與一筆已登入帳號工作待排程，接著有槽位釋出
- **THEN** 執行器優先認領已登入帳號工作進入 `RUNNING`，未登入訪客工作維持 `QUEUED` 直至已登入佇列清空且仍有可用剩餘槽位。

#### Scenario: 多槽位環境恆為登入者保留運算槽位

- **WHEN** 系統設定 `SCHEDULING_SOLVER_SLOTS = 2`，兩名未登入訪客同時提交排班請求
- **THEN** 最多僅 1 筆訪客工作同時進入 `RUNNING`，另 1 筆維持 `QUEUED` 並附 `queuePosition` 與 `estimatedWaitSeconds`，確保隨時到達的已登入診所可立即取得保留槽位執行。

#### Scenario: 佇列滿載與訪客緊急降載開關

- **WHEN** 訪客佇列達上限，或運維將 `GUEST_SCHEDULING_ENABLED` 設為 `0` 時收到 `POST /api/guest/runs`
- **THEN** 系統拒絕新訪客請求並回傳 `503 Service Unavailable`（`SERVICE_BUSY` 或 `GUEST_SCHEDULING_DISABLED`）與 `Retry-After`，同時已登入帳號仍可正常排班。

### Requirement: API-REQ-017 排班與認證端點速率限制與資源封頂

服務 SHALL 透過可抽換之速率限制介面，對已登入排班（依帳號 `user_id`）、未登入訪客排班（依來源 IP 並搭配單分頁同時上限）、Google OAuth 端點（依來源 IP）與一般讀寫 API 實施滑動視窗速率限制，超限時回傳 `429 Too Many Requests`（`RATE_LIMITED`）與 `Retry-After`。服務並 SHALL 限制單筆請求主體大小（預設 512 KB，超限回 `413`）與強制封頂單次求解 `budgetMs`（已登入與訪客各自可配置上限）。

#### Scenario: 未登入訪客更換分頁識別仍受來源 IP 速率限制

- **WHEN** 同一來源 IP 在限流視窗內不斷更換 `X-Guest-Session-Id` 連續呼叫 `POST /api/guest/runs` 超過上限
- **THEN** 超過門檻之請求立即回傳 `429 Too Many Requests`（錯誤碼 `RATE_LIMITED`）並附 `Retry-After` 秒數，不建立排班工作亦不消耗求解槽位。

#### Scenario: 已登入帳號達單帳號排班頻率上限回傳 429 而不影響其他診所

- **WHEN** 帳號甲短時間內超過每分鐘排班請求上限，而帳號乙同時發起排班
- **THEN** 帳號甲後續請求收到 `429 Too Many Requests` 與 `Retry-After`，帳號乙的排班請求完全不受影響並正常受理。

#### Scenario: 請求體過大遭拒且超額 budgetMs 遭伺服器強制封頂

- **WHEN** 呼叫方送出超過大小上限的請求體，或在排班請求中傳入大於伺服器上限的 `budgetMs`（例如 `9999999`）
- **THEN** 超大請求體回傳 `413 Content Too Large`；合法大小但超額之 `budgetMs` 遭伺服器強制截斷至對應身分上限（已登入預設 60 秒、訪客預設 30 秒），不允許單筆請求長時間鎖死求解器。

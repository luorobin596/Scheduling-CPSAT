# Spec Delta

## ADDED Requirements

### Requirement: API-REQ-016 登入優先佇列、單工作空間活躍原子鎖與超時防護

排班服務 SHALL 嚴格優先認領已登入診所工作空間之排班工作，未登入訪客僅於已登入佇列為空時使用剩餘運算資源，並維持 CP-SAT `num_search_workers = 1` 不變量與父行程硬超時看門狗（`budgetMs + 15s`）。服務 MUST 於資料庫原子強制同一已登入工作空間同時最多 1 筆活躍（`QUEUED`/`RUNNING`）工作，為訪客 `QUEUED` 實施輪詢心跳逾時（30 秒無輪詢）與最大排隊壽命自動釋放，於 `QUEUED` 回傳 0-indexed `queueAhead` 與 `queueTier`，並提供佇列上限（`503 SERVICE_BUSY`）與緊急降載開關 `GUEST_SCHEDULING_ENABLED`（`503 GUEST_SCHEDULING_DISABLED`）。

#### Scenario: 已登入工作優先於佇列中的未登入訪客取得運算資源

- **WHEN** 求解器正忙，佇列中先後有一筆未登入訪客工作與一筆已登入帳號工作待排程，接著求解器空閒
- **THEN** 執行器優先認領已登入帳號工作進入 `RUNNING`，未登入訪客工作維持 `QUEUED` 並於查詢時回報 0-indexed `queueAhead` 與 `queueTier = "GUEST"`，直至已登入佇列清空。

#### Scenario: 同已登入工作空間重複建單遭原子鎖拒並清理訪客幽靈排隊

- **WHEN** 已登入帳號甲已有 1 筆 `QUEUED` 或 `RUNNING` 工作，再以新 `Idempotency-Key` 提交第 2 筆排班；另有一筆未登入訪客 `QUEUED` 工作逾 30 秒未輪詢
- **THEN** 帳號甲第 2 筆收到 `409 Conflict`（`ACTIVE_RUN_EXISTS`），同 `Idempotency-Key` 重播仍回放既有工作；該幽靈訪客 `QUEUED` 工作遭自動釋放，不鎖死佇列或同來源 IP。

#### Scenario: 子行程超時看門狗與緊急降載開關

- **WHEN** 求解子行程逾 `budgetMs + 15s` 仍未終止；或維運將 `GUEST_SCHEDULING_ENABLED` 設為 `0` 時收到訪客排班請求
- **THEN** 父行程看門狗強制終止失控子行程並將該工作標記為 `FAILED`（`WORKER_HARD_TIMEOUT`）釋放運算資源；訪客降載開啟時 `POST /api/guest/runs` 回傳 `503 GUEST_SCHEDULING_DISABLED`（且 `/api/auth/me` 標示 `features.guestSchedulingEnabled = false`），已登入排班不受影響。

### Requirement: API-REQ-017 排班與認證端點速率限制、規模上限與資源封頂

服務 SHALL 透過可抽換之滑動視窗速率限制介面（僅記錄通過請求且設 `max_keys` 上限）對排班、OAuth 與一般讀寫 API 限流，超限統一回傳 `429 Too Many Requests`（`RATE_LIMITED`）與 `Retry-After`；排班建單核心額度僅於真正受理建單（`202`）時扣減（排除 `409`、`422` 與冪等重播），已登入讀取依 `user_id` 計數並放寬訪客 NAT IP 讀取門檻。服務並 SHALL 強制純 ASGI 512 KB 請求體上限（`413 CONTENT_TOO_LARGE`）、輸入規模上限（`staff <= 30`、`roles <= 10`、`shifts <= 8`、`fixed_assignments <= 100`）與 `budgetMs` 上限（已登入預設 90 秒、訪客預設 60 秒，超限回 `422`）。

#### Scenario: 未登入訪客更換分頁識別受 IP 限流且排除 409 與 422 誤扣

- **WHEN** 同一來源 IP 觸發兩次 `422` 驗證失敗與一次 `409` 未填確認後才成功送出 `202` 排班，接著不斷更換 `X-Guest-Session-Id` 連續成功排班超過門檻
- **THEN** 前述 `422` 與 `409` 不扣減排班建單核心額度；超過實際建單門檻之請求回傳 `429`（`error.code == "RATE_LIMITED"`）與 `Retry-After`，已登入他院帳號不受影響。

#### Scenario: 超大請求體、超規模矩陣或超額 budgetMs 遭拒

- **WHEN** 呼叫方送出超過 512 KB 之請求（含 chunked 串流）、提交 31 位員工設定，或於已登入請求傳入 `budgetMs = 120000`（逾 90 秒上限）
- **THEN** 超大請求體由 ASGI 層直接回傳 `413 CONTENT_TOO_LARGE`；超規模設定與超額 `budgetMs` 回傳具體中文 `422` 驗證錯誤，合法請求則回傳 `effectiveBudgetMs`。

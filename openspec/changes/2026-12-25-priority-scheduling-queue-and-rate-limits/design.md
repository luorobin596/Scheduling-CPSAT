# Design

## Context

承接 Change A（`config.py`、`ops.py` 單一 ASGI `TrustedProxyMiddleware` 取得真實 `client_ip`、帳號刪除與安全標頭）與 Change B（託管 PostgreSQL `pg_repository.py`、共用 `storage_shared.py`、SQLite `schema_v5.sql` `deliveries.seq`），Change C 針對初期 5～20 間診所之單容器 2 vCPU 環境設計資源保護與排隊體驗。依 Issue #21 審查裁決：
- 移除在 2 vCPU 實務（`W=1`）屬死碼的多槽位保留池與失真的移動平均 ETA 秒數，改採簡潔透明的 **0-indexed `queueAhead`**（前方尚有幾筆）與動態 `...` 動畫。
- 補齊實務中真正致命的四項防線：資料庫原子單工作空間活躍鎖、輸入規模上限＋父行程硬超時看門狗＋純 ASGI 512 KB 限制、訪客幽靈 `QUEUED` 心跳逾時清理，以及前端輪詢頻率與限流的對齊。

## Goals / Non-Goals

**Goals:**
- 於資料庫層原子強制已登入工作空間同時最多 1 筆活躍（`QUEUED`／`RUNNING`）排班工作，避免單帳號灌爆佇列。
- 維持 `num_search_workers = 1` 不變量與登入優先認領，並以父行程硬超時看門狗（`budgetMs + 15s`）防止異常求解子行程掛死單核。
- 為訪客 `QUEUED` 工作導入輪詢心跳逾時（30 秒）與最大排隊壽命（5 分鐘），杜絕幽靈排隊鎖死同診所 NAT IP。
- 實作抽象 `RateLimiter` 介面與 `InMemorySlidingWindowRateLimiter`（僅記 allowed、`max_keys` 上限防 OOM），統一錯誤碼 `RATE_LIMITED`，建單限流僅於真正受理 `202` 扣減（排除 `409`、`422` 與冪等重播）。
- 調整前端輪詢間隔（`QUEUED: 2000ms`、`RUNNING: 1200ms`、報告 `1500ms`）＋ `Retry-After` 退避，並實作 `/runs/*` 登入導回 `/settings` 自動承接訪客 `sessionStorage` 草稿。

**Non-Goals:**
- 不實作多槽位保留池（`W >= 2`）、不做 `W=1` 訪客搶佔重排、不做 P75/EWMA 複雜 ETA 模型。
- 不於本階段導入 Redis（保留 `RateLimiter` Protocol 介面供 6.5 擴充）。

## Decisions

### D1. 單工作空間活躍原子約束與單核保護不變量

- **資料庫原子約束**：
  - PostgreSQL 已於 Change B（`src/scheduling/pg_migrations/0001_initial_v4.sql`）建立部分唯一索引 `runs_one_active_per_workspace`；Change C 透過新增 **`src/scheduling/schema_v6.sql`**（勿覆寫已發布之 `schema_v5.sql`）於 SQLite 補齊等價索引：`CREATE UNIQUE INDEX IF NOT EXISTS runs_one_active_per_workspace ON runs(workspace_id) WHERE job_state IN ('QUEUED', 'RUNNING')`（搭配交易內檢查，衝突轉為 `409 ACTIVE_RUN_EXISTS`）。
  - 既有同一 `Idempotency-Key` 重播在查詢冪等表時優先回放既有 `runId`，不誤觸活躍唯一衝突。
- **求解器與看門狗不變量**：
  - 維持 CP-SAT `solver.parameters.num_search_workers = 1` 為規格不變量（避免在 2 vCPU 容器內開多執行緒造成上下文切換劣化與搶走 Web 事件迴圈）。
  - `RunExecutor` 啟動子行程後以 `hard_deadline = started_at + (budget_ms / 1000.0) + 15.0` 監控；若超過硬超時子行程仍未結束，強制 `_terminate_process()` 並將工作標記為 `FAILED`（`WORKER_HARD_TIMEOUT`），釋放單核給下一筆工作。

### D2. 訪客幽靈 `QUEUED` 清理、`queueAhead` 與緊急降載開關

- **訪客心跳逾時與最大排隊壽命**：
  - `EphemeralGuestStore` 對每筆處於 `QUEUED` 之訪客工作紀錄 `enqueued_at` 與 `last_polled_at`（建立時初始化為 `now`，每次該工作階段呼叫 `GET /api/runs/{id}` 更新 `last_polled_at`）。
  - 在認領、計算佇列長度或檢核同 IP 活躍限制前自動清理：若 `now - last_polled_at > SCHEDULING_GUEST_QUEUE_HEARTBEAT_SEC`（預設 `30` 秒）或 `now - enqueued_at > SCHEDULING_GUEST_QUEUE_MAX_WAIT_SEC`（預設 `300` 秒），即自動將該幽靈 `QUEUED` 移除並釋放其 IP 與佇列額度。
- **0-indexed `queueAhead` 與 `queueTier`**：
  - 當工作處於 `QUEUED` 時，`GET /api/runs/{runId}` 回傳：
    - 已登入：`queueAhead` = 持久化佇列中 `created_at` 早於本筆之待排班筆數（0 代表下一筆即輪到，無差一誤導）、`queueTier = "AUTHENTICATED"`。
    - 訪客：`queueAhead` = 全部已登入待排班筆數 + 訪客佇列中排在其前方的有效（未心跳逾時）筆數、`queueTier = "GUEST"`。
  - 當工作進入 `RUNNING` 或終態時，`queueAhead = null`。
- **緊急降載開關**：
  - `GUEST_SCHEDULING_ENABLED`（預設 `"1"`）於 `GET /api/auth/me` 暴露為 `features.guestSchedulingEnabled`。
  - 設為 `"0"` 時，`POST /api/guest/runs` 回 `503 GUEST_SCHEDULING_DISABLED`（附 `Retry-After`），前端設定頁於未登入模式直接顯示公告橫幅，且不影響已登入診所排班。

### D3. 輸入規模上限、純 ASGI 512 KB 限制與 `budgetMs` 契約對齊

- **輸入規模上限（`src/scheduling/contracts.py`）**：
  - 新增明確欄位上界檢核（超限回 `422` 具體中文錯誤）：`len(staff) <= 30`、`len(roles) <= 10`、`len(shifts) <= 8`、`len(fixed_assignments) <= 100`。
- **純 ASGI Body 大小限制（`src/scheduling/ops.py`）**：
  - 包裝 ASGI `receive()` 累計實際讀取位元組數（同時先檢查 `Content-Length` 標頭），一旦超過 `SCHEDULING_MAX_BODY_BYTES`（預設 `524288` = 512 KB）立即中止讀取並回傳 `413 CONTENT_TOO_LARGE`，完整防禦未帶 `Content-Length` 之 chunked streaming 攻擊。
- **`budgetMs` 上限對齊（修正 `le=600_000` 矛盾）**：
  - 配合 `CERT-N5-7`（5 節 7 人認證情境需時約 60–90 秒），設定環境變數：
    - `SCHEDULING_MAX_AUTH_BUDGET_MS`（預設 `90000`，即 90 秒；未傳時預設 `60000`）
    - `SCHEDULING_MAX_GUEST_BUDGET_MS`（預設 `60000`，可依負載調為 `45000`；未傳時預設 `45000`）
  - 移除寫死的 `le=600_000`，改於端點依登入／訪客身分驗證 `budgetMs <= max_budget`（超限明確回 `422 INVALID_BUDGET`），避免靜默截斷造成與冪等 `request_hash` 的不一致；建立與查詢回應一併附帶 `effectiveBudgetMs`。

### D4. 滑動視窗速率限制（`src/scheduling/rate_limit.py`）與前端輪詢對齊

- **演算法與記憶體保護**：
  - `RateLimiter` Protocol：`check(bucket, key, limit, window_seconds, *, consume=True) -> RateLimitDecision(allowed, retry_after_seconds, remaining)`。
  - `InMemorySlidingWindowRateLimiter` 採執行緒安全滑動視窗：**僅於 `allowed=True` 且 `consume=True` 時寫入時間戳**（被拒的 429 請求絕不寫入視窗以免懲罰延長），並以 `SCHEDULING_RATELIMIT_MAX_KEYS`（預設 `10000`）限制總鍵數（超過時淘汰最久未存取鍵防 OOM）。
- **排班建單限流僅於 `202` 扣減**：
  - `POST /api/runs` 與 `POST /api/guest/runs` 進門先以 `consume=False` 檢查是否已超限；通過驗證、非冪等重播、非 `409` 未填意願確認且成功建立排班（回 `202`）時才執行 `consume=True` 扣減核心額度。如此使用者遇到 `409` 確認對話框或 `422` 欄位驗證修正完全不浪費限流配額。
- **明確限流環境變數清單（統一錯誤碼 `RATE_LIMITED`）**：
  - `SCHEDULING_RL_AUTH_RUN_PER_MIN`（預設 `3`，key = `user_id`）
  - `SCHEDULING_RL_AUTH_RUN_PER_HOUR`（預設 `30`，key = `user_id`）
  - `SCHEDULING_RL_GUEST_RUN_PER_10MIN`（預設 `3`，key = `client_ip`；另限同 IP 同時活躍 1 筆）
  - `SCHEDULING_RL_GUEST_RUN_PER_HOUR`（預設 `10`，key = `client_ip`）
  - `SCHEDULING_RL_OAUTH_PER_MIN`（預設 `10`，key = `client_ip`）
  - `SCHEDULING_RL_WRITE_PER_MIN`（預設 `60`，登入依 `user_id`、訪客依 `client_ip`）
  - `SCHEDULING_RL_READ_AUTH_PER_MIN`（預設 `180`，依 `user_id`）
  - `SCHEDULING_RL_READ_GUEST_PER_MIN`（預設 `300`，依 `client_ip`，放寬同診所多員工共用 NAT IP 同時瀏覽）
  - `SCHEDULING_MAX_AUTH_QUEUE`（預設 `50`）、`SCHEDULING_MAX_GUEST_QUEUE`（預設 `20`）
  - `/healthz` 與 `/readyz` 不受限流。
- **前端輪詢調降與退避**：
  - `RunStatus.tsx` 輪詢間隔調為：`QUEUED` **2000ms**、`RUNNING` **1200ms**（約 30–50 req/min，遠低於 180/300 req/min 上限）；`ScheduleView.tsx` 報告輪詢放寬至 **1500ms**。
  - 任一輪詢收到 `429` 或 `503` 時讀取 `Retry-After` 秒數作為下次延遲退避（下限 2 秒、上限 60 秒），停止短間隔狂打。

### D5. 訪客於 `/runs/*` 轉登入自動承接草稿

- 在 `App.tsx` 點擊「使用 Google 帳號登入」時，若目前位於 `/runs/*` 路徑，將 `return_to` 固定傳為 `/settings`（而非 `/runs/{guestRunId}`，因登入後無法讀取原訪客記憶體 `runId` 會出現 404）。
- 當使用者完成 OAuth 登入回到 `/settings` 且後端 `GET /api/clinic-settings` 回傳 `exists: false`（全新空白帳號），而同分頁 `sessionStorage` 內留有未登入時填寫之 `GUEST_DRAFT_KEY` 草稿時，自動將該草稿載入編輯區並顯示提示「已自動帶入您剛才填寫的設定草稿，請按『完成編輯』或『開始排班』保存至帳號」，同時清除 `GUEST_DRAFT_KEY` 避免重複套用。

## Risks / Trade-offs

- **[單工作空間活躍鎖與既有測試並行建立多筆未執行工作]** → 確認既有單元測試中是否有故意同時建 2 筆 `QUEUED` 之案例（如測試排隊順序）；多工作空間測試改用兩個獨立 `workspace_id` 建立工作，單工作空間測試新增明確驗證第 2 筆回 `409 ACTIVE_RUN_EXISTS`。已知待調整案例（於 Change C 實作 `schema_v6.sql` 時同步更新）：`tests/test_postgres_repository.py:281-282`、`tests/test_run_versions.py:383-397, 1218-1219`、`tests/test_execute_saved_month.py:585-586`。
- **[30 秒心跳逾時在瀏覽器背景分頁遭節流時可能偏短]** → 現代瀏覽器背景分頁 `setTimeout` 最小約 1 秒～10 秒，30 秒（可由 `SCHEDULING_GUEST_QUEUE_HEARTBEAT_SEC` 調整）已涵蓋正常切分頁情境；若確實遭逾時清除，輪詢切回時顯示友善提示「排隊等待逾時，請返回設定頁重新開始排班」。
- **[`contracts.py` 新增 `staff <= 30` 等規模上限]** → 本專案認證最高規模為 `N=6` / `10` 名全職（遠低於 30 人），上限既不影響任何真實診所與既有測試，又能有效擋住惡意百人矩陣 DoS。

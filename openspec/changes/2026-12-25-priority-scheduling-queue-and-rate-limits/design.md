# Design

## Context

承接 Change A（帳號刪除、安全標頭與健康探針），Change B 解決公開上線（初期 5～20 間診所＋開放未登入訪客試用）下的運算公平與防濫用問題。現行 [`RunExecutor`](../../../src/scheduling/runner.py) 雖已先檢查持久化佇列再檢查訪客佇列，但僅有單一執行執行緒、無法同時運行多筆 CP-SAT、沒有「多槽位保留給登入者」與「佇列位置／預估等待時間」計算，且 HTTP 層沒有 IP／帳號級速率限制與請求體／`budgetMs` 封頂。

## Goals / Non-Goals

**Goals:**
- 以可配置之多槽位協調器取代單槽限制，確保已登入診所嚴格優先，且在多槽位時恆為登入者保留至少 1 槽不被訪客佔滿。
- 於 `QUEUED` 狀態提供準確的 `queuePosition`、`estimatedWaitSeconds`、`queueTier`，並在前端 `RunStatus.tsx` 呈現流暢的忙線等待動畫（`...` 動態效果）與登入優先提示。
- 以抽象 `RateLimiter` 介面實作滑動視窗限流（先提供執行緒安全記憶體版，預留未來 6.5 接換 Redis 版），同時保護已登入與未登入端點免於惡意洗單。
- 提供 `GUEST_SCHEDULING_ENABLED` 緊急降載開關、請求體大小上限（512 KB）與伺服器端 `budgetMs` 封頂。

**Non-Goals:**
- 本變更不引入 Redis 外部依賴（跨副本共享限流留待 6.5 實作，本變更僅確立抽象介面）。
- 本變更不更動 CP-SAT 求解數學模型或 19 層公平性排序邏輯。

## Decisions

### D1. 多槽位登入優先調度與保留槽位策略

- **決策**：將 `RunExecutor` 從單一 `_active_process` 升級為管理最多 `W = SCHEDULING_SOLVER_SLOTS`（預設 `1`，2 vCPU 主機可設 `1`、4 vCPU 可設 `2` 或 `3`）個並行求解子行程槽位，每個槽位標記 `tier`（`"AUTHENTICATED"` 或 `"GUEST"`）與 `started_at`／`budget_ms`。
- **認領規則（每次有空槽時依序檢查）**：
  1. 若持久化佇列有待排班的已登入工作 → 無條件認領（登入者可使用全部 `W` 槽）。
  2. 否則（已登入佇列為空）且 `GUEST_SCHEDULING_ENABLED=1` → 計算訪客可用上限 `guest_cap = 1 if W == 1 else W - 1`；若目前執行中之訪客數 `< guest_cap`，才從 `EphemeralGuestStore` 認領最舊的訪客工作。
- **排隊深度上限**：已登入佇列上限 `SCHEDULING_MAX_AUTH_QUEUE`（預設 50）、訪客佇列上限 `SCHEDULING_MAX_GUEST_QUEUE`（預設 20）；建立工作前檢查，超限回 `503 SERVICE_BUSY` 並計算建議 `Retry-After`。

### D2. 排隊位置與預計等待時間估算演算法

- **決策**：在 `RunExecutor` 維護最近 20 筆已完成排班的移動平均耗時 `avg_solve_seconds`（冷啟預設 20 秒，下限 5 秒、上限 60 秒）。
- 對任一處於 `QUEUED` 的工作：
  - **已登入工作**：`queuePosition` = 持久化佇列中排在其前方的筆數 + 1；預估等待秒數 = 執行中槽位最快釋放預估剩餘時間 + `floor((queuePosition - 1) / W) * avg_solve_seconds`。
  - **未登入訪客工作**：`queuePosition` = 全部已登入待排隊筆數 + 訪客佇列中排在其前方的筆數 + 1；預估等待秒數以訪客有效槽位 `guest_cap` 與目前執行中剩餘時間推算，並向上取整至 5 秒級距（避免數字劇烈跳動造成視覺干擾）。
- **前端呈現**：`RunStatus.tsx` 收到 `jobState === "QUEUED"` 且 `queuePosition > 0` 時，顯示專屬忙線卡片（含 CSS 動畫 `...` 跳動點點，於 `@media (prefers-reduced-motion: reduce)` 自動改為靜態顯示）、前方排隊筆數與「預計等待約 X 秒」（超過 60 秒改顯示「約 M 分 S 秒」）；未登入時加註「登入 Google 帳號可享優先運算與自動保存」。

### D3. 可抽換滑動視窗速率限制與資源封頂（`src/scheduling/rate_limit.py`）

- **抽象介面**：定義 `RateLimiter` Protocol（`check(bucket, key, limit, window_seconds) -> RateLimitDecision(allowed, retry_after_seconds, remaining)`），本變更提供 `InMemorySlidingWindowRateLimiter`（執行緒安全 `deque` + 定期過期清理），未來 6.5 只要實作 `RedisSlidingWindowRateLimiter` 注入即可。
- **預設門檻（全數可用環境變數覆寫）**：
  - 已登入 `POST /api/runs`（key = `user_id`）：每分鐘 3 次、每小時 30 次（搭配既有同工作空間同時 1 筆進行中限制）。
  - 訪客 `POST /api/guest/runs`（key = 來源 IP）：同 IP 同時最多 1 筆活躍、每 10 分鐘 3 次、每小時 10 次。
  - OAuth `/api/auth/google/*`（key = 來源 IP）：每分鐘 10 次。
  - 一般寫入 API（`PUT` / `POST` / `DELETE`）：每分鐘 60 次；一般讀取／輪詢 API（`GET`）：每分鐘 180 次（`/healthz` 與 `/readyz` 不受限流）。
- **來源 IP 辨識**：僅在請求來自 Change A 之 `SCHEDULING_TRUSTED_PROXIES` 時取 `CF-Connecting-IP` 或 `X-Forwarded-For` 最左受信任客戶端 IP，否則使用直接連線 `client.host`，防止外部偽造 `X-Forwarded-For` 繞過限流。
- **資源封頂**：
  - Middleware 檢查 `Content-Length` 與串流讀取上限 `SCHEDULING_MAX_BODY_BYTES`（預設 `524288` = 512 KB），超限回 `413 CONTENT_TOO_LARGE`。
  - 排班端點對 `budgetMs` 強制取 `min(requested, max_budget)`：已登入上限 `SCHEDULING_MAX_AUTH_BUDGET_MS`（預設 `60000`）、訪客上限 `SCHEDULING_MAX_GUEST_BUDGET_MS`（預設 `30000`）。

## Risks / Trade-offs

- **[既有自動化測試短時間高頻呼叫 API 誤觸速率限制]** → `create_app(..., rate_limiter=...)` 支援測試注入自訂限流器或寬鬆門檻，預設開發測試環境仍驗證真實限流邏輯（專用測試以低門檻觸發 `429`）。
- **[多槽位同時跑多顆 CP-SAT 在 2 vCPU 主機上互相搶 CPU]** → 預設 `SCHEDULING_SOLVER_SLOTS=1`，文件明確註記 2 vCPU 維持 `1`、4 vCPU 設 `2`–`3`、8 vCPU 設 `5`–`6`，並留 1 核給 Web 與 DB I/O。
- **[預估等待時間受單月複雜度差異影響可能偏快或偏慢]** → 前端文案採「預計等待約 X 秒（依目前伺服器負載動態更新）」，並在每次輪詢更新最新估計值。

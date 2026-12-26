# Proposal

## Why

網站進入初期 5～20 間診所公開試營運並同時開放未登入訪客體驗後，OR-Tools CP-SAT 求解屬高 CPU 負載（單容器 2 vCPU 實務以單槽 `num_search_workers=1` 運作）。依 Issue #21 審查裁決，本階段必須精實聚焦真正會保命的防線與使用者體驗：確保已登入同工作空間同時最多 1 筆活躍求解之原子約束、限制異常規模輸入與父行程硬超時看門狗、清除未登入訪客幽靈 `QUEUED` 佔位、修正前端輪詢與限流的頻率衝突、僅對真正建單（`202`）扣減核心限流額度、對齊 `budgetMs` 上限至 `CERT-N5-7`（已登入 90 秒）、呈現清晰的 `queueAhead`（0-indexed）忙線等待動畫，以及讓訪客從 `/runs/*` 登入時能安全回到 `/settings` 並自動承接 `sessionStorage` 草稿。

## What Changes

- **登入優先佇列、單帳號活躍原子鎖與訪客幽靈 `QUEUED` 清理**：
  - 維持精實單槽（`num_search_workers = 1` 列為規格不變量，移除首版 2 vCPU 死碼之多槽位保留池與雙峰失真 ETA 秒數估算），沿用已登入嚴格優先於未登入訪客之認領規則。
  - **補齊原子約束**：於資料庫層強制「已登入同工作空間同時最多 1 筆活躍（`QUEUED`/`RUNNING`）排班工作」，避免重複送單佔滿佇列。
  - **訪客幽靈 `QUEUED` 清理**：`EphemeralGuestStore` 為處於 `QUEUED` 的訪客工作加上輪詢心跳逾時（30 秒無輪詢即釋放）與最大排隊壽命（5 分鐘），避免分頁異常關閉或 `sendBeacon` 漏送導致佇列與同診所 NAT IP 被鎖死。
  - 設定佇列上限（預設登入 50 筆、訪客 20 筆，超限回 `503 SERVICE_BUSY` + `Retry-After`）與緊急降載開關 `GUEST_SCHEDULING_ENABLED`（預設 `1`，透過 `GET /api/auth/me` 暴露 `features.guestSchedulingEnabled`，關閉時回 `503 GUEST_SCHEDULING_DISABLED` 且前端設定頁提早顯示橫幅公告）。
  - `GET /api/runs/{runId}` 於 `QUEUED` 狀態回傳 **`queueAhead`（0-indexed，前方排隊筆數，避免差一錯誤）** 與 `queueTier`（`AUTHENTICATED` / `GUEST`）。
- **輸入規模上限、純 ASGI 512 KB 攔截、硬超時看門狗與 `budgetMs` 對齊**：
  - `contracts.py` 新增安全規模上限：`staff <= 30`、`roles <= 10`、`shifts <= 8`、`fixed_assignments <= 100`（超限回 `422`）。
  - 純 ASGI `receive()` 包裝強制攔截超過 512 KB 的請求體（含 chunked transfer，超限回 `413 CONTENT_TOO_LARGE`）。
  - `runner.py` 新增父行程硬超時看門狗（`budgetMs + 15s` 強制終止失控子行程並標為 `FAILED`）。
  - `budgetMs` 上限調整對齊 `CERT-N5-7`：已登入上限 **90 秒（`90000` ms）**、訪客上限 **45～60 秒（預設 `60000` ms）**，修正與既有 `le=600_000` 之矛盾，以明確驗證上限拒絕超額值（`422`）並於回應提供 `effectiveBudgetMs`。
- **分層速率限制（排除 `409`/`422`/重播）與前端輪詢對齊**：
  - 新增抽象 `RateLimiter` 介面與執行緒安全之 `InMemorySlidingWindowRateLimiter`（僅記錄 allowed 請求並設 `max_keys` 上限防 OOM，預留 6.5 換 Redis），統一錯誤碼為 **`RATE_LIMITED`**（移除 `TOO_MANY_REQUESTS`），並於設計文件明列全部環境變數名稱。
  - 排班建單限流僅於真正受理建單（`202`）時扣減核心額度，**排除 `409` 缺漏確認、`422` 驗證錯誤與冪等重播**；已登入讀取依 `user_id` 計數並放寬共用 NAT IP 讀取門檻。
  - 調降前端輪詢頻率：`RunStatus.tsx` 改為 `QUEUED: 2000ms`、`RUNNING: 1200ms`，`ScheduleView.tsx` 放寬至 `1500ms`，遇 `429`/`503` 解析 `Retry-After` 退避，避免單分頁自撞限流。
- **前端忙線等待動畫、限流中文回饋與訪客轉登入草稿承接**：
  - `RunStatus.tsx` 在 `QUEUED` 顯示「伺服器忙線等待中」動態 `...` 動畫（支援 `prefers-reduced-motion`）、前方尚有 `queueAhead` 筆，訪客另提示「已登入診所優先，順位可能調整」。
  - `Settings.tsx` 歸屬 `configuration-ui`：完整處理 `429 RATE_LIMITED`、`503 SERVICE_BUSY`、`503 GUEST_SCHEDULING_DISABLED`、`413 CONTENT_TOO_LARGE` 且保留草稿；`features.guestSchedulingEnabled === false` 時於設定頁頂部提早公告。
  - 在 `/runs/*` 點擊登入時固定導回 `/settings`，並將同分頁 `sessionStorage` 草稿自動承接至首次登入的全新空白帳號。
- **明確不納入／不採納**：
  - 不做首版多槽位保留池（`W >= 2`）、不做 `W=1` 訪客搶佔重排、不做 20 筆移動平均／P75／EWMA 複雜 ETA 秒數模型。

## Capabilities

### New Capabilities

（無，沿用既有能力邊界。）

### Modified Capabilities

- `scheduling-service`: 新增 `API-REQ-016`（登入優先佇列、單工作空間 1 筆活躍原子約束、訪客幽靈 `QUEUED` 心跳逾時、`queueAhead`、父行程硬超時看門狗與 `num_search_workers = 1` 不變量）與 `API-REQ-017`（分層滑動視窗限流、僅 202 扣額、純 ASGI 512 KB 限制、輸入規模上限與 `budgetMs` 90s/60s 上限）。
- `schedule-view`: 新增 `UI-REQ-025`（排班進度頁忙線動態 `...` 動畫與 `queueAhead` 顯示、調降輪詢頻率與 `Retry-After` 退避、訪客於 `/runs/*` 點登入導回 `/settings`）。
- `configuration-ui`: 新增 `UI-REQ-027`（設定頁 `429`/`503`/`413` 友善中文回饋與草稿保留、`guestSchedulingEnabled` 停用提早橫幅，以及訪客轉登入自動承接 `sessionStorage` 草稿至新空白帳號）。

## Impact

- **後端程式**：新增 `src/scheduling/rate_limit.py` 與 `src/scheduling/schema_v6.sql`（`schema_v5.sql` 已由 Change B `deliveries.seq` 佔用）；修改 `src/scheduling/config.py`、`src/scheduling/contracts.py`、`src/scheduling/repository.py`、`src/scheduling/pg_repository.py`、`src/scheduling/storage_shared.py`、`src/scheduling/ephemeral.py`、`src/scheduling/runner.py`、`src/scheduling/api.py`。
- **前端程式**：修改 `web/src/runs.ts`、`web/src/auth.tsx`、`web/src/App.tsx`、`web/src/RunStatus.tsx`、`web/src/ScheduleView.tsx`、`web/src/Settings.tsx`、`web/src/style.css`。
- **測試與文件**：新增 `tests/test_priority_queue_and_rate_limit.py` 與 Playwright 瀏覽器測試；同步調整 4 處同工作空間連建多活躍 run 之既有測試；更新 `ARCHITECTURE.md` 與 `DESIGN.md`。

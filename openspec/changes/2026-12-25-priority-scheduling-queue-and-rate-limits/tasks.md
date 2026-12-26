# Tasks

## 1. 單工作空間活躍原子鎖、規模上限、硬超時看門狗與 `budgetMs` 對齊（`API-REQ-016` / `API-REQ-017`）

- [ ] 1.1 於 `src/scheduling/schema_v6.sql`（注意 `schema_v5.sql` 已由 Change B `deliveries.seq` 佔用，勿覆寫）、`src/scheduling/repository.py`、`src/scheduling/storage_shared.py` 與 `src/scheduling/pg_repository.py` 對齊單工作空間活躍原子鎖：於 SQLite 補齊部分唯一索引 `runs_one_active_per_workspace`（`WHERE job_state IN ('QUEUED', 'RUNNING')`，PostgreSQL 已於 `0001_initial_v4.sql` 建立），衝突回 `409 ACTIVE_RUN_EXISTS`（同 `Idempotency-Key` 仍優先重播），並盤點調整 4 處同工作空間連建多活躍 run 之既有測試（`tests/test_postgres_repository.py:281-282`、`tests/test_run_versions.py:383-397, 1218-1219`、`tests/test_execute_saved_month.py:585-586`）；於 `src/scheduling/contracts.py` 新增輸入規模上限（`staff <= 30`、`roles <= 10`、`shifts <= 8`、`fixed_assignments <= 100`）；於 `src/scheduling/runner.py` 新增父行程硬超時看門狗（`budgetMs + 15s` 強制終止並標為 `FAILED`）並明確鎖定 `num_search_workers = 1`；新增單元測試驗證上述防線（`uv run pytest tests/test_priority_queue_and_rate_limit.py -k guard`）。
- [ ] 1.2 於 `src/scheduling/ephemeral.py` 實作訪客 `QUEUED` 輪詢心跳逾時（預設 30 秒）與最大排隊壽命（預設 5 分鐘）自動清理及同 IP 活躍限制；於 `src/scheduling/api.py` 補上佇列深度上限（登入 50／訪客 20，超限回 `503 SERVICE_BUSY` + `Retry-After`）、`GUEST_SCHEDULING_ENABLED`（透過 `/api/auth/me` 暴露 `features.guestSchedulingEnabled`，關閉回 `503 GUEST_SCHEDULING_DISABLED`）、`GET /api/runs/{runId}` 輸出 0-indexed `queueAhead` 與 `queueTier`，並將 `budgetMs` 上限對齊為已登入 90s（`SCHEDULING_MAX_AUTH_BUDGET_MS`）／訪客 60s（`SCHEDULING_MAX_GUEST_BUDGET_MS`）超限回 `422` 且回傳 `effectiveBudgetMs`（`uv run pytest tests/test_priority_queue_and_rate_limit.py -k queue`）。

## 2. 純 ASGI 512 KB 限制與分層滑動視窗速率限制（`API-REQ-017`）

- [ ] 2.1 新增 `src/scheduling/rate_limit.py` 實作 `RateLimiter` Protocol 與 `InMemorySlidingWindowRateLimiter`（僅記錄 allowed 請求、`max_keys` 防 OOM 上限，統一錯誤碼 `RATE_LIMITED`）；於 `src/scheduling/ops.py` 加入純 ASGI `receive()` 包裝強制 512 KB 請求體上限（含 chunked，超限回 `413 CONTENT_TOO_LARGE`）；於 `src/scheduling/api.py` 掛載分層限流（建單僅於 `202` 扣減核心額度，排除 `409`、`422` 與冪等重播；已登入讀取依 `user_id`、訪客讀取依 `client_ip` 放寬至 300/min 照顧診所共用 NAT）；於 `tests/test_priority_queue_and_rate_limit.py` 完整驗證 `429 RATE_LIMITED`、`413`、排除 `409`/`422`/重播與更換 `X-Guest-Session-Id` 仍受 IP 限流（`uv run pytest tests/test_priority_queue_and_rate_limit.py`）。

## 3. 前端輪詢降頻退避、忙線等待動畫、設定頁限流回饋與訪客轉登入承接（`UI-REQ-025` / `UI-REQ-027`）

- [ ] 3.1 更新 `web/src/runs.ts`、`web/src/RunStatus.tsx`、`web/src/ScheduleView.tsx` 與 `web/src/style.css`：調降輪詢頻率（`QUEUED: 2000ms`、`RUNNING: 1200ms`、報告 `1500ms`）並遇 `429`/`503` 解析 `Retry-After` 退避；`RunStatus.tsx` 於 `QUEUED` 顯示動態 `...` 動畫（支援 `prefers-reduced-motion`）、前方尚有 `queueAhead` 筆及訪客登入優先提示。
- [ ] 3.2 更新 `web/src/auth.tsx`、`web/src/App.tsx` 與 `web/src/Settings.tsx`：設定頁讀取 `features.guestSchedulingEnabled` 提早顯示停用橫幅、完整處理 `429 RATE_LIMITED`／`503 SERVICE_BUSY`／`503 GUEST_SCHEDULING_DISABLED`／`413 CONTENT_TOO_LARGE` 且保留草稿；於 `/runs/*` 點擊登入時固定導回 `/settings` 並自動承接 `sessionStorage` 草稿至首次登入的全新空白帳號；新增 Playwright 測試驗證上述互動與退避（`npm --prefix web run build && uv run pytest tests/browser/test_browser_auth_and_split_storage.py tests/browser/test_execute_saved_month.py -q`）。

## 4. 文件同步與全套回歸

- [ ] 4.1 同步更新 `ARCHITECTURE.md` 與 `DESIGN.md`（記錄單工作空間活躍鎖、規模上限、硬超時看門狗、訪客心跳逾時與全部限流環境變數），執行完整建置與非 fuzz 測試套件驗證零回歸（`npm --prefix web run build && uv run pytest -m "not staffing_certified and not staffing_fuzz" -q`）。

## Workflow follow-up

- 待全部任務完成、測試通過並經使用者確認後，歸檔 `2026-12-25-priority-scheduling-queue-and-rate-limits` 並同步主規格，開立 PR 合併回 `main`。

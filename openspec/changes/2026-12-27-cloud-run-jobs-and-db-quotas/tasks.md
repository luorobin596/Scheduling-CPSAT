# Tasks

## 1. 資料庫遷移、租約逾時回收與持久化三層配額（`API-REQ-019` / `API-REQ-020`）

- [x] 1.1 新增 Expand-only 遷移 `src/scheduling/pg_migrations/0002_cloud_run_quotas_and_lease.sql` 與 `src/scheduling/schema_v7.sql`（保留既有 `0001_initial_v4.sql` 與 `schema_v6.sql` 不動），新增 `runs.heartbeat_at`、`runs_workspace_created_idx`、`runs_created_at_idx`、`daily_usage_counters`（僅存匿名整數計數）與 `solver_dispatch_state`；於 `src/scheduling/repository.py` 與 `src/scheduling/pg_repository.py` 實作租約回收（`reclaim_stale_running_runs`）、`touch_run_heartbeat`、三層配額原子檢核（單工作空間日 10／月 40 排除 `INTERNAL_ERROR` 與 `INTERRUPTED`、全站已登入每日 100 熔斷）、匿名訪客日額度預扣與釋放，並於 PostgreSQL 16 實測契約等價（`TEST_DATABASE_URL=... uv run --locked pytest tests/test_postgres_repository.py tests/test_cloud_run_and_quotas.py -k quota -q`）。

## 2. Cloud Run Job 有界排空執行器與派發器（`API-REQ-019` / `OPS-REQ-006`）

- [x] 2.1 新增 `src/scheduling/cloud_run.py`（`JobDispatcher` Protocol、`CloudRunJobDispatcher` 透過 Metadata Server OAuth2 token 與 `httpx` 呼叫 Cloud Run v2 Jobs REST API、以及測試用 `FakeJobDispatcher`）與 `src/scheduling/job_worker.py`（`python -m scheduling.job_worker` 有界排空入口：以 `FOR UPDATE SKIP LOCKED` 認領、`spawn` 子行程執行維持 `num_search_workers = 1`、每 10 秒更新 `heartbeat_at`、`soft_budget_sec=180`／`max_runs_per_job=10`、發布後同步呼叫 `ReportService(repo).ensure_report_for_run()`）；補齊單元測試驗證多筆排空、軟預算停止與失敗回收（`uv run --locked pytest tests/test_cloud_run_and_quotas.py -k job_worker -q`）。
- [x] 2.2 更新 `src/scheduling/config.py` 與 `src/scheduling/api.py` 納入全部 Change D 環境變數並接通 `SCHEDULING_EXECUTOR_MODE=cloud_run_job`：`web` 啟動時不執行全域 `recover_runs_on_startup()`，預設 `GET /readyz` 維持零資料庫查詢且不因無本地 `RunExecutor` 報錯；`POST /api/runs` 原子檢核三層配額（`429 QUOTA_EXCEEDED`／`503 SYSTEM_DAILY_QUOTA_REACHED`）並於並發上限內協調派發；`GET /api/runs/{runId}` 執行惰性租約回收與逾 15 秒 `QUEUED` 自癒補派；以 API 測試驗證完整流程與 `inline` 零回歸（`uv run --locked pytest tests/test_cloud_run_and_quotas.py -k dispatch -q`）。

## 3. 同步隔離訪客服務、Turnstile 驗證與條件式 CSP（`API-REQ-019` / `API-REQ-020` / `OPS-REQ-006`）

- [x] 3.1 新增 `src/scheduling/turnstile.py`（`TurnstileVerifier` Protocol、`HttpTurnstileVerifier` 與 `FakeTurnstileVerifier`）及獨立 `guest_worker` ASGI 入口（僅暴露 `GET /healthz` 與 `POST /_internal/guest-solve`，嚴禁匯入或開啟資料庫）；更新 `src/scheduling/ops.py` 僅於 `turnstile_site_key` 非空時在主站 CSP 放行 `https://challenges.cloudflare.com`；更新 `src/scheduling/api.py` 於 `SCHEDULING_GUEST_WORKER_URL` 啟用時驗證 Turnstile（失敗回 `403 TURNSTILE_VERIFICATION_FAILED` 不扣額度）、預扣匿名訪客日額度、攜帶 Metadata ID token 同步轉發（`budgetMs <= 45000`，`5xx`/`503`/逾時自動釋放計數）、成功回 `200 OK` `{data: {sync: true, runView, reportHtml}}`，並於 `/api/auth/me` 暴露 `features.guestSyncMode` 與 `features.turnstileSiteKey`；補齊單元與整合測試（`uv run --locked pytest tests/test_cloud_run_and_quotas.py -k guest -q`）。

## 4. 前端配額警示、Turnstile 元件與同步訪客分頁暫存（`UI-REQ-028`）

- [x] 4.1 新增 `web/src/guestStorage.ts`（`clinic_guest_sync_runs_v1` 最多保留最近 3 筆 `{runView, reportHtml}`，捕捉 `QuotaExceededError`，並於登出／刪帳／`pagehide` 清除）；更新 `web/src/auth.tsx`、`web/src/Settings.tsx`、`web/src/ScheduleView.tsx` 與 `web/src/RunStatus.tsx`：平時不顯示額度計數條（4B），針對 `429 QUOTA_EXCEEDED`／`503 SYSTEM_DAILY_QUOTA_REACHED`／`403 TURNSTILE_VERIFICATION_FAILED` 顯示中文警示並保留草稿；未登入啟用 Turnstile 時渲染驗證元件並傳送 `turnstileToken`；同步訪客成功收到 `{runView, reportHtml}` 後直接存入分頁 `sessionStorage` 並導向班表頁渲染與透過 `blob:` 列印；新增 Playwright E2E 測試並建置驗證（`npm --prefix web run build && uv run --locked pytest tests/browser/test_browser_auth_and_split_storage.py tests/browser/test_execute_saved_month.py -q`）。

## 5. 容器 `${PORT}`、Cloud Run 部署與四層限流手冊、文件同步與全套回歸（`OPS-REQ-006`）

- [x] 5.1 更新 `Dockerfile` 改讀 `${PORT:-8000}`（含 `HEALTHCHECK`）並確認建置映像維持 `< 450 MB` 且相容 `SCHEDULING_ROLE=web|solver_job|guest_worker`；新增 `docs/cloud-run-deployment.md`（涵蓋 `asia-east1` 部署指令、四層防爆帳單限流、GCP USD 1/5/10 預算警報、Cloud Scheduler 每日加密 R2 備份與 `FUT-005` 驗收檢查）；同步更新 `.env.example`、`ARCHITECTURE.md`、`DESIGN.md`、`PLAN.md` 與 `docs/release-runbook.md`（一併修正 Change C 舊註記）；執行完整非 fuzz 套件與 `openspec validate --all --strict` 確認零回歸（`npm --prefix web run build && uv run --locked pytest -m "not staffing_certified and not staffing_fuzz" -q && openspec validate --all --strict`）。

## 本機驗收紀錄

- 非 fuzz 回歸套件共 309 項通過，排除 71 項 staffing_certified 與 staffing_fuzz 測試。

- PostgreSQL 16 實測五個工作空間同時送單，將全站日上限設為 2，結果受理 2 筆、拒絕 3 筆。五個派發請求並行時取得 2 個名額。
- Docker 建置測得 304,400,649 bytes，使用非 root 帳號，虛擬環境由 root 擁有。Web 以 PORT=8080 回應健康與就緒探針，solver_job 讀取 PostgreSQL 工作後回寫 SOLVED 和凍結 HTML，再自行退出。
- Web 以本機 HTTP 呼叫 guest_worker 容器取得同步班表與 HTML，資料庫僅增加匿名計數。Playwright 驗證人機驗證權杖送出、配額錯誤保留草稿、分頁班表、blob 列印與 pagehide 清除。
- Metadata、Jobs REST 與 Turnstile 使用測試替身。正式 IAM、外部服務、預算與備份還原演練仍須依 [Cloud Run 部署手冊](../../../docs/cloud-run-deployment.md) 進行 FUT-005 驗收。

## Workflow follow-up

- 待使用者審閱規格並確認開始實作、全部任務完成且通過驗收後，歸檔 `2026-12-27-cloud-run-jobs-and-db-quotas` 並同步主規格，開立 PR 合併回 `main`。

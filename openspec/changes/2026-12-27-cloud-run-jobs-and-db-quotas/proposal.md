# Proposal

## Why

5～50 間診所的排班高度集中於月底月初數日，若採 24 小時常駐 VPS 每月固定支出約 NT$ 420～810；改採 Google Cloud Run（`asia-east1` Tier 1）按秒計費搭配免費額度，運算費可壓至趨近 NT$ 0（總月費約 NT$ 30～150）。然而現行程式假設單一常駐容器內之執行緒、本機記憶體暫存與記憶體滑動視窗限流，直接部署至會縮容到 0 且請求間凍結 CPU 的 Cloud Run 會造成背景求解卡死、訪客結果蒸發、擴容誤殺健康工作及跨實例限流歸零，因此需建立雙軌執行模式、資料庫持久化配額、全站熔斷與同步隔離訪客架構。

## What Changes

- **雙軌執行模式與單一映像三角色**：保留既有 `SCHEDULING_EXECUTOR_MODE=inline`（本機開發、快速測試與 VPS 單容器零回歸），新增 `cloud_run_job` 模式；同一份輕量 Docker 映像（`< 450 MB`）支援 `${PORT:-8000}` 並依 `SCHEDULING_ROLE=web|solver_job|guest_worker` 啟動同源 Web API、求解 Job 或內部同步訪客服務。
- **Cloud Run Jobs 有界排空與租約回收**：已登入排班寫入資料庫後由派發器啟動獨立 `clinic-solver` Job（`1 vCPU / 2 GiB`，維持 `num_search_workers = 1`），全站最多並行 `2` 個 Job，算完順手排空下一筆 `QUEUED` 並產出凍結 HTML 報告。Web 擴容冷啟動不再執行全域 `recover_runs_on_startup()`，改採 `RUNNING` 租約逾時（`heartbeat_at`）惰性回收，避免誤殺健康 Job。
- **同步隔離訪客求解（零 DB 名單落盤、零 Redis）**：新增獨立內部 Cloud Run Service `clinic-guest`（`min=0, max=2, concurrency=1, 1 vCPU / 2 GiB`，僅允許 IAM 內部呼叫），`POST /api/guest/runs` 經 Cloudflare Turnstile 驗證與匿名全站訪客每日計數後同步轉發求解（上限 `45` 秒），直接回傳完整 `{runView, reportHtml}` 存入訪客瀏覽器分頁 `sessionStorage` 檢視與列印，資料庫不儲存任何訪客設定、員工名單或班表。
- **資料庫持久化三層防爆帳單配額**：新增僅追加的 PostgreSQL 與 SQLite 遷移，實作不受縮容歸零影響之硬配額：單診所同時最多 1 活躍（既有原子鎖）、單診所每日 `10` 次（滑動 24 小時）／每月 `40` 次（台北時間，排除 `INTERNAL_ERROR` 與 `INTERRUPTED`）→ `429 QUOTA_EXCEEDED`、全站已登入每日總熔斷 `100` 次 → `503 SYSTEM_DAILY_QUOTA_REACHED`、以及全站匿名訪客每日總上限 `30` 次。
- **前端配額警示、Turnstile 與同步訪客結果承接**：設定頁依方案 4B 平時不顯示剩餘額度數字，僅於超限或驗證失敗時顯示友善中文警示並保留草稿；未登入啟用 Turnstile 時顯示驗證元件；同步訪客模式將回傳結果存入分頁 `sessionStorage` 供班表頁與 `blob:` 列印讀取，關頁或登出即清除。
- **Cloud Run 部署與四層限流手冊**：新增 `docs/cloud-run-deployment.md`（涵蓋 Cloudflare Free 邊緣限流／WAF／Turnstile、資料庫配額、Cloud Run 硬上限與 USD 1/5/10 預算警報、Cloud Scheduler 每日加密 R2 備份），並同步更新 `.env.example`、`ARCHITECTURE.md`、`DESIGN.md`、`PLAN.md` 與 `docs/release-runbook.md`（一併修正 Change C 舊註記）。

## Capabilities

### New Capabilities

（無新增能力目錄；全數沿用既有能力邊界。）

### Modified Capabilities

- `scheduling-service`: 新增 `API-REQ-019`（Cloud Run Jobs 雙軌排班執行、租約回收與同步隔離訪客求解）與 `API-REQ-020`（資料庫持久化日／月配額、全站熔斷與訪客 Turnstile 驗證）。
- `service-operations`: 新增 `OPS-REQ-006`（Cloud Run 無伺服器容器契約、內部角色隔離與防爆帳單運維）。
- `configuration-ui`: 新增 `UI-REQ-028`（資料庫配額超限回饋、訪客 Turnstile 驗證與同步結果分頁暫存）。

## Non-Goals

- 不將前端拆至 Cloudflare Pages（維持 Cloud Run 同源提供 `web/dist` 與 `/api/*`，搭配 Cloudflare Proxy 長快取 `/assets/*`）。
- 不導入 Redis／Upstash 等外部記憶體服務。
- 不變更 CP-SAT `num_search_workers = 1` 不變量，不實作多執行緒求解。
- 不於設定頁常駐顯示帳號剩餘額度計數條（依決策 4B）。
- 不實作自動切斷 GCP Billing 帳號之自動化關機函式（採硬上限參數與預算警報通知）。

## Impact

- 後端模組：`src/scheduling/config.py`、`src/scheduling/pg_migrations/0002_cloud_run_quotas_and_lease.sql`、`src/scheduling/schema_v7.sql`、`src/scheduling/repository.py`、`src/scheduling/pg_repository.py`、`src/scheduling/api.py`、`src/scheduling/ops.py`，以及新增 `src/scheduling/cloud_run.py`、`src/scheduling/job_worker.py`、`src/scheduling/turnstile.py`。
- 前端模組：`web/src/auth.tsx`、`web/src/Settings.tsx`、`web/src/ScheduleView.tsx`、`web/src/RunStatus.tsx`，以及新增 `web/src/guestStorage.ts`。
- 容器與文件：`Dockerfile`（支援 `${PORT:-8000}`）、`.env.example`、`docs/cloud-run-deployment.md`、`docs/release-runbook.md`、`ARCHITECTURE.md`、`DESIGN.md`、`PLAN.md`。
- 外部依賴與部署：維持零重型 Google Cloud SDK（以既有 `httpx` 呼叫 GCP Metadata Server 與 Cloud Run REST API），容器映像維持 `< 450 MB`。

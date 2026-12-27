# Design

## Context

承接 Change A（安全標頭、Fail-Closed 同源防護、帳號硬刪除）、Change B（託管 PostgreSQL `PostgresRepository`、統一鎖序、`FOR UPDATE SKIP LOCKED`、輕量化 `< 450 MB` 映像）與 Change C（單工作空間活躍鎖、規模上限、512 KB 上限、硬超時看門狗、訪客草稿承接），本變更為 5～50 間診所提供 Google Cloud Run（`asia-east1` Tier 1）低成本無伺服器執行路徑，同時維持本機／VPS 既有 `inline` 模式零回歸。動機與範圍見 [proposal.md](proposal.md)。

```text
  Browser (Tab sessionStorage stores guest drafts & sync results)
     |
     v
+-------------------------------------------------------------------+
| Cloudflare Proxy (Free: CDN /Assets Cache / 1 Rate Limit / WAF)   |
+-------------------------------------------------------------------+
     |
     v
+-------------------------------------------------------------------+
| Cloud Run Service: clinic-api (asia-east1, 1 vCPU/1 GiB, max=2)   |
|  - Same-origin web/dist + FastAPI (--cpu-throttling, min=0)       |
|  - DB quota checks + global daily circuit breakers                |
|  - Turnstile verification for guest runs                          |
+------------------+------------------------------+-----------------+
                   |                              |
  (SQL + atomic    |                              | (IAM-auth POST
   quota / kick)   |                              |  /_internal/guest-solve)
                   v                              v
         +-------------------+          +-------------------------------+
         | Neon PostgreSQL   |          | Cloud Run Service (internal): |
         | (ap-southeast-1)  |          | clinic-guest                  |
         | - runs (+lease)   |          | - 1 vCPU / 2 GiB, min=0       |
         | - run_results     |          | - max=2, concurrency=1        |
         | - reports (HTML)  |          | - zero DB connection          |
         | - daily counters  |          | - max 45s solve + HTML        |
         +---------+---------+          +-------------------------------+
                   ^
                   | (FOR UPDATE SKIP LOCKED, Bounded Drain)
         +---------+---------------------------------+
         | Cloud Run Job: clinic-solver              |
         | - 1 vCPU / 2 GiB, max-retries=0           |
         | - max concurrent jobs = 2 (DB guarded)    |
         | - task-timeout=300s, soft budget=180s     |
         | - num_search_workers=1 + ReportService    |
         +-------------------------------------------+

         +-------------------------------------------+
         | Cloud Scheduler -> Backup Job -> R2 (age) |
         +-------------------------------------------+
```

## Goals / Non-Goals

**Goals:**
- 保持單一 Docker 映像（`< 450 MB`）與零重型 GCP SDK（僅以既有 `httpx` 呼叫 GCP Metadata Server 與 Cloud Run Jobs REST API）。
- 在 `cloud_run_job` 模式下，Web 端擴容與縮容不影響已派發之健康 Job、不遺失訪客結果、且不讓跨實例重設導致配額失效。
- 以多層硬上限將極端惡意攻擊或 bug 之最壞單日帳單鎖死在可承受範圍。

**Non-Goals:**
- 不拆 Cloudflare Pages、不導入 Redis／Upstash、不改動 CP-SAT `num_search_workers = 1`、不在設定頁常駐顯示剩餘額度（決策 4B）。

## Decisions

### D1. 雙軌執行模式、單映像三角色與 `${PORT:-8000}`

- **角色分離（`SCHEDULING_ROLE=web|solver_job|guest_worker`）**：
  - `web`（預設）：啟動 FastAPI 同源服務。搭配 `SCHEDULING_EXECUTOR_MODE=inline`（預設）沿用既有 `RunExecutor` 背景執行緒；搭配 `SCHEDULING_EXECUTOR_MODE=cloud_run_job` 時不啟動本地 `RunExecutor`，改由 `JobDispatcher` 派發 `clinic-solver` Job。
  - `solver_job`：執行 `python -m scheduling.job_worker`，不開啟 HTTP 埠，完成有界排空後正常退出（exit 0）。
  - `guest_worker`：啟動精簡 ASGI App，僅暴露 `GET /healthz` 與 `POST /_internal/guest-solve`（GCP 部署設 `--no-allow-unauthenticated`，僅授與 `clinic-api` Service Account `roles/run.invoker`），嚴禁開啟任何資料庫連線或匯入 Repository。
- **`Dockerfile` 監聽埠**：`CMD` 改由 `sh -c` 啟動 `uvicorn` 綁定 `--port "${PORT:-8000}"`（`HEALTHCHECK` 同步讀 `PORT`），同時相容既有 `docker-compose.yml`（8000）與 Cloud Run（預設 8080）。

### D2. 有界排空（Bounded Drain）Cloud Run Solver Job 與租約逾時回收

- **為何選有界排空（3A）而非每筆單獨起 Job（3B）**：單次冷啟動（容器 + Python + `ortools` + Neon 喚醒）約 3～6 秒；3A 在同一 Job 實例內透過既有 `spawn` 子行程逐筆求解並回收記憶體，隔離性與 3B 等同，但月底尖峰多診所並行時可大幅減少重複冷啟動與 API 呼叫。
- **派發器介面（`src/scheduling/cloud_run.py`）**：
  - 定義 `JobDispatcher` Protocol：`dispatch_solver_job() -> bool`。
  - `CloudRunJobDispatcher` 透過 `http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/token` 取得短效 OAuth2 token，呼叫 Cloud Run v2 REST `POST .../jobs/{job}:run`。
  - 測試注入 `FakeJobDispatcher`，零外部網路依賴。
- **並發上限與競態協調**：
  - 以資料庫單列 `solver_dispatch_state(singleton_id, last_dispatched_at, inflight_dispatches)` 搭配 `SELECT COUNT(*) FROM runs WHERE job_state = 'RUNNING'` 與 `SCHEDULING_CLOUD_RUN_MAX_CONCURRENT_JOBS`（預設 `2`）協調：派發前在短交易內檢查活躍執行數與 30 秒內尚未認領的派發數總和是否 `< max_concurrent_jobs`，避免兩台 Web 容器同時觸發超額 Job。
- **Job 執行週期（`src/scheduling/job_worker.py`）**：
  - 單次 Job 預設 `1 vCPU / 2 GiB`、`task-timeout=300s`、`max-retries=0`。
  - 迴圈呼叫 `repo.claim_next_queued_run()`（既有 PostgreSQL `FOR UPDATE SKIP LOCKED`），在 `soft_budget_sec=180` 且完成筆數 `< max_runs_per_job=10` 前連續排空；若佇列清空即結束退出。
  - 每筆工作以獨立 `spawn` 子行程執行（沿用 `worker.py` 與 `budgetMs + 15s` 硬超時看門狗），求解期間定期更新 `runs.heartbeat_at`（每 10 秒），成功發布後立即同步呼叫 `ReportService(repo).ensure_report_for_run()` 產生凍結 HTML 報告（毫秒級 Jinja2）。
- **租約逾時回收（取代 Web 啟動全域 `INTERRUPTED`）**：
  - 在 `cloud_run_job` 模式下，Web 冷啟動**不得**呼叫全域 `recover_runs_on_startup()`。
  - 改由 `reclaim_stale_running_runs(grace_seconds=60)` 於建立排班、查詢進度或 Job 啟動時惰性執行：將 `job_state = 'RUNNING'` 且 `COALESCE(heartbeat_at, started_at, created_at) + (budget_ms / 1000.0 + grace_seconds) < now` 的孤兒工作條件式更新為 `FAILED`（`INTERNAL_ERROR` / `WORKER_LEASE_EXPIRED`），釋放單工作空間活躍鎖。
  - **自癒補派**：`GET /api/runs/{runId}` 若見該筆仍處於 `QUEUED` 且 `created_at` 逾 15 秒未認領，同時 `solver_dispatch_state` 超過 15 秒無新派發，即補觸發一次 `dispatch_solver_job()`（防止極端情況下 `202` 寫庫成功但 Cloud Run API 瞬斷導致工作永遠無人認領）。

### D3. Expand-Only 資料表遷移與持久化三層配額

- **新增遷移（不更動既有 `0001_initial_v4.sql` 與 `schema_v6.sql`）**：
  - PostgreSQL：`src/scheduling/pg_migrations/0002_cloud_run_quotas_and_lease.sql`
  - SQLite：`src/scheduling/schema_v7.sql`
  - 變更內容：
    1. `runs` 新增可空欄位 `heartbeat_at TIMESTAMPTZ`（SQLite 為 `TEXT`），並補索引 `runs_workspace_created_idx (workspace_id, created_at)` 與 `runs_created_at_idx (created_at)`。
    2. 新增匿名計數表 `daily_usage_counters (day_taipei TEXT PRIMARY KEY, guest_runs INTEGER NOT NULL DEFAULT 0, updated_at TIMESTAMPTZ/TEXT NOT NULL)`（嚴格僅記當日匿名訪客整數次數，零 IP／名單／個資）。
    3. 新增協調表 `solver_dispatch_state (singleton_id INTEGER PRIMARY KEY CHECK (singleton_id = 1), last_dispatched_at TIMESTAMPTZ/TEXT, inflight_dispatches INTEGER NOT NULL DEFAULT 0)`。
- **三層配額檢核（僅於非冪等重播、非 `409`/`422` 確認，於建立交易內原子執行）**：
  1. 既有單工作空間活躍原子鎖（`409 ACTIVE_RUN_EXISTS`）。
  2. 單診所每日／每月上限（計入條件：`outcome IS NULL OR outcome NOT IN ('INTERNAL_ERROR')` 且 `job_state != 'INTERRUPTED'`）：
     - 滑動 24 小時 `>= SCHEDULING_MAX_RUNS_PER_WORKSPACE_DAY`（預設 `10`）→ `429 QUOTA_EXCEEDED`。
     - 台北時間（`Asia/Taipei`）當月曆月 `>= SCHEDULING_MAX_RUNS_PER_WORKSPACE_MONTH`（預設 `40`）→ `429 QUOTA_EXCEEDED`。
  3. 全站已登入每日總熔斷（台北曆日）：`>= SCHEDULING_GLOBAL_MAX_AUTH_RUNS_PER_DAY`（預設 `100`）→ `503 SYSTEM_DAILY_QUOTA_REACHED`。
- **完整新增環境變數清單（對齊 `config.py` 與 `.env.example`）**：
  - `SCHEDULING_EXECUTOR_MODE=inline`（`inline` | `cloud_run_job`）
  - `SCHEDULING_ROLE=web`（`web` | `solver_job` | `guest_worker`）
  - `SCHEDULING_CLOUD_RUN_PROJECT=`、`SCHEDULING_CLOUD_RUN_REGION=asia-east1`、`SCHEDULING_CLOUD_RUN_SOLVER_JOB=clinic-solver`
  - `SCHEDULING_CLOUD_RUN_MAX_CONCURRENT_JOBS=2`、`SCHEDULING_JOB_SOFT_BUDGET_SEC=180`、`SCHEDULING_RUN_LEASE_GRACE_SEC=60`
  - `SCHEDULING_GUEST_WORKER_URL=`、`SCHEDULING_GUEST_SYNC_MAX_BUDGET_MS=45000`
  - `SCHEDULING_MAX_RUNS_PER_WORKSPACE_DAY=10`、`SCHEDULING_MAX_RUNS_PER_WORKSPACE_MONTH=40`
  - `SCHEDULING_GLOBAL_MAX_AUTH_RUNS_PER_DAY=100`、`SCHEDULING_GLOBAL_MAX_GUEST_RUNS_PER_DAY=30`
  - `CLOUDFLARE_TURNSTILE_SITE_KEY=`、`CLOUDFLARE_TURNSTILE_SECRET_KEY=`

### D4. 同步隔離訪客服務、Turnstile 驗證與前端 `sessionStorage` 暫存

- **Turnstile 驗證（`src/scheduling/turnstile.py`）**：
  - `TurnstileVerifier` Protocol（`HttpTurnstileVerifier` 呼叫 `https://challenges.cloudflare.com/turnstile/v0/siteverify`，測試注入 `FakeTurnstileVerifier`）。
  - 僅在 `CLOUDFLARE_TURNSTILE_SECRET_KEY` 已設定時強制驗證 `turnstileToken`；驗證失敗直接回 `403 TURNSTILE_VERIFICATION_FAILED`，不扣匿名訪客額度亦不呼叫 `clinic-guest`。
  - `ops.py` 僅於 `turnstile_site_key` 非空時在 `MAIN_SITE_CSP` 加入 `https://challenges.cloudflare.com`（`script-src` 與 `frame-src`）。
- **同步轉發流程（`clinic-api` → `clinic-guest`）**：
  - 當 `SCHEDULING_GUEST_WORKER_URL` 已設定（`guestSyncMode = true`）：
    1. `POST /api/guest/runs` 先執行輸入驗證、規模上限、`budgetMs <= 45000` 與缺漏確認（不扣額度）。
    2. 驗證 Turnstile token。
    3. 原子檢查並預扣 `daily_usage_counters.guest_runs < SCHEDULING_GLOBAL_MAX_GUEST_RUNS_PER_DAY`（預設 `30`）。
    4. 透過 Metadata Server ID token（`audience = SCHEDULING_GUEST_WORKER_URL`）呼叫 `POST {url}/_internal/guest-solve`（timeout 75s）。
    5. 若 `clinic-guest` 回 `429`/`503`/網路逾時/5xx，原子釋放該次預扣計數並回 `503 SERVICE_BUSY`（附 `Retry-After: 30` 與引導登入訊息）。
    6. 成功後直接回 `200 OK` `{data: {sync: true, runView, reportHtml}}`。
- **前端 `sessionStorage` 同步結果暫存（`web/src/guestStorage.ts`）**：
  - 以 `clinic_guest_sync_runs_v1` 儲存最多最新 3 筆 `{runView, reportHtml}`（保護約 5 MB 配額上限）；登出、刪除帳號與 `pagehide`（非 bfcache）一併清除。
  - `ScheduleView.tsx` 與 `RunStatus.tsx` 在未登入且 `runId` 命中本地 `sessionStorage` 時直接渲染完整月班表與透過 `blob:` 開啟凍結報告／列印 PDF，零伺服器查詢。

### D5. 防爆帳單四層運維手冊（`docs/cloud-run-deployment.md`）

1. **Cloudflare 邊緣**：Free 方案 1 條複合 Expression Rate Limit Rule 罩住 `/api/runs`、`/api/guest/runs` 與 `/api/auth/google/`（`5 req / 10s` per IP），搭配 WAF Custom Rules（TW 地理 Challenge／非本網域 Referer 阻擋）與 Turnstile。
2. **帳號與訪客驗證**：`turnstileToken` 驗證＋匿名訪客全站每日上限。
3. **資料庫持久化配額**：單診所 1 活躍＋日 10／月 40＋全站已登入 100／日熔斷。
4. **GCP 硬上限與告警**：`clinic-api`（`max-instances=2, min=0, 1 vCPU/1 GiB, --cpu-throttling`）、`clinic-solver`（`1 vCPU/2 GiB, max-retries=0, task-timeout=300s`，全站並行上限 `2`）、`clinic-guest`（`max-instances=2, concurrency=1, 1 vCPU/2 GiB`）、Budget Alert USD 1 / 5 / 10（明註僅通知不會自動停機），以及 Cloud Scheduler 每日執行備份 Job 上傳加密 `pg_dump` 至 Cloudflare R2。

## Risks / Trade-offs

- **[冷啟動延遲]** → `clinic-solver` 與 `clinic-guest` 縮容到 0 後首次啟動需約 3～6 秒；透過有界排空（3A）減少多診所並行時的重複冷啟動，訪客 45 秒上限＋6 秒冷啟動 ≈ 51 秒仍遠低於 Cloudflare 免費代理 100 秒逾時線。
- **[GCP Budget Alert 不會自動停機]** → 不依賴預算警報止血，真正的財務保險絲由 `max-instances`、`max_concurrent_jobs`、`task-timeout` 與 DB 全站每日熔斷（100 登入＋30 訪客）硬性鎖死（單日極端滿載成本控制在台幣百元內）。
- **[Cloudflare Free 僅有 1 條 Rate Limit Rule]** → 以單一複合 Expression 覆蓋核心寫入與登入端點，搭配 WAF Custom Rules 與應用層 Change C + DB 配額互補。
- **[`sessionStorage` 容量上限約 5 MB]** → 限制 `clinic_guest_sync_runs_v1` 最多保留最近 3 筆，超過時 FIFO 淘汰最舊一筆，並在寫入捕獲 `QuotaExceededError` 時提示先列印另存。

## Migration Plan

- 維持預設 `SCHEDULING_EXECUTOR_MODE=inline` 與 `SCHEDULING_ROLE=web`，所有既有本機開發、CI 與 VPS 部署完全零破壞相容。
- PostgreSQL 透過既有機制自動以 `DATABASE_URL_DIRECT` 冪等套用 Expand-only `0002_cloud_run_quotas_and_lease.sql`（全數 `ADD COLUMN IF NOT EXISTS`／`CREATE TABLE IF NOT EXISTS`／`CREATE INDEX IF NOT EXISTS`），舊版映像同時相容，支援零停機回滾。

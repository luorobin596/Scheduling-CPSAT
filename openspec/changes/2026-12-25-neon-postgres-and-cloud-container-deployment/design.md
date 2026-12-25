# Design

## Context

依 [docs/cloud-deployment-cost.md](../../../docs/cloud-deployment-cost.md) 與 Issue #21 審查裁決，5～20 間（延伸至 100 間）正式部署採**單一同源全雲端拓樸**：
- 入口與 CDN／WAF：**Cloudflare Proxy**（免費方案，確認狀態：待網域接入時套用）
- 運算主機：**亞太區 2 vCPU / 4 GB RAM VPS**（新加坡／東京節點），以 **Caddy**（TLS 反向代理）對接**單一 Docker 容器**（FastAPI 同源提供 `web/dist` 與 `/api/*`，容器不對公網暴露埠）
- 主資料庫：**Neon Free PostgreSQL**（確認狀態：已由使用者選定；>20 間或 compute-hours 達 80% 升級 Neon Launch）
- 異地備份與監控：**Cloudflare R2（10 GB 免費）每日加密 `pg_dump`** ＋ **外部 5 分鐘 `/healthz` 存活告警**

100 間以上才進入 `PLAN.md` 6.5 拆分 `SCHEDULING_ROLE=web|worker`、獨立 `scheduling-worker`、分散式 Worker Lease、Redis 訪客暫存與多副本限流；本階段維持單容器高可靠性、零空轉省額度、並保持模組介面乾淨以利未來擴充。

## Goals / Non-Goals

**Goals:**
- 以 `psycopg[binary,pool]`（v3，不引入 ORM）實作與 SQLite 100% 契約等價的 `PostgresRepository`，涵蓋 `auth.py`、`report_store.py` 與三層分離儲存，並將與 SQL 無關之共用邏輯抽出至 `storage_shared.py` 避免維護雙份漂移。
- 根治 Neon Free 永不休眠風險：`RunExecutor` 改純事件驅動喚醒（閒置零 SQL）、連線池 `min_size=0, max_idle=180`、容器與外部探針只打零 DB 查詢之 `/healthz`。
- 保住 Canonical SHA-256 逐位元等價（快照 JSON 欄位採 PG `TEXT` 而非 `JSONB`）、Check-Then-Write 全面加 `FOR UPDATE`／`ON CONFLICT DO NOTHING RETURNING`、冷啟重試絕不重試非冪等 `COMMIT`。
- 交付對齊 `.nvmrc`（`node:24-slim`）之輕量化 Multi-stage `Dockerfile`（`< 450 MB`、非 root、Python `urllib.request` 健康探針）、無公網埠暴露之 `docker-compose.yml`（含 `json-file` log rotation、`mem_limit`、`stop_grace_period: 75s` 搭配 `runner.stop(drain_timeout=65s)` 優雅排空）、CI `docker-smoke`＋Trivy 掃描與每日加密 R2 備份腳本及 `docs/release-runbook.md`。

**Non-Goals:**
- 不實作 `SCHEDULING_ROLE=web|worker`、`scheduling-worker` CLI、分散式 Worker Lease／心跳表與 Redis 訪客暫存（全數歸 6.5 階段）。
- 不改寫為 SQLAlchemy ORM，不移除本機 SQLite 開發與單元測試支援。

## Decisions

### D1. 共用業務邏輯抽離與 `PostgresRepository` 契約等價

- **抽離共用模組（`src/scheduling/storage_shared.py`）**：將與資料庫方言無關之輸入正規化、缺漏名單比對、Canonical JSON 序列化與雜湊、快照驗證組裝與視圖格式化抽出共用，SQLite `Repository` 與 `PostgresRepository` 僅負責交易與 SQL 執行，避免雙份 2,000 行漂移。
- **補齊 `auth.py` 與 `report_store.py` 契約**：
  - 將 `auth.py` 內原本直打 SQLite `users`／`auth_sessions` 之 SQL 收進 Repository 介面方法（`upsert_google_user`、`create_auth_session`、`get_auth_session_by_hash`、`revoke_auth_session` 等），讓 `AuthService` 完全資料庫方言無關。
  - `deliveries` 資料表新增 `seq BIGINT GENERATED ALWAYS AS IDENTITY`（SQLite 維持對應遞增順序）取代 PostgreSQL 不存在之 `d.rowid` 排序。
- **型別與逐位元等價紅線**：
  - **快照與設定 JSON 欄位**（`input_json`、`normal_json`、`final_json`、`validation_json`、`data_json`、`settings_json`、`leave_json`、`configuration_json` 等）：於 PostgreSQL 使用 **`TEXT`**（搭配 `CHECK (col::json IS NOT NULL)` 驗證合法 JSON），**嚴格不用 `JSONB`**，確保讀出位元組與 Canonical SHA-256 雜湊逐位元等價。
  - **時間欄位**：於 PostgreSQL 統一使用 **`TIMESTAMPTZ`**，寫入帶 UTC 時區、讀出於 Repository 層統一轉為 UTC ISO-8601 字串（`dt.astimezone(UTC).isoformat()`），對外 API 格式零差異。
  - **並發安全**：所有 Check-Then-Write（冪等鍵建立、員工編號配發、`claim_next_queued_run`、單工作空間活躍檢查、帳號刪除鎖定）於交易內全面補上 `FOR UPDATE` 或 `INSERT ... ON CONFLICT DO NOTHING RETURNING`，並在 `runs` 表建立部分唯一索引 `UNIQUE(workspace_id) WHERE job_state IN ('QUEUED', 'RUNNING')`。
  - **例外對應**：`api.py` 攔截 `psycopg.OperationalError`、`psycopg_pool.PoolTimeout` 等資料庫瞬斷／連線逾時例外，回傳明確 `503 Service Unavailable`（`error.code = "DATABASE_BUSY"`）與 `Retry-After`，不洩漏內部堆疊或連線字串。

### D2. Neon Free 連線池、休眠友善排程與編號遷移目錄

- **雙連線字串分離**：
  - `DATABASE_URL`：應用執行期連線池（Neon pooled endpoint），設定 `prepare_threshold=None`（相容 PgBouncer transaction pooling）、`connect_timeout=10`、`sslmode=require`（本機測試可顯式設 `sslmode=disable`），`ConnectionPool(min_size=0, max_size=5, max_idle=180, check=ConnectionPool.check_connection)`，確保閒置 3 分鐘自動收掉所有連線不阻礙 Neon 休眠。
  - `DATABASE_URL_DIRECT`：Schema 遷移直連（Neon direct endpoint，未設時回退 `DATABASE_URL`）。
- **編號遷移目錄與交易鎖**：
  - 建立 `src/scheduling/pg_migrations/0001_initial_v4.sql`（未來變更遞增 `0002_*.sql`，遵循 Expand/Contract 原則）。
  - 遷移執行於交易內先下 `SET LOCAL lock_timeout = '10s'` 與 **`SELECT pg_advisory_xact_lock(<constant_key>)`**（交易結束自動釋放，無 session-level 漏解風險），依序套用未執行版本並寫入 `schema_migrations`。
- **安全冷啟重試邊界**：
  - 僅在「向連線池取得連線」與「交易開始前／唯讀查詢」包最多 2 次短暫退避重試（0.5s、1.5s），處理 Neon Free 休眠冷啟（0.5–1s）；**絕不對已送出之非冪等 `COMMIT` 重試**。
- **純事件驅動 `RunExecutor`（閒置零 SQL）**：
  - 移除原本 `self._wake_event.wait(timeout=0.05)` 造成每 50ms 輪詢 DB 之行為；單容器內所有已登入與訪客排班皆經同行程呼叫 `executor.notify()`，因此 `_dispatch_loop` 在佇列清空後改為無期限等待 `self._wake_event.wait()`（僅於啟動復原、收到 `notify()`、剛跑完一筆工作或收到 `stop()` 時喚醒），系統閒置時對 PostgreSQL 查詢次數嚴格為 **0**。

### D3. 輕量化 Multi-stage `Dockerfile`、安全 `docker-compose.yml` 與優雅停機

- **Dockerfile 規格修正**：
  - **Builder 1（`node:24-slim`）**：對齊 `.nvmrc`（`24.22.1`），`npm ci && npm run build` 產出 `web/dist`。
  - **Builder 2（`python:3.12-slim` + `uv`）**：複製 `pyproject.toml`（補齊 `[build-system]` 使用 `hatchling` 或等效 PEP 517 backend，確保 `scheduling` 套件正規安裝至 `.venv`）、`uv.lock`、`src/`，執行 `uv sync --locked --no-dev`。
  - **Runtime（`python:3.12-slim`）**：僅複製建置完成之 `/app/.venv`、`/app/src`、`/app/web/dist`；`.dockerignore` 嚴格排除**主機** `.venv/`、`node_modules/`、`tests/`、`.git/`、`data/`、`.env*`（而 `.gitignore` 加 `!.env.example` 讓範本入版控）；非 root `appuser` 執行；**映像體積目標 `< 450 MB`**（務實反映 `ortools` 連帶 `numpy`/`pandas` 體積，零 Playwright／Chromium／中文字型）。
  - **`HEALTHCHECK`**：使用容器內建 Python `python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=3)"`（無需安裝 `curl`，且絕不打 `/readyz`）。
- **`docker-compose.yml` 與優雅停機**：
  - `app` 服務**不設公網 `ports:`**，僅設 `expose: ["8000"]` 透過內部網路對接 `caddy`（僅 `caddy` 綁定 `80`/`443`）；加 `mem_limit: 3g`、`logging: { driver: json-file, options: { max-size: "10m", max-file: "5" } }` 與 `stop_grace_period: 75s`。
  - `RunExecutor.stop(drain_timeout=65.0)`：收到 `SIGTERM` 時先停止認領新工作，最多等待 65 秒讓正在執行的 CP-SAT 子行程正常完成並發布結果，逾時才終止子行程，讓發布更新幾乎零中斷。
- **CI 容器與安全閘門**：
  - `.github/workflows/ci.yml` 新增：(1) PostgreSQL 16 service container 執行 `tests/test_postgres_repository.py`；(2) `docker-smoke` Job 實際建置 `Dockerfile`、檢查映像大小 `< 450 MB` 與非 root 身分、以 Trivy 掃描映像 `HIGH`/`CRITICAL` 漏洞，並啟動容器對接 Postgres 驗證 `/healthz` 與 `/readyz?deep=1`。

### D4. 每日加密 `pg_dump` → Cloudflare R2 備份、外部告警與發布手冊

- **為何 Neon Free 不能靠 PITR 當主備份**：Neon Free 僅保留 ≤ 24 小時歷史，誤刪或隔日才發現異常即無法復原。
- **備份方案（`scripts/backup_pg_to_r2.sh`）**：
  - VPS 透過 systemd timer / cron 每日凌晨以 `DATABASE_URL_DIRECT` 執行 `pg_dump --format=custom --no-owner` → `age`（或 `gpg` 對稱／公鑰）本地加密 → 上傳至 **Cloudflare R2**（10 GB 免費層，設定 30 天生命週期自動輪替）；腳本失敗時觸發告警。
  - **上線前必測**：`docs/release-runbook.md` 明定上線前必須實際從 R2 下載一份加密備份、解密並 `pg_restore` 到全新資料庫驗證資料完整可讀。
- **外部存活告警**：設定免費外部監控（如 UptimeRobot / Healthchecks.io）每 5 分鐘探測 `https://<domain>/healthz`（絕不打 `/readyz?deep=1` 以免喚醒 Neon），連續 2 次失敗即寄信／通知告警。
- **發布與三段式回滾（`docs/release-runbook.md`）**：
  1. 應用異常：切回前一版不可變映像 Tag（< 2 分鐘，同源前端與 API 原子一起回退）。
  2. 資料庫異常：24 小時內可用 Neon Branch/PITR（若升級至 Launch 則為 7 天），逾 24 小時由 R2 每日加密備份 `pg_restore` 還原並切回舊映像。
  3. 訪客流量異常：`GUEST_SCHEDULING_ENABLED=0` 一鍵降載保住已登入診所。

## Risks / Trade-offs

- **[單容器事件驅動下，若有意外手動直接改 DB 寫入 `QUEUED` 不會自動喚醒]** → 本階段單容器所有建單皆經同行程呼叫 `notify()`，啟動時亦會執行 `recover_runs_on_startup()` 並喚醒既有 `QUEUED`；未來 6.5 拆出獨立 Worker 時再搭配 Redis 佇列通知或 PostgreSQL `LISTEN/NOTIFY`。
- **[`TEXT` 存快照 JSON 較難在資料庫層直接做 JSONB 內部欄位索引]** → 業務查詢均以結構化純量欄（`workspace_id`, `month`, `job_state`, `created_at`）索引，不對快照內部欄位做 SQL 過濾；使用 `TEXT` 保住 Canonical SHA-256 逐位元等價遠比 JSONB 內部索引重要。
- **[Neon Free 超過 190 compute-hours／月遭自動暫停]** → 透過零空轉事件驅動＋`min_size=0`＋`/healthz` 零 DB 查詢大幅壓低喚醒時數，並於 `docs/release-runbook.md` 明定達 80% 額度即升級 Neon Launch。

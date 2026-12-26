# Proposal

## Why

依 [docs/cloud-deployment-cost.md](../../../docs/cloud-deployment-cost.md)、[PLAN.md](../../../PLAN.md) 里程碑 6.4 與 Issue #21 審查裁決，系統第一版對外試營運以 **5～20 間診所**（延伸至 100 間）為目標規模，定案為**單一同源全雲端拓樸**（`Cloudflare Proxy → 亞太區 4 GB VPS Caddy → 單一 Docker 容器（FastAPI 同源提供 web/dist 與 /api/*）＋ 託管 PostgreSQL`），正式上線不再使用本機單檔 SQLite。為避免託管免費層（Neon Free）因 50ms 空轉輪詢與預設連線池在 8～16 天內耗盡額度停機、並確保快照 SHA-256 逐位元等價與獨立異地加密備份，本變更完成 PostgreSQL 遷移、事件驅動排程器、輕量化單容器交付與發布／回滾手冊。

## What Changes

- **託管 PostgreSQL 持久化遷移與 Neon 休眠相容（保留本機 SQLite 開發相容）**：
  - 抽出與 SQL 無關之共用契約／業務驗證／序列化邏輯，並將 `auth.py` 與 `report_store.py` 納入統一 Repository 契約（`deliveries` 新增 `seq BIGINT GENERATED ALWAYS AS IDENTITY` 取代 PG 不存在之 `d.rowid`），實作 `PostgresRepository`（透過 `DATABASE_URL` 自動啟用，未設定時本機開發與快速單元測試仍沿用 SQLite）。
  - 區分 `DATABASE_URL`（pooled，`prepare_threshold=None`、`connect_timeout=10`、`ConnectionPool(min_size=0, max_idle=180)`）與 `DATABASE_URL_DIRECT`（遷移直連），以編號遷移目錄 `src/scheduling/pg_migrations/0001_initial_v4.sql` 搭配交易級 `pg_advisory_xact_lock` ＋ `lock_timeout` 執行冪等遷移；冷啟重試僅包連線與寫入前，絕不重試非冪等 `COMMIT`。
  - **契約等價紅線**：Check-Then-Write 全數補 `FOR UPDATE`／`ON CONFLICT DO NOTHING RETURNING`；快照 JSON 欄位採 PostgreSQL `TEXT`（加 JSON 格式檢核，**不用 `JSONB`** 以保住 Canonical SHA-256 逐位元等價）；時間欄位採 `TIMESTAMPTZ`（讀出轉 UTC ISO-8601 字串）；`api.py` 攔截 `psycopg` 瞬斷／逾時例外轉回 `503 DATABASE_BUSY`。
  - 補齊對主規格 `schedule-data`（`API-REQ-003`）與 `scheduling-service`（`API-REQ-015`）之 `MODIFIED` 修訂，移除正式環境寫死 SQLite 的規格矛盾。
- **事件驅動排程與優雅停機（告別 50ms 空轉喚醒 DB）**：
  - `RunExecutor` 單容器改為**純事件驅動喚醒**（移除 50ms 空轉輪詢，系統閒置時對資料庫為零 SQL 查詢，讓自動休眠資料庫順利休眠）。
  - 實作優雅停機排空（`runner.stop(drain_timeout=65s)` 搭配容器 `stop_grace_period: 75s`），避免發布重啟腰斬進行中的排班計算。
- **輕量化單一同源容器化（`FUT-008`）、自動化加密 R2 備份與發布手冊**：
  - 新增 Multi-stage `Dockerfile`（`node:24-slim` 對齊 `.nvmrc` 建置 `web/dist` → `python:3.12-slim` ＋ `uv sync --locked --no-dev`，排除主機 `.venv`/`node_modules`/Playwright/Chromium/字型、保留容器內建置產出之 Runtime `/app/.venv`、映像目標 `< 450 MB`、非 root 執行、以內建 Python `urllib.request` 實作 `/healthz` `HEALTHCHECK`）、`.dockerignore`、`.env.example`（同步 `.gitignore` 加 `!.env.example`），並於 `pyproject.toml` 補齊 `[build-system]`（或明確套件安裝設定）。
  - 新增 `docker-compose.yml`：應用容器禁公網 `ports:`（僅 `expose: ["8000"]` 透過內部網路對接 Caddy HTTPS 代理）、設定 `json-file` log rotation、`mem_limit` 與 `stop_grace_period: 75s`；CI 新增 `docker-smoke` 建置驗證與 Trivy 映像掃描，以及 PostgreSQL service container 契約回歸 Job。
  - **必補獨立異地備份與外部告警**：提供每日自動化加密 `pg_dump` 上傳物件儲存（規劃 Cloudflare R2 10 GB 免費層）腳本與上線前 `pg_restore` 實測驗收，加上外部 5 分鐘 `/healthz` 告警規範，寫入 `docs/release-runbook.md`（涵蓋不可變映像 Tag、Expand/Contract 遷移、三段式回滾與 `FUT-005` HTTPS 驗收表）。
- **明確退回 6.5 階段／不採納（對齊 Issue #21）**：
  - 將 `SCHEDULING_ROLE=web|worker`、`scheduling-worker` CLI、分散式 Worker Lease／心跳表與多副本 `FOR UPDATE SKIP LOCKED` 退回 `PLAN.md` 6.5（100+ 間規模化，連同 Redis 訪客暫存與跨副本限流一併交付）；本變更僅維持乾淨儲存／限流／訪客介面邊界。
  - 不改用 SQLAlchemy ORM，亦不廢除本機 SQLite 開發與單元回歸測試。

## Capabilities

### New Capabilities

（無，沿用既有能力邊界。）

### Modified Capabilities

- `schedule-data`: 更新 `API-REQ-003`（正式環境改採託管 PostgreSQL，保留本機 SQLite 開發相容）並新增 `API-REQ-018`（PostgreSQL 編號遷移、Canonical SHA-256 逐位元等價、連線池休眠相容與僅寫入前重試）。
- `scheduling-service`: 更新 `API-REQ-015`（移除正式環境寫死 SQLite 語句、明定單容器事件驅動零空轉查詢、優雅停機排空與資料庫瞬斷回 `503 DATABASE_BUSY`）。
- `release-scope`: 更新 `FUT-008`（對齊單一同源輕量化 Multi-stage 容器 `< 450 MB`、無公網埠暴露、每日加密異地 `pg_dump` 與 `pg_restore` 驗收、外部 `/healthz` 告警及發布／回滾手冊）。

## Impact

- **後端與依賴**：`pyproject.toml` 與 `uv.lock` 新增 `psycopg[binary,pool]` 並補 `[build-system]`；新增 `src/scheduling/pg_migrations/0001_initial_v4.sql`、`src/scheduling/pg_repository.py`、`src/scheduling/storage_shared.py`；修改 `src/scheduling/repository.py`、`src/scheduling/auth.py`、`src/scheduling/report_store.py`、`src/scheduling/runner.py`、`src/scheduling/api.py`。
- **容器、備份與部署**：新增 `Dockerfile`、`.dockerignore`、`docker-compose.yml`、`.env.example`、`scripts/backup_pg_to_r2.sh`、`docs/release-runbook.md`；修改 `.gitignore`、`.github/workflows/ci.yml`。
- **測試與文件**：新增 `tests/test_postgres_repository.py`；同步更新 `ARCHITECTURE.md`、`DESIGN.md`、`PLAN.md`。

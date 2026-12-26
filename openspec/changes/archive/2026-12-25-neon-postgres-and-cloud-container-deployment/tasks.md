# Tasks

## 1. 共用儲存抽離、編號 PostgreSQL 遷移與 `PostgresRepository`（`API-REQ-018` / `API-REQ-003`）

- [x] 1.1 於 `pyproject.toml` 補齊 `[build-system]`、加入 `psycopg[binary,pool]` 並更新 `uv.lock`；抽出與 SQL 無關之共用契約邏輯至 `src/scheduling/storage_shared.py`，並將 `src/scheduling/auth.py` 內直打 SQLite 的 SQL 收進 Repository 契約方法；於 `src/scheduling/report_store.py` 對應 `deliveries` 新增遞增序號 `seq` 取代 `d.rowid`。
- [x] 1.2 建立編號遷移目錄 `src/scheduling/pg_migrations/0001_initial_v4.sql`（完整映射所有資料表、`TEXT` 存 Canonical JSON 快照保住 SHA-256 逐位元等價、`TIMESTAMPTZ` 時間欄、`deliveries.seq BIGINT GENERATED ALWAYS AS IDENTITY`、單工作空間活躍部分唯一索引與所有外鍵／檢查約束）與 `src/scheduling/pg_repository.py`：區分 `DATABASE_URL`（pooled，`prepare_threshold=None`、`connect_timeout=10`、`ConnectionPool(min_size=0, max_idle=180)`）與 `DATABASE_URL_DIRECT`（遷移直連，使用交易級 `pg_advisory_xact_lock` ＋ `lock_timeout`）、Check-Then-Write 補齊 `FOR UPDATE`／`ON CONFLICT DO NOTHING RETURNING`、冷啟重試僅限連線與寫入前（絕不重試非冪等 `COMMIT`）；於 `src/scheduling/repository.py` 提供 `create_repository()` 工廠並於 `src/scheduling/api.py` 攔截 `psycopg` 瞬斷／逾時例外轉 `503 DATABASE_BUSY`；新增 `tests/test_postgres_repository.py` 驗證完整契約與 Canonical SHA-256 等價（`uv run pytest tests/test_postgres_repository.py`）。

## 2. 純事件驅動 `RunExecutor` 與優雅停機排空（`API-REQ-015`）

- [x] 2.1 修改 `src/scheduling/runner.py` 移除 50ms 空轉輪詢，改為純事件驅動喚醒（僅於啟動復原、`notify()` 或完成工作時查詢資料庫，閒置時零 SQL 查詢），並實作 `stop(drain_timeout=65.0)` 優雅停機排空正在執行的求解子行程；新增單元測試驗證閒置期間零 DB 查詢與 `stop()` 等待收尾發布（`uv run pytest tests/test_postgres_repository.py tests/test_execute_saved_month.py -k "idle or drain"`）。

## 3. 輕量化單一同源 `Dockerfile`、`docker-compose.yml` 與 CI 容器驗證（`FUT-008`）

- [x] 3.1 新增 Multi-stage `Dockerfile`（`node:24-slim` 對齊 `.nvmrc` 建置 `web/dist` → `python:3.12-slim` ＋ `uv sync --locked --no-dev`，排除主機 `.venv`/`node_modules`/Chromium/字型、保留建置產出 Runtime `/app/.venv`、目標 `< 450 MB`、非 root `appuser`、以內建 Python `urllib.request` 實作 `/healthz` `HEALTHCHECK`）、`.dockerignore`、`.env.example`（同步 `.gitignore` 新增 `!.env.example`）與 `docker-compose.yml`（`app` 禁公網 `ports:` 僅 `expose: ["8000"]`、`json-file` log rotation、`mem_limit`、`stop_grace_period: 75s`，搭配 `postgres:16-alpine` 與 `caddy:2-alpine` HTTPS 代理範本）。
- [x] 3.2 更新 `.github/workflows/ci.yml` 新增 PostgreSQL 16 service container 契約測試 Job 與 `docker-smoke` Job（建置映像、驗證體積 `< 450 MB` 與非 root 身分、執行 Trivy `HIGH`/`CRITICAL` 映像掃描，並對接 Postgres 驗證 `/healthz`、`/readyz?deep=1` 與重啟後資料留存）。

## 4. 每日加密 R2 備份、發布／回滾手冊、文件同步與全套回歸（`FUT-008`）

- [x] 4.1 新增 `scripts/backup_pg_to_r2.sh`（以 `DATABASE_URL_DIRECT` 執行 `pg_dump --format=custom` → 本地加密 → 上傳 Cloudflare R2 並保留 30 天輪替）與 `docs/release-runbook.md`（涵蓋單一同源亞太區 4 GB VPS ＋ Neon Free 初期部署、20～100 間 Neon Launch 與 100+ 間 6.5 Redis＋多 Worker 擴充路線、不可變 Tag 發布、Expand/Contract 遷移、上線前 `pg_restore` 必測驗收步驟、外部 5 分鐘 `/healthz` 告警設定、三段式回滾劇本與 `FUT-005` HTTPS 驗收表）。
- [x] 4.2 同步更新 `ARCHITECTURE.md`、`DESIGN.md`、`PLAN.md`（標註 6.4 完成狀態與單一同源託管 PostgreSQL 架構），執行完整前端建置與非 fuzz 測試套件驗證零回歸（`npm --prefix web run build && uv run pytest -m "not staffing_certified and not staffing_fuzz" -q`）。

## Verification Evidence

- `TEST_DATABASE_URL=... uv run --locked pytest tests/test_postgres_repository.py -q`：`6 passed`（涵蓋真實 PostgreSQL 16 編號遷移冪等、SQLite vs PostgreSQL Canonical SHA-256 逐位元等價、`ACTIVE_RUN_EXISTS` 部分唯一索引、`deliveries.seq` 排序、冷啟重試永不重試 `COMMIT`、`503 DATABASE_BUSY`、無 SQLite 檔案 API 端到端重啟留存與事件驅動閒置零查詢／優雅停機排空）。
- `uv run --locked pytest tests/test_postgres_repository.py tests/test_execute_saved_month.py -k "idle or drain" -q`：`1 passed`。
- `docker build -t clinic-scheduling:smoke .`：最終映像體積 `411 MB`（`431,835,118 bytes < 450 MB`）、Runtime UID `10001`（非 root `appuser`）、容器內 `ortools` 求解正常；對接 PostgreSQL 16 實測 `/healthz`、`/readyz?deep=1`、`/settings`、`/api/auth/me`、`/app/data` 零 SQLite 檔案及重建容器後資料留存皆通過；`docker compose config -q` 與 `--profile local-db config -q` 皆通過。
- `uv lock --check` ＋ `pip-audit`（生產依賴）：`No known vulnerabilities found`。
- `bash -n scripts/backup_pg_to_r2.sh` 與 `openspec validate --all --strict`：`11 passed, 0 failed`。
- `npm --prefix web run build`：通過（`tsc --noEmit && vite build`）。
- `uv run --locked pytest -m "not staffing_certified and not staffing_fuzz" -q`：`272 passed, 2 skipped`（含全部後端、安全維運、`staffing_smoke` 與 Playwright 瀏覽器 E2E；2 個跳過項目即上述已於真實 Postgres 16 通過之契約測試）。

## Workflow follow-up

- 待全部任務完成、測試通過並經使用者確認後，歸檔 `2026-12-25-neon-postgres-and-cloud-container-deployment` 並同步主規格，開立 PR 合併回 `main`。

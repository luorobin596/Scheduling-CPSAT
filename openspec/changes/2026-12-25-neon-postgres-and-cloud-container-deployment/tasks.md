# Tasks

## 1. Neon PostgreSQL Schema 與 `PostgresRepository`（`API-REQ-018`）

- [ ] 1.1 於 `pyproject.toml` 加入 `psycopg[binary,pool]` 並更新 `uv.lock`；建立 `src/scheduling/pg_schema.sql`（完整映射 `v1–v4` 所有資料表、`JSONB`、複合外鍵、`UNIQUE`、`CHECK` 約束與索引，並透過 `pg_advisory_lock` 安全執行冪等遷移）。
- [ ] 1.2 實作 `src/scheduling/pg_repository.py`（含 `ConnectionPool` 健康檢查、`sslmode=require` 預設、Neon Free 自動休眠喚醒短暫重試、`FOR UPDATE SKIP LOCKED` 任務認領，以及與 SQLite `Repository` 100% 等價之三層分離儲存、歷史版本、報告與帳號硬刪除方法），並於 `src/scheduling/repository.py` 新增 `create_repository()` 工廠依 `DATABASE_URL` 自動切換；新增 `tests/test_postgres_repository.py` 驗證完整契約與冷啟重試（`uv run pytest tests/test_postgres_repository.py`）。

## 2. 角色分離啟動與獨立 Worker 入口（`API-REQ-019`）

- [ ] 2.1 新增 `src/scheduling/worker_cli.py` 並於 `pyproject.toml` 註冊 `scheduling-worker` CLI 入口；更新 `src/scheduling/api.py` 支援 `DATABASE_URL` 與 `SCHEDULING_ROLE=all|web|worker`（`all` 採初期 5～20 間單容器內嵌執行器、`web` 不啟內嵌執行器並由 `/readyz` 檢查 DB 與對應狀態）；於 `tests/test_postgres_repository.py` 驗證雙 Worker 並行 `SKIP LOCKED` 認領絕不重複執行，以及 `all`／`web+worker` 兩種啟動模式皆可完成排班（`uv run pytest tests/test_postgres_repository.py -k worker`）。

## 3. 輕量化 Multi-stage 容器化與本地／預備環境編排（`FUT-008`）

- [ ] 3.1 新增 Multi-stage `Dockerfile`（Node 22 建置 `web/dist` → Python 3.12-slim + `uv sync --locked --no-dev`，零 Playwright／Chromium／中文字型、目標映像 < 300 MB、非 root `appuser` 執行、內建 `/healthz` `HEALTHCHECK`）、`.dockerignore`、`.env.example` 與 `docker-compose.yml`（含 `postgres:16-alpine` 模擬 Neon、應用容器與可選 `caddy:2-alpine` HTTPS 代理 profile）。
- [ ] 3.2 驗證 Docker 映像實際建置成功、映像內無 `.venv`/`node_modules`/Chromium/機密、容器大小合理，並以 PostgreSQL 容器完成啟動、`/healthz` `/readyz` 探針與重啟後資料留存煙霧驗證。

## 4. CI PostgreSQL 整合、發布／回滾手冊與全套回歸

- [ ] 4.1 撰寫 `docs/release-runbook.md`（涵蓋 5～20 間 Neon Free 初期部署步驟、20～100 間 Neon Launch 與 100+ 間 6.5 Redis＋多 Worker 擴展路線、不可變版本 Tag 發布、Expand/Contract 資料庫遷移原則、Neon PITR／快照還原、三段式回滾劇本與 `FUT-005` HTTPS 驗收檢查表），並同步更新 `.github/workflows/ci.yml` 新增 PostgreSQL service container 契約測試 Job。
- [ ] 4.2 同步更新 `ARCHITECTURE.md`、`DESIGN.md`、`PLAN.md`（標註 6.3–6.4 完成狀態與 Neon PostgreSQL 架構），執行完整前端建置與全套測試驗證零回歸（`npm --prefix web run build && uv run pytest -m "not staffing_certified and not staffing_fuzz" -q`）。

## Workflow follow-up

- 待全部任務完成、測試通過並經使用者確認後，歸檔 `2026-12-25-neon-postgres-and-cloud-container-deployment` 並同步主規格，開立 PR 合併回 `main`。

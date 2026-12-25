# Proposal

## Why

依 [docs/cloud-deployment-cost.md](../../../docs/cloud-deployment-cost.md) 與 [PLAN.md](../../../PLAN.md) 里程碑 6.3–6.4，系統第一版對外試營運以 **5～20 間診所**為目標規模，採「**Cloudflare Pages 前端＋一般雲端輕量化容器（FastAPI + OR-Tools CP-SAT）＋Neon 託管 PostgreSQL**」全雲端架構，且正式上線不再使用本機單檔 SQLite。同時必須在架構上預留平滑升級至 20～100 間（Neon Launch + 4 vCPU）與 100+ 間（獨立 Worker + Redis 佇列／訪客暫存水平擴展，對應 6.5）的介面邊界，並建立可重複驗證的發布與回滾手冊。

## What Changes

- **正式資料庫切換至 Neon PostgreSQL（保留本機 SQLite 開發相容）**：
  - 定義持久化儲存抽象介面並實作 `PostgresRepository`（透過 `DATABASE_URL=postgresql://...` 與 `psycopg` 連線池啟用），完整遷移 `v1–v4` 全部資料表（`workspaces`、`users`、`auth_sessions`、`clinic_settings`、`monthly_leaves`、`staff_registry`、`configuration_versions`、`configuration_heads`、`runs`、`run_results`、`reports`、`deliveries`、`idempotency_requests`），並採 `SELECT ... FOR UPDATE SKIP LOCKED` 確保未來多 Worker 搶佔任務不重複。
  - 針對 **Neon Free 自動休眠喚醒（0.5–1 秒冷啟）** 與 SSL 加密（`sslmode=require`）內建連線保活檢查與短暫重試機制；本機開發與快速單元測試未設定 `DATABASE_URL` 時仍可無縫沿用 SQLite。
- **預留多副本水平擴展之介面與獨立 Worker 入口**：
  - 將訪客暫存（`GuestStore`）與速率限制（`RateLimiter`）維持清晰抽象邊界，並提供獨立 Worker CLI 入口（`scheduling-worker`）與應用啟動模式開關（`SCHEDULING_ROLE=all|web|worker`）：
    - **5～20 間初期**：單容器採 `SCHEDULING_ROLE=all` 搭配 Neon Free，極簡低成本（約 NT$ 200～450／月）。
    - **100+ 間擴充（6.5）**：僅需補實作 Redis 版 `GuestStore`／`RateLimiter` 並將容器拆為 `SCHEDULING_ROLE=web`（N 副本）＋ `SCHEDULING_ROLE=worker`（M 副本），業務邏輯零重寫。
- **輕量化容器化交付包（`FUT-008`）與發布／回滾手冊**：
  - 新增 Multi-stage `Dockerfile`（Node 22 建置 `web/dist` → Python 3.12-slim + `uv.lock`，零 Playwright／Chromium／中文字型、目標映像 < 300 MB、非 root 執行、內建 `HEALTHCHECK`）、`.dockerignore`、`.env.example`。
  - 新增本機與雲端預備環境通用 `docker-compose.yml`（含 PostgreSQL 服務模擬 Neon、應用容器與可選 Caddy HTTPS 反向代理範本，支援依 `FUT-005` 驗證同源 HTTPS 流程）。
  - 新增 `docs/release-runbook.md`：記錄語意化版本 Tag 不可變映像發布流程、Expand/Contract 向後相容資料庫升級原則、Neon PITR／快照還原與三段式回滾步驟（應用秒退、資料庫還原、訪客緊急降載開關）。
- **明確不納入本變更**：
  - 帳號刪除、郵件開關、安全標頭與健康探針由 Change A 交付；優先調度、等待動畫與速率限制由 Change B 交付。
  - Redis 實作與 100+ 間多節點自動擴縮屬於里程碑 6.5，本變更僅預留介面與 `SCHEDULING_ROLE` 啟動架構。

## Capabilities

### New Capabilities

（無，沿用既有能力邊界。）

### Modified Capabilities

- `schedule-data`: 新增 `API-REQ-018`（正式環境 Neon PostgreSQL 持久化儲存、等價約束遷移與冷啟喚醒重試，保留本機 SQLite 開發相容）。
- `scheduling-service`: 新增 `API-REQ-019`（`web` / `worker` / `all` 角色分離入口與多 Worker 安全任務認領介面）。
- `release-scope`: 更新 `FUT-008`（對齊 PR #19 輕量化 Multi-stage 容器、Neon PostgreSQL、5～20 間初期配置、預留擴展邊界與發布／回滾手冊）。

## Impact

- **後端與依賴**：`pyproject.toml` 與 `uv.lock` 新增 `psycopg[binary,pool]`；新增 `src/scheduling/pg_repository.py`、`src/scheduling/pg_schema.sql`、`src/scheduling/worker_cli.py`；調整 `src/scheduling/repository.py`（共用契約與工廠函式 `create_repository()`）、`src/scheduling/api.py`（支援 `DATABASE_URL` 與 `SCHEDULING_ROLE`）。
- **容器與部署文件**：新增 `Dockerfile`、`.dockerignore`、`docker-compose.yml`、`.env.example`、`docs/release-runbook.md`。
- **測試與文件**：新增 PostgreSQL 契約一致性測試 `tests/test_postgres_repository.py`（CI 以 Postgres service container 執行）與容器建置／健康探針煙霧測試；同步更新 `ARCHITECTURE.md`、`DESIGN.md`、`PLAN.md`。

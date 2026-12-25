# Design

## Context

依 [docs/cloud-deployment-cost.md](../../../docs/cloud-deployment-cost.md)（PR #19）與 [PLAN.md](../../../PLAN.md) 里程碑 6.3–6.5，正式網站部署路線明確分為三個規模階段：
1. **5～20 間診所（第一版目標）**：Cloudflare Pages（前端靜態＋WAF）＋一般雲端 2 vCPU / 2–4 GB RAM 單容器（`SCHEDULING_ROLE=all`）＋ **Neon Free PostgreSQL**（預估約 NT$ 200～450／月）。
2. **20～100 間診所**：升級 4 vCPU 主機＋**Neon Launch**（無休眠＋自動備份＋PITR）。
3. **100+ 間診所（6.5）**：拆分 `SCHEDULING_ROLE=web` 與獨立 `scheduling-worker` 副本＋Redis 訪客暫存與跨副本限流。

本設計說明 Change C 如何將目前僅支援 SQLite 的持久化層升級支援 Neon PostgreSQL，同時交付輕量化 Multi-stage 容器、獨立 Worker 入口與發布／回滾手冊。

## Goals / Non-Goals

**Goals:**
- 實作與既有 SQLite `Repository` 100% 契約等價的 `PostgresRepository`（使用 `psycopg` v3 與 `psycopg_pool`），支援透過 `DATABASE_URL=postgresql://...` 切換，正式環境完全脫離 SQLite。
- 針對 Neon Free 自動休眠冷啟提供連線健康檢查與短暫重試，避免閒置後首筆請求失敗。
- 透過 `FOR UPDATE SKIP LOCKED` 支援多 Worker 並行安全認領任務，並提供 `SCHEDULING_ROLE=all|web|worker` 與 `scheduling-worker` CLI 入口，為未來水平擴展預留乾淨邊界。
- 交付輕量化 Multi-stage `Dockerfile`（< 300 MB，零 Playwright／Chromium／中文字型，非 root）、`docker-compose.yml`、`.env.example` 與 `docs/release-runbook.md`。

**Non-Goals:**
- 本變更不實作 Redis 訪客儲存與 Redis 限流器（屬於 6.5 階段，本變更僅維持抽象介面與角色切分）。
- 本變更不取代實際雲端廠商的 DNS 購買與正式網域憑證簽發操作（但提供 Caddy HTTPS 反向代理範本與 `FUT-005` 驗收清單）。

## Decisions

### D1. 資料庫抽象與 `PostgresRepository` 設計（`psycopg` v3）

- **決策**：保留既有 SQLite `Repository` 供本機開發與快速單元測試（未設 `DATABASE_URL` 時預設使用），新增 `src/scheduling/pg_schema.sql` 與 `src/scheduling/pg_repository.py`，並提供工廠函式 `create_repository(database_url_or_path)` 依 `DATABASE_URL`（以 `postgres://` 或 `postgresql://` 開頭）自動回傳 `PostgresRepository`。
- **驅動選型**：採用 **`psycopg[binary,pool]`（v3）**，理由：原生支援連線池 `ConnectionPool`、原生效能佳、無需在精簡容器編譯 C 套件、支援 `jsonb`／`timestamptz` 與參數化查詢。
- **Neon Free 冷啟喚醒處理**：
  - 連線字串預設套用 `sslmode=require`（本機測試 Postgres 可設 `sslmode=disable`）。
  - `ConnectionPool` 啟用 `check=ConnectionPool.check_connection` 偵測休眠斷線，並對連線初始化／唯讀與交易起點包一層短暫重試（最多 2 次、退避 0.5 秒 / 1.5 秒），確保 Neon Free 從休眠喚醒（0.5–1 秒）對使用者無感。
- **PostgreSQL Schema 等價對照**：
  - `schema_migrations` 版本追蹤與 SQLite 一致，啟動時於 advisory lock（`pg_advisory_lock`）內安全執行冪等遷移，防止多副本同時啟動競態遷移。
  - JSON 欄位採用 `JSONB`（支援索引與結構檢查），所有複合外鍵、`UNIQUE`、`CHECK` 約束（含 `runs.configuration_id` 可空複合外鍵與 `workspaces.kind IN ('LOCAL','ACCOUNT')`）與 SQLite v4 完全對等。
  - 任務認領使用 `SELECT ... FROM runs WHERE job_state = 'QUEUED' ORDER BY created_at, id FOR UPDATE SKIP LOCKED LIMIT 1`，天生支援多台 Worker 並發無衝突認領。

### D2. 角色分離啟動模式（`SCHEDULING_ROLE`）與擴展預留

- **決策**：
  - `SCHEDULING_ROLE=all`（預設，5～20 間初期單容器）：FastAPI lifespan 啟動內嵌 `RunExecutor`，同時處理已登入（PostgreSQL）與訪客（記憶體 `EphemeralGuestStore`）任務。
  - `SCHEDULING_ROLE=web`：FastAPI 僅收 HTTP 請求與寫入佇列，不啟動內嵌求解執行器；`/readyz` 檢查資料庫連線（以及必要時檢查 Worker 心跳）。
  - `SCHEDULING_ROLE=worker`（透過 `pyproject.toml` 註冊 CLI `scheduling-worker`）：獨立程序啟動 `RunExecutor` 專責從 PostgreSQL 認領已登入任務求解並定期寫入心跳；未來 6.5 補上 Redis `GuestStore` 後，獨立 Worker 即可一併認領訪客任務。

### D3. 輕量化 Multi-stage `Dockerfile` 與 `docker-compose.yml`

- **Dockerfile 結構**：
  - **Builder 1（`node:22-slim`）**：複製 `web/package.json`、`web/package-lock.json` → `npm ci` → 複製 `web/` 執行 `npm run build` 產出 `web/dist`。
  - **Builder 2（`python:3.12-slim` + `uv`）**：複製 `pyproject.toml`、`uv.lock`、`src/` → `uv sync --locked --no-dev`（排除 `dev` 群組中的 `pytest`、`playwright`、`httpx`）。
  - **Runtime（`python:3.12-slim`）**：僅複製建置完成的 `.venv`、`src/` 與 `web/dist`，建立非 root 使用者 `appuser`，設定 `HEALTHCHECK` 呼叫 `/healthz`，預設 `CMD` 啟動 `uvicorn scheduling.api:app --host 0.0.0.0 --port 8000 --workers 1`。
- **`docker-compose.yml`（本機完整預演與 VPS 部署範本）**：
  - 服務包含 `db`（`postgres:16-alpine`，本機模擬 Neon）、`app`（可切 `DATABASE_URL` 指本機 `db` 或直接指 Neon）與 optional profile `proxy`（`caddy:2-alpine` 自動 HTTPS 反向代理範本），確保可依 `FUT-005` 驗證代理標頭與 HTTPS 流程。

### D4. 發布與回滾手冊（`docs/release-runbook.md`）

- 規範不可變映像標籤（`vX.Y.Z` + `<git-sha>`）、Expand / Contract 資料庫向後相容遷移守則、發布前快照與上線後冒煙檢查（`/healthz`、`/readyz`、OAuth 登入、設定保存、訪客排班、帳號刪除），以及三段式回滾劇本：
  1. 應用異常 → 切換至前一版映像 Tag（< 2 分鐘）。
  2. 資料庫異常 → 使用 Neon Branch / PITR（或部署前 `pg_dump` 快照）還原並切回舊映像。
  3. 流量／訪客異常負載 → 透過 `GUEST_SCHEDULING_ENABLED=0` 緊急關閉未登入訪客排班。

## Risks / Trade-offs

- **[SQLite 與 PostgreSQL 語法與型別細微差異導致行為漂移]** → 在 `tests/test_postgres_repository.py` 以同一套契約測試（含三層覆寫、外鍵隔離、冪等重播、歷史凍結、帳號硬刪除、雙 Worker 並行 `SKIP LOCKED` 認領）對真實 PostgreSQL 驗證，並於 GitHub Actions CI 以 `postgres:16` service container 自動執行。
- **[Neon Free 190 compute-hours／月或 0.5 GB 儲存上限]** → 在 `docs/release-runbook.md` 註明監控指標與升級至 Neon Launch 的明確門檻（>20 間診所或 compute-hours 達 80% 時升級），同時因本系統已移除 `pdf_bytes` 存庫，每間診所每月資料僅數十 KB，0.5 GB 足以支撐數百診所月。
- **[`psycopg[binary]` 與多架構容器（amd64 / arm64）]** → `psycopg-binary` 提供 Linux `x86_64` 與 `aarch64` 官方 wheel，確保支援主流 x86 雲端主機與 ARM 主機。

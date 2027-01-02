# 診所排班系統架構

目前可從瀏覽器操作的流程已涵蓋：頁首右上方 **Google OAuth 2.0 登入／展開式帳號選單（登出／永久硬刪除帳號）**、**已登入帳號之三層分離儲存**（支援本機 SQLite v1–v8 與正式環境託管 PostgreSQL `PostgresRepository`，具備 Canonical SHA-256 逐位元等價、編號遷移、統一鎖序防 `40P01`、單工作空間活躍原子鎖 `runs_one_active_per_workspace` 與可開關式受控 SMTP 寄送，預設關閉回 `403 FEATURE_DISABLED`）、**inline 訪客零持久化記憶體暫存排班**（零 DB 寫入、輪詢心跳逾時與最大排隊壽命自動釋放、同 IP 活躍限制、緊急降載開關 `GUEST_SCHEDULING_ENABLED`、完整月班表與 CSP 相容網頁報告／瀏覽器列印 PDF，關閉分頁後清除）、**純事件驅動登入優先 `RunExecutor`（閒置零資料庫輪詢、退避重試、`budgetMs + 15s` 父行程硬超時看門狗、`num_search_workers = 1` 不變量與孤兒行程收尾）與 `stop(drain_timeout=60s)` 優雅停機（排空期回 `503 SERVICE_DRAINING`）**、**純 ASGI 512 KB 請求體上限（含 chunked，`413 CONTENT_TOO_LARGE`）、輸入規模上限（30 人／10 職／8 班／100 固定班）、可抽換滑動視窗分層速率限制（`429 RATE_LIMITED`，核心額度僅於 `202` 扣減）、全站安全標頭／Fail-Closed 同源防護／單一 ASGI 可信任代理／HTTPS fail-closed 深度健康探針／去識別 JSON 日誌**，以及**輕量化單一同源 Multi-stage `Dockerfile`（`< 450 MB`、非 root、`root:root` 唯讀 `.venv`）、`docker-compose.yml`（`.env.app` 憑證隔離、`read_only`、`cap_drop ALL`、Caddy TLS 代理，容器不暴露公網埠）、每日加密 R2 備份腳本與發布／回滾手冊**。

## Cloud Run 模式

```mermaid
flowchart LR
    UI[瀏覽器] --> Web[同源 Web]
    Web -->|登入建單、租約、派發名額、匿名計數| DB[(PostgreSQL)]
    Web -->|OAuth2 Jobs API| Job[有界排空 Job]
    Job -->|認領、心跳、驗證與凍結報告| DB
    Web -->|人機驗證| Turnstile
    Web -->|IAM ID token| Guest[私有訪客服務]
    Guest -->|同步班表與 HTML| Web
    Web -->|訪客結果| Tab[分頁 sessionStorage]
```

Web 無本地執行緒求解，Job 和訪客服務各自透過 spawn 隔離求解。訪客端不載入資料庫，主站只寫匿名日計數及 24 小時去重摘要與到期時間。詳見[部署手冊](docs/cloud-run-deployment.md)。

## inline 整體架構圖

實線是現有操作或測試呼叫，虛線是待開發或待正式網域接入驗收的流程。

```mermaid
flowchart TB
    User["排班管理者／訪客"]
    subgraph Site["單一同源雲端入口（已提供 Caddyfile／docker-compose.yml，待正式網域 FUT-005 驗收）"]
        Proxy["Cloudflare Proxy (Full Strict) → 亞太區 4 GB VPS Caddy（80/443 TLS 終止）"]
    end
    subgraph App["現況 · 單一同源 Docker 容器（app:8000 僅內網 172.28.0.0/24 expose，read_only／非 root）"]
        UI["React SPA · 帳號選單（原生 dialog 刪帳）、ErrorBoundary、/privacy 與 /terms、設定（降載公告／限流回饋／草稿承接）、進度（忙線動畫／退避）、歷次班表／報告、建議人數頁"]
        Ops["Ops 中介層 · TrustedProxyMiddleware、512 KB 純 ASGI 上限、安全標頭／主站 CSP、assets 長快取、Fail-Closed 同源保護、X-Request-Id 與去識別 JSON 日誌"]
        RL["rate_limit.py · RateLimiter Protocol／InMemorySlidingWindowRateLimiter（僅記 allowed、max_keys 上限）"]
        API["FastAPI · /healthz、/readyz、/api/auth/*、/api/clinic-settings、/api/monthly-leaves、/api/guest/*、/api/runs、/api/reports、/api/deliveries（429 RATE_LIMITED / 503 SERVICE_BUSY / GUEST_SCHEDULING_DISABLED）"]
        Cfg["config.py · 統一環境變數（DATABASE_URL / DIRECT 檢核、HTTPS 防呆、預算／佇列／心跳／限流參數）"]
        Auth["AuthService · Google OAuth 2.0 (PKCE + 加密 oauth_txn Cookie) 與方言無關 Session 契約"]
        Input["Pydantic 分離與合成契約（含 NUL 防護、規模上限 30/10/8/100）、日曆衝突檢核與缺漏確認"]
        Runner["RunExecutor · 純事件驅動登入優先認領（閒置零 SQL、指數退避）、budgetMs+15s 硬超時看門狗、stop(drain_timeout=60s) 優雅排空與獨立驗證"]
        ReportSvc["ReportService · 凍結版報告資料與列印友善 Jinja2 HTML（Header/Meta CSP 分離）"]
        DelivSvc["DeliveryService · 僅開關啟用時啟動、已登入專用冪等寄送與待寄取消"]
        Worker["Spawn 子行程 · num_search_workers=1 整月分層順位（v3 十七項，舊版十九項）最佳化與雙層動態回補"]
        Repo["create_repository() · 共用 storage_shared.py，依 DATABASE_URL 切換 PostgresRepository 或 SQLite Repository"]
        GuestRAM["EphemeralGuestStore · 分頁專屬記憶體暫存（零 DB 寫入、心跳 30s／最大 300s 逾時清理、同 IP 活躍限制）"]
        DB[("託管 PostgreSQL（Neon Free/Launch，pg_migrations TEXT+TIMESTAMPTZ）或本機 SQLite v1–v8")]
        UI -->|"OAuth 登入／登出／刪帳、分離設定與排休覆寫、開始排班、回看版本與列印報告"| Ops
        Ops --> API
        API -.->|"啟動載入設定"| Cfg
        API -->|"分層滑動視窗限流檢查／202 扣減"| RL
        API -->|"驗證 Session Cookie 或 OAuth 握手"| Auth
        Auth --> Repo
        API -->|"保存與發起前檢核"| Input
        API -->|"已登入：讀寫唯一診所設定、按月排休、歷史版本與 13 表硬刪"| Repo
        API -->|"未登入訪客：分頁暫存排班、查詢與關頁清除"| GuestRAM
        API -->|"事件喚醒排程器／中止已清除訪客或已刪帳求解"| Runner
        API -->|"觸發或重試同版凍結 HTML 報告（持久化／暫存）"| ReportSvc
        API -->|"開關啟用時發起寄送或刪帳取消待寄"| DelivSvc
        Runner -->|"已登入工作優先認領與發布"| Repo
        Runner -->|"佇列空時認領訪客工作（零 DB 寫入）"| GuestRAM
        Runner -->|"發布後非阻塞觸發"| ReportSvc
        Runner -->|"序列化輸入／進度佇列"| Worker
        ReportSvc --> Repo
        ReportSvc --> GuestRAM
        DelivSvc --> Repo
        Repo --> DB
    end
    subgraph Core["現況 · 後端運算與獨立驗證"]
        Normal["月份輸入展開、個人容量、預排休與正常班可行性"]
        Rank["聯合預排休與正常班分層順位（v3 十七項，舊版十九項）、週六配對、v3 依 Leximin 公平回補、雙節決勝"]
        Check["依原始設定獨立檢核正常／最終指派與指標"]
        Staffing["依實際開班、逐班需求與每日班數推算不同正職下限"]
        Normal --> Staffing
        Check --> Staffing
    end
    User --> UI
    User -.-> Proxy
    Proxy -.-> Ops
    Worker --> Normal
    Worker --> Rank
    Runner --> Check
    Google["Google OAuth 2.0 授權與 UserInfo 端點"]
    Auth -->|"Authorization Code + PKCE"| Google
    R2["Cloudflare R2（scripts/backup_pg_to_r2.sh 每日加密 pg_dump 30 天輪替）"]
    DB -.->|"DATABASE_URL_DIRECT 每日備份"| R2
    SMTP["受控 SMTP 伺服器（由環境變數設定）"]
    DelivSvc -->|"交易外送出表格式 HTML 與純文字郵件"| SMTP
```

### 現有的執行與資料邊界

- **託管 PostgreSQL 持久化（Neon Free 休眠友善）與本機 SQLite 契約等價。** [storage_shared.py](src/scheduling/storage_shared.py) 集中與 SQL 無關之驗證、格式化、UTC ISO 時間正規化與常數；[storage_common.py](src/scheduling/storage_common.py) 與 [contracts.py](src/scheduling/contracts.py) 拒絕 NUL 字元（`\x00` 與未轉義 `\u0000`）；[repository.py](src/scheduling/repository.py) 提供 `create_repository()` 工廠，未設 `DATABASE_URL` 時沿用 SQLite（v1–v8 遷移，含 v5 `deliveries.seq` 並移除重複索引 `deliveries_history`，以及 v6 [schema_v6.sql](src/scheduling/schema_v6.sql) 部分唯一索引 `runs_one_active_per_workspace`），設定 `DATABASE_URL` 時自動切換 [pg_repository.py](src/scheduling/pg_repository.py)。PostgreSQL 區分 `DATABASE_URL`（pooled，`prepare_threshold=None`、`connect_timeout=10`、TCP keepalives、`options=-c timezone=UTC`、`ConnectionPool(min_size=0, max_idle=180, timeout=5.0, reconnect_timeout=30.0)`）與 `DATABASE_URL_DIRECT`（以交易級 `pg_advisory_xact_lock` ＋ `lock_timeout='10s'`、`statement_timeout='60s'` 執行 [pg_migrations/0001_initial_v4.sql](src/scheduling/pg_migrations/0001_initial_v4.sql)）；所有快照 JSON 欄採 `TEXT`（不用 `JSONB`）以維持 Canonical SHA-256 逐位元等價；統一鎖序（`workspaces → users → auth_sessions → ... → deliveries`）並分級使用 `FOR NO KEY UPDATE`／`FOR SHARE`／`FOR UPDATE`（僅刪帳與依序 `_allocate_staff`）、啟動復原採 `FOR UPDATE SKIP LOCKED`、每筆交易以單一 RTT `SELECT set_config('lock_timeout', '5s', true), set_config('statement_timeout', '15s', true)` 套用逾時，並以巢狀 savepoint 處理 `runs_one_active_per_workspace` 與冪等競態（衝突回 `409 ACTIVE_RUN_EXISTS`，同 `Idempotency-Key` 仍優先重播）；冷啟重試僅限明確可重試之 `sqlstate`（`None`/`08xxx`/`57P01-03`）且寫入前，[api.py](src/scheduling/api.py) 統一攔截 `psycopg.Error`、`PoolTimeout` 與 `PoolClosed` 並回傳 `Cache-Control: no-store` 之 `503 DATABASE_BUSY`（或永久錯誤 `500 INTERNAL_ERROR`）。[PostgreSQL 契約測試](tests/test_postgres_repository.py)
- **純事件驅動登入優先排程器、硬超時看門狗與優雅停機排空。** [runner.py](src/scheduling/runner.py) 嚴格優先認領已登入工作空間工作，僅於已登入佇列清空時認領訪客暫存工作；移除 50ms 空轉輪詢，佇列清空後改為事件等待（閒置時對資料庫嚴格零 SQL 查詢，讓 Neon Free 順利休眠）；認領失敗採指數退避（`1/2/5/15/30s`）並可被停機喚醒、進度寫入容忍短暫 DB 錯誤、最終發布與終態寫入支援有限重試，維持 CP-SAT `num_search_workers = 1` 不變量，並以父行程看門狗（`budgetMs + 15s`）強制終止失控子行程標為 `FAILED`（`WORKER_HARD_TIMEOUT`）且於 `finally` 強制回收；收到停機信號時進入排空狀態（`/api/runs` 與 `/api/guest/runs` 回 `503 SERVICE_DRAINING` 與 `Retry-After: 5`），`stop(drain_timeout=60.0)` 搭配 uvicorn `--timeout-graceful-shutdown 75` 與容器 `stop_grace_period: 85s` 等待進行中 CP-SAT 子行程正常收尾發布。
- **訪客幽靈排隊清理、緊急降載開關、規模上限與分層速率限制。** [ephemeral.py](src/scheduling/ephemeral.py) 追蹤訪客 `QUEUED` 工作之輪詢心跳逾時（`SCHEDULING_GUEST_QUEUE_HEARTBEAT_SEC`，預設 `30s`）與最大排隊壽命（`SCHEDULING_GUEST_QUEUE_MAX_WAIT_SEC`，預設 `300s`），逾時自動清理並釋放佇列與同 IP 活躍限制（輪詢已清理工作回 `404 GUEST_QUEUE_EXPIRED`）；`GET /api/runs/{runId}` 輸出 0-indexed `queueAhead` 與 `queueTier`；佇列上限（登入 `50`／訪客 `20`）超限回 `503 SERVICE_BUSY` + `Retry-After: 15`；`GUEST_SCHEDULING_ENABLED`（預設 `1`）於 `/api/auth/me` 暴露為 `features.guestSchedulingEnabled`，關閉時訪客建單回 `503 GUEST_SCHEDULING_DISABLED` + `Retry-After: 60`。[contracts.py](src/scheduling/contracts.py) 強制規模上限（`staff <= 30`、`roles <= 10`、`shifts <= 8`、`fixed_assignments <= 100`）；`budgetMs` 上限對齊為已登入預設 `90s`（未傳 `60s`）／訪客預設 `60s`（未傳 `45s`），超限回 `422 INVALID_BUDGET` 並於建立／查詢回傳 `effectiveBudgetMs`。[ops.py](src/scheduling/ops.py) 以純 ASGI `receive()` 包裝強制 512 KB 請求體上限（含 chunked，超限回 `413 CONTENT_TOO_LARGE`）；[rate_limit.py](src/scheduling/rate_limit.py) 實作 `RateLimiter` Protocol 與 `InMemorySlidingWindowRateLimiter`（僅記錄 allowed、`max_keys=10000` LRU 上限防 OOM、原子雙趟 `check_limits`），排班建單核心額度僅於真正受理 `202` 扣減（排除 `409`、`422` 與冪等重播），已登入讀取依 `user_id`（180/min）、訪客讀取依 `client_ip`（300/min 照顧診所共用 NAT），`/healthz` 與 `/readyz` 免限流。前端調降輪詢頻率（`QUEUED: 2000ms`、`RUNNING: 1200ms`、報告 `1500ms`）並依 `Retry-After` 退避；`RunStatus.tsx` 顯示忙線等待動畫（支援 `prefers-reduced-motion`），`/runs/*` 點擊登入導回 `/settings` 並自動承接 `sessionStorage` 草稿至首次登入的空白帳號。[佇列與限流測試](tests/test_priority_queue_and_rate_limit.py)
- **統一設定、安全中介層、無狀態 OAuth、帳號硬刪除與健康探針。** [config.py](src/scheduling/config.py) 集中解析環境變數並於 HTTPS 正式環境強制驗證 `SCHEDULING_SESSION_SECRET`、`GOOGLE_REDIRECT_URI` 同源、禁 `COOKIE_SECURE=0`、非 `.example` 客服信箱與 `-pooler.` 連線時必備 `DATABASE_URL_DIRECT`；[ops.py](src/scheduling/ops.py) 提供純 ASGI `TrustedProxyMiddleware`（支援 `::ffff:`、多標頭 XFF/右端 XFP、禁 `*` 與 `/0`）與 `SecurityAndObservabilityMiddleware`（512 KB 限制、安全標頭、主站 CSP、`/assets/*` 長快取、Fail-Closed 同源防護、未匹配路由去高基數與 500 安全標頭保護、缺少 `sentry-sdk` 時告警的脫敏 Sentry）。[auth.py](src/scheduling/auth.py) 完全透過 Repository 契約方法操作 Session。`api.py` 採 PEP 562 延遲載入 `app`；`GET /healthz` 與預設 `GET /readyz` 零 DB 查詢；`GET /readyz?deep=1` 支援 `SCHEDULING_READYZ_DEEP_TOKEN`（HTTPS 環境未設定時 fail-closed 回 `403`）與 5 秒快取（鎖不跨 I/O）。
- **輕量化單一同源容器、每日加密 R2 備份與發布手冊。** [Dockerfile](Dockerfile) 以 `node:24-slim`（對齊 `.nvmrc`）、`ghcr.io/astral-sh/uv:0.13.9` 與 `python:3.12-slim` ＋ `uv sync --locked --no-dev --no-editable` 產出 `< 450 MB` 非 root 映像（`/app/.venv` 與 `/app/web/dist` 維持 `root:root` 唯讀、零 Chromium／字型，內建 Python `/healthz` 探針與 `PYTHONDONTWRITEBYTECODE=1`）；[docker-compose.yml](docker-compose.yml) 以 `.env.app` 與必填 `${VAR:?}` 防呆，配置 `init: true`、`read_only: true`、`tmpfs /tmp`、`cap_drop: [ALL]`、`no-new-privileges`、`pids_limit: 256`、`shm_size: 128m`、`mem_limit: 3g`、log rotation、`stop_grace_period: 85s` 與固定子網 `172.28.0.0/24`，僅內網 `expose: ["8000"]` 對接 [Caddyfile](Caddyfile)（官方 Cloudflare CIDR `trusted_proxies_strict`、`request_body max_size 2MB`、Origin CA 註解範本）。[backup_pg_to_r2.sh](scripts/backup_pg_to_r2.sh) 透過 `.env.backup` 與 `DATABASE_URL_DIRECT`（寫入 `0600` `.pgpass`、拒絕 `-pooler.`）產出加密 `pg_dump` 上傳 Cloudflare R2、含失敗 webhook／成功 heartbeat 與 JSON UTC 輪替（保留至少 7 份）；[release-runbook.md](docs/release-runbook.md) 記錄不可變 Tag 發布、Expand/Contract 遷移、上線前 `pg_restore` 必測步驟、外部 5 分鐘 `/healthz` 告警、三段式回滾與 `FUT-005` HTTPS 驗收表。

### 規劃中的執行與資料邊界

100+ 間診所規模化（`PLAN.md` 6.5 獨立 Worker 與 Redis 分散式 `RateLimiter` 實作）與正式網域 HTTPS 上線驗收（`FUT-005`）保留於後續里程碑。[網站與未來開發範圍](openspec/specs/release-scope/spec.md)

## 專案目錄樹

```text
Scheduling-CPSAT/
├── AGENTS.md                專案摘要與文件索引
├── ARCHITECTURE.md          架構圖、資料流與主要目錄
├── DESIGN.md                跨模組技術需求與選型
├── PLAN.md                  開發階段與雲端里程碑
├── Dockerfile               Multi-stage 輕量化單一同源映像（uv:0.13.9、node:24-slim → python:3.12-slim，< 450 MB，非 root，/app/.venv 唯讀）
├── .dockerignore            排除主機 .venv、node_modules、測試、DB 與遞迴機密檔
├── docker-compose.yml       加固唯讀單一同源容器（.env.app、cap_drop ALL、read_only、stop_grace_period 85s）、Caddy TLS 代理與可選 local-db Postgres 16
├── Caddyfile                Caddy 2 HTTPS 反向代理範本（trusted_proxies_strict 含 Cloudflare CIDRs、2MB request_body 上限）
├── .env.example             正式執行期 .env.app 範本（Neon PostgreSQL、OAuth、代理、探針、佇列／預算／大小／限流）
├── .env.backup.example      備份主機專用 .env.backup 範本（DATABASE_URL_DIRECT、R2、age/GPG、webhook／heartbeat）
├── scripts/
│   └── backup_pg_to_r2.sh   每日以 DATABASE_URL_DIRECT（.pgpass）執行加密 pg_dump 上傳 Cloudflare R2、告警心跳與 UTC 輪替
├── docs/
│   ├── clinic-profile.md         診所月排班驗收參數及填值狀態
│   ├── cloud-deployment-cost.md  雲端部署選型與各階段月成本試算
│   ├── release-runbook.md        發布、Expand/Contract 遷移、R2 pg_restore 演練、告警、三段式回滾與 FUT-005 驗收表
│   ├── spec-writing.md           規格撰寫與更新規則
│   └── cp-sat-handoff/           本機舊系統參考資料，Git 已忽略
├── openspec/
│   ├── config.yaml          OpenSpec 工作流程設定
│   ├── specs/               正式能力與驗收情境
│   └── changes/             變更提案與 archive/ 封存目錄
├── src/scheduling/
│   ├── api.py               HTTP API（探針與 HTTPS fail-closed deep token、OAuth／刪帳、分離儲存、訪客暫存與降載開關、佇列位置／上限、budgetMs 驗證、分層限流、503/429）、延遲 app 匯出、SPA 路由
│   ├── config.py            集中環境變數解析（含 Postgres URL 驗證、-pooler. 直連防呆、web_dist_dir、佇列／預算／大小／限流參數）與 HTTPS 防呆
│   ├── ops.py               純 ASGI TrustedProxyMiddleware、512 KB 請求體上限、安全標頭／主站 CSP、Fail-Closed 同源防護、JSON 日誌與脫敏 Sentry
│   ├── rate_limit.py        可抽換滑動視窗 RateLimiter Protocol、InMemorySlidingWindowRateLimiter（僅記 allowed、LRU 上限）與原子 check_limits
│   ├── auth.py              Google OAuth 2.0 (PKCE + 加密 oauth_txn Cookie)、可注入測試替身與方言無關 Session 協調
│   ├── ephemeral.py         未登入訪客純記憶體暫存工作與報告儲存（零 DB 寫入、心跳 30s／最大 300s 逾時清理、同 IP 活躍限制、TTL／關頁清除）
│   ├── runner.py            純事件驅動登入優先背景排程器（閒置零 SQL、認領指數退避、budgetMs+15s 硬超時看門狗、發布重試、子行程清理）、stop(drain_timeout=60s) 優雅排空與獨立驗證發布
│   ├── report_service.py    同版報告協調服務：啟動復原與凍結快照 HTML 重試
│   ├── reporting.py         純報告資料建構與列印友善 Jinja2 HTML 渲染（Header/Meta CSP 分離）
│   ├── delivery_service.py  同版報告寄送協調服務：開關啟用時啟動、冪等意圖、刪帳取消待寄與交易外 SMTP 派送
│   ├── mail.py              純郵件表格組裝與受控 SMTP 轉接
│   ├── cloud_run.py         Metadata 身分與 Jobs 派發、訪客轉發
│   ├── job_worker.py        登入工作有界排空入口
│   ├── guest_replay.py      同步回應的短期記憶體暫存
│   ├── guest_worker.py      私有同步訪客 ASGI
│   ├── turnstile.py         Cloudflare 權杖驗證
│   ├── quotas.py            持久化配額、派發協調及租約
│   ├── run_views.py         共用訪客請求與班表輸出
│   ├── worker.py            獨立 spawn 求解子行程：num_search_workers=1、接收序列化輸入、回報進度與快照
│   ├── contracts.py         分離（診所設定／當月排休）與完整月份設定契約驗證（含 NUL 字元拒收與規模上限 30/10/8/100）
│   ├── domain.py            純資料指派、計分、正常／最終快照與追蹤型別
│   ├── policy.py            有效政策與呈現預設
│   ├── calendar.py          月曆、固定班與排休展開
│   ├── rest.py              個人容量與預排休
│   ├── normal.py            正常班可行性模型
│   ├── staffing.py          每日不同正職下限推算與舊版明示需求讀取
│   ├── solver.py            整月與有限候選的分層順位（v3 十七項，舊版十九項）分層最佳化與週六配對（num_search_workers=1）
│   ├── bounds.py            正常班各順位的數學下界與 Leximin 逐項上界
│   ├── joint.py             鎖定正常分數與個人保障後，聯合調整日期與回補分配
│   ├── backfill.py          正常快照凍結、雙層動態回補與正常／最終統計
│   ├── exact_ratio.py       精確比例的整數編碼
│   ├── scoring.py           週目標推導、月指標抽取與依版本獨立評分
│   ├── validation.py        正常與回補兩階段指派之獨立硬條件與指標檢核
│   ├── snapshots.py         不可變輸入快照、兩輪快照無損序列化與純 Python 獨立驗證
│   ├── storage_common.py    儲存層共用例外、UUID 正規化、NUL 字元拒收與確定性 JSON 雜湊
│   ├── storage_shared.py    SQLite 與 PostgreSQL 共用之契約驗證、列格式化、UTC ISO 正規化與常數
│   ├── report_store.py      SQLite 報告版本、凍結 HTML 快照與 deliveries.seq 寄送儲存
│   ├── repository.py        SQLite 短交易入口（含排隊位置／活躍鎖）、Auth Session 契約與 create_repository() 工廠
│   ├── pg_repository.py     託管 PostgreSQL 持久化實作（Neon pooled/direct、keepalives、單一 RTT set_config、統一鎖序、SKIP LOCKED、savepoint 冪等、排隊位置／活躍鎖與安全重試）
│   ├── pg_migrations/
│   │   ├── 0001_initial_v4.sql  PostgreSQL 編號初始遷移（13 表、TEXT Canonical JSON、TIMESTAMPTZ、deliveries.seq、單工作空間活躍索引）
│   │   ├── 0002_cloud_run_quotas_and_lease.sql
│   │   └── 0003_guest_request_claims.sql
│   ├── schema.sql           SQLite 結構 migration v1
│   ├── schema_v2.sql        SQLite 結構 migration v2
│   ├── schema_v3.sql        SQLite 結構 migration v3
│   ├── schema_v4.sql        SQLite 結構 migration v4
│   ├── schema_v5.sql        SQLite 結構 migration v5（deliveries.seq 取代 rowid，移除重複 deliveries_history 索引）
│   ├── schema_v6.sql        SQLite 結構 migration v6（runs_one_active_per_workspace 單工作空間活躍部分唯一索引）
│   ├── schema_v7.sql        租約與配額
│   └── schema_v8.sql        匿名請求去重
├── .github/
│   ├── dependabot.yml       每週群組化 npm／uv／GitHub Actions 依賴更新
│   └── workflows/           PR 閘門（前端、稽核、後端、Playwright E2E、Postgres 16 契約與 Docker/Trivy 冒煙）、每週安全掃描與人力認證
├── web/
│   ├── src/                 React 入口、認證與跨分頁同步、帳號選單（原生 dialog）、ErrorBoundary、法律頁、設定（降載公告／限流回饋／草稿承接）、進度（忙線動畫／退避）、班表／報告與建議人數頁
│   │   ├── guestStorage.ts  同步訪客分頁暫存
│   │   └── Turnstile.tsx    訪客驗證元件
│   ├── index.html           Vite 頁面入口
│   ├── package.json         前端依賴與建置命令
│   └── package-lock.json    前端依賴鎖檔
├── tests/                   契約、PostgreSQL 16 等價與閒置／排空、分離儲存、OAuth／刪帳、安全維運、求解、跨規模人力認證、報告與寄送測試
│   ├── browser/             Playwright 瀏覽器操作與 E2E 驗收
│   └── fixtures/            人工可核對的案例
├── validation/              獨立的環境、數值界限實驗與跨人力情境量測（benchmark_staffing.py、compare_patterns.py）
├── data/                    本機執行資料，Git 已忽略
├── .python-version          Python 執行版本
├── pyproject.toml           PEP 517 hatchling 建置設定與鎖版依賴（含 psycopg[binary,pool]、uvicorn）
├── uv.lock                  Python 依賴鎖檔
└── .nvmrc                   Node.js 執行版本
```

當模組責任、執行流程、資料邊界或主要路徑變更時，在同一項變更更新對應圖線、說明與目錄樹。規劃中的流程接通後，依實際入口及驗收證據更新狀態。

# 診所排班系統架構

目前可從瀏覽器操作的流程已涵蓋：頁首右上方 **Google OAuth 2.0 登入／展開式帳號選單（登出／永久硬刪除帳號）**、**已登入帳號之三層分離儲存**（支援本機 SQLite 與正式環境託管 PostgreSQL `PostgresRepository`，具備 Canonical SHA-256 逐位元等價、編號遷移、單工作空間活躍索引與可開關式受控 SMTP 寄送，預設關閉回 `403 FEATURE_DISABLED`）、**未登入訪客零持久化記憶體暫存排班**（零 DB 寫入、完整月班表與 CSP 相容網頁報告／瀏覽器列印 PDF，關閉分頁後清除）、**純事件驅動 `RunExecutor`（閒置零資料庫輪詢）與 `stop(drain_timeout=65s)` 優雅停機**、**全站安全標頭／Fail-Closed 同源防護／單一 ASGI 可信任代理／不喚醒 DB 之健康探針／去識別 JSON 日誌**，以及**輕量化單一同源 Multi-stage `Dockerfile`（`< 450 MB`、非 root）、`docker-compose.yml`（Caddy TLS 代理，容器不暴露公網埠）、每日加密 R2 備份腳本與發布／回滾手冊**。

## 整體架構圖

實線是現有操作或測試呼叫，虛線是待開發或待正式網域接入驗收的流程。

```mermaid
flowchart TB
    User["排班管理者／訪客"]
    subgraph Site["單一同源雲端入口（已提供 Caddyfile／docker-compose.yml，待正式網域 FUT-005 驗收）"]
        Proxy["Cloudflare Proxy → 亞太區 4 GB VPS Caddy（80/443 TLS 終止）"]
    end
    subgraph App["現況 · 單一同源 Docker 容器（app:8000 僅內網 expose，非 root）"]
        UI["React SPA · 帳號選單（原生 dialog 刪帳）、ErrorBoundary、/privacy 與 /terms、設定、工作進度、歷次班表／報告、建議人數頁"]
        Ops["Ops 中介層 · TrustedProxyMiddleware、安全標頭／主站 CSP、assets 長快取、Fail-Closed 同源保護、X-Request-Id 與去識別 JSON 日誌"]
        API["FastAPI · /healthz、/readyz、/api/auth/*、/api/clinic-settings、/api/monthly-leaves、/api/guest/*、/api/runs、/api/reports、/api/deliveries（503 DATABASE_BUSY）"]
        Cfg["config.py · 統一環境變數（含 DATABASE_URL / DATABASE_URL_DIRECT）與 HTTPS 啟動檢核"]
        Auth["AuthService · Google OAuth 2.0 (PKCE + 加密 oauth_txn Cookie) 與方言無關 Session 契約"]
        Input["Pydantic 分離與合成契約、日曆衝突檢核與缺漏確認"]
        Runner["RunExecutor · 純事件驅動喚醒（閒置零 SQL）、stop(drain_timeout=65s) 優雅排空與獨立驗證"]
        ReportSvc["ReportService · 凍結版報告資料與列印友善 Jinja2 HTML（Header/Meta CSP 分離）"]
        DelivSvc["DeliveryService · 僅開關啟用時啟動、已登入專用冪等寄送與待寄取消"]
        Worker["Spawn 子行程 · 整月十九順位最佳化與雙層動態回補"]
        Repo["create_repository() · 共用 storage_shared.py，依 DATABASE_URL 切換 PostgresRepository 或 SQLite Repository"]
        GuestRAM["EphemeralGuestStore · 分頁專屬記憶體暫存（零 DB 寫入、關頁／TTL 回收）"]
        DB[("託管 PostgreSQL（Neon Free/Launch，pg_migrations TEXT+TIMESTAMPTZ）或本機 SQLite v1–v5")]
        UI -->|"OAuth 登入／登出／刪帳、分離設定與排休覆寫、開始排班、回看版本與列印報告"| Ops
        Ops --> API
        API -.->|"啟動載入設定"| Cfg
        API -->|"驗證 Session Cookie 或 OAuth 握手"| Auth
        Auth --> Repo
        API -->|"保存與發起前檢核"| Input
        API -->|"已登入：讀寫唯一診所設定、按月排休、歷史版本與 13 表硬刪"| Repo
        API -->|"未登入訪客：分頁暫存排班、查詢與關頁清除"| GuestRAM
        API -->|"事件喚醒排程器／中止已清除訪客或已刪帳求解"| Runner
        API -->|"觸發或重試同版凍結 HTML 報告（持久化／暫存）"| ReportSvc
        API -->|"開關啟用時發起寄送或刪帳取消待寄"| DelivSvc
        Runner -->|"已登入工作認領與發布"| Repo
        Runner -->|"訪客工作認領與發布（零 DB 寫入）"| GuestRAM
        Runner -->|"發布後非阻塞觸發"| ReportSvc
        Runner -->|"序列化輸入／進度佇列"| Worker
        ReportSvc --> Repo
        ReportSvc --> GuestRAM
        DelivSvc --> Repo
        Repo --> DB
    end
    subgraph Core["現況 · 後端運算與獨立驗證"]
        Normal["月份輸入展開、個人容量、預排休與正常班可行性"]
        Rank["整月十九順位最佳化、週六配對與雙層動態回補"]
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

- **託管 PostgreSQL 持久化（Neon Free 休眠友善）與本機 SQLite 契約等價。** [storage_shared.py](src/scheduling/storage_shared.py) 集中與 SQL 無關之驗證、格式化、UTC ISO 時間正規化與常數；[repository.py](src/scheduling/repository.py) 提供 `create_repository()` 工廠，未設 `DATABASE_URL` 時沿用 SQLite（v1–v5 遷移，含 `deliveries.seq`），設定 `DATABASE_URL` 時自動切換 [pg_repository.py](src/scheduling/pg_repository.py)。PostgreSQL 區分 `DATABASE_URL`（pooled，`prepare_threshold=None`、`connect_timeout=10`、`ConnectionPool(min_size=0, max_idle=180)`）與 `DATABASE_URL_DIRECT`（以交易級 `pg_advisory_xact_lock` ＋ `lock_timeout` 執行 [pg_migrations/0001_initial_v4.sql](src/scheduling/pg_migrations/0001_initial_v4.sql)）；所有快照 JSON 欄採 `TEXT`（不用 `JSONB`）以維持 Canonical SHA-256 逐位元等價，Check-Then-Write 全數使用 `FOR UPDATE`／`ON CONFLICT DO NOTHING RETURNING`，冷啟重試僅限取線與寫入前，且 [api.py](src/scheduling/api.py) 攔截 `psycopg` 瞬斷／逾時轉回 `503 DATABASE_BUSY`（含 `Retry-After`）。[PostgreSQL 契約測試](tests/test_postgres_repository.py)
- **純事件驅動排程器與優雅停機排空。** [runner.py](src/scheduling/runner.py) 移除 50ms 空轉輪詢，佇列清空後改為事件等待（閒置時對資料庫嚴格零 SQL 查詢，讓 Neon Free 順利休眠）；收到停機信號時 `stop(drain_timeout=65.0)` 搭配容器 `stop_grace_period: 75s` 停止認領新工作並等待進行中 CP-SAT 子行程正常收尾發布。
- **統一設定、安全中介層、無狀態 OAuth、帳號硬刪除與健康探針。** [config.py](src/scheduling/config.py) 集中解析環境變數並於 HTTPS 正式環境強制驗證 `SCHEDULING_SESSION_SECRET`、`GOOGLE_REDIRECT_URI` 同源、禁 `COOKIE_SECURE=0` 與非 `.example` 客服信箱；[ops.py](src/scheduling/ops.py) 提供純 ASGI `TrustedProxyMiddleware`（支援 `::ffff:`、多標頭 XFF/右端 XFP、禁 `*` 與 `/0`）與 `SecurityAndObservabilityMiddleware`（安全標頭、主站 CSP、`/assets/*` 長快取、Fail-Closed 同源防護、未匹配路由去高基數與 500 安全標頭保護、脫敏 Sentry）。[auth.py](src/scheduling/auth.py) 完全透過 Repository 契約方法操作 Session。`GET /healthz` 與預設 `GET /readyz` 零 DB 查詢；`GET /readyz?deep=1` 支援可選 `SCHEDULING_READYZ_DEEP_TOKEN` 與 5 秒快取。
- **輕量化單一同源容器、每日加密 R2 備份與發布手冊。** [Dockerfile](Dockerfile) 以 `node:24-slim`（對齊 `.nvmrc`）與 `python:3.12-slim` ＋ `uv sync --locked --no-dev --no-editable` 產出 `< 450 MB` 非 root 映像（零 Chromium／字型，內建 Python `/healthz` 探針）；[docker-compose.yml](docker-compose.yml) 僅內網 `expose: ["8000"]` 對接 [Caddyfile](Caddyfile)，並配置 `mem_limit: 3g`、log rotation 與 `stop_grace_period: 75s`。[backup_pg_to_r2.sh](scripts/backup_pg_to_r2.sh) 透過 `DATABASE_URL_DIRECT` 產出加密 `pg_dump` 上傳 Cloudflare R2；[release-runbook.md](docs/release-runbook.md) 記錄不可變 Tag 發布、Expand/Contract 遷移、上線前 `pg_restore` 必測步驟、外部 5 分鐘 `/healthz` 告警、三段式回滾與 `FUT-005` HTTPS 驗收表。

### 規劃中的執行與資料邊界

資源優先佇列（已登入優先、訪客使用剩餘資源並於忙線顯示等待動畫與預估等待時間）、分層速率限制與輸入規模防護（`2026-12-25-priority-scheduling-queue-and-rate-limits`），以及 100+ 間診所規模化（`PLAN.md` 6.5 獨立 Worker 與 Redis），保留於後續里程碑。[網站與未來開發範圍](openspec/specs/release-scope/spec.md)

## 專案目錄樹

```text
Scheduling-CPSAT/
├── AGENTS.md                專案摘要與文件索引
├── ARCHITECTURE.md          架構圖、資料流與主要目錄
├── DESIGN.md                跨模組技術需求與選型
├── PLAN.md                  開發階段與雲端里程碑
├── Dockerfile               Multi-stage 輕量化單一同源映像（node:24-slim → python:3.12-slim，< 450 MB，非 root）
├── .dockerignore            排除主機 .venv、node_modules、測試、DB 與機密
├── docker-compose.yml       單一同源容器（僅 expose 8000）、Caddy TLS 代理與可選 local-db Postgres 16
├── Caddyfile                Caddy 2 HTTPS 反向代理範本
├── .env.example             正式環境、Neon PostgreSQL、OAuth、代理與 R2 備份環境變數範本
├── scripts/
│   └── backup_pg_to_r2.sh   每日以 DATABASE_URL_DIRECT 執行加密 pg_dump 上傳 Cloudflare R2 與 30 天輪替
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
│   ├── api.py               HTTP API（探針、OAuth／刪帳、分離儲存、訪客暫存、工作、報告、開關式寄送、503 DATABASE_BUSY）、SPA 路由
│   ├── config.py            集中環境變數解析（含 DATABASE_URL / DATABASE_URL_DIRECT / web_dist_dir）與 HTTPS 防呆
│   ├── ops.py               純 ASGI TrustedProxyMiddleware、安全標頭／主站 CSP、Fail-Closed 同源防護、JSON 日誌與脫敏 Sentry
│   ├── auth.py              Google OAuth 2.0 (PKCE + 加密 oauth_txn Cookie)、可注入測試替身與方言無關 Session 協調
│   ├── ephemeral.py         未登入訪客純記憶體暫存工作與報告儲存（零 DB 寫入、TTL／關頁清除）
│   ├── runner.py            純事件驅動背景排程器（閒置零 SQL）、stop(drain_timeout=65s) 優雅排空與獨立驗證發布
│   ├── report_service.py    同版報告協調服務：啟動復原與凍結快照 HTML 重試
│   ├── reporting.py         純報告資料建構與列印友善 Jinja2 HTML 渲染（Header/Meta CSP 分離）
│   ├── delivery_service.py  同版報告寄送協調服務：開關啟用時啟動、冪等意圖、刪帳取消待寄與交易外 SMTP 派送
│   ├── mail.py              純郵件表格組裝與受控 SMTP 轉接
│   ├── worker.py            獨立 spawn 求解子行程：接收序列化輸入、回報進度與快照
│   ├── contracts.py         分離（診所設定／當月排休）與完整月份設定契約驗證
│   ├── domain.py            純資料指派、計分、正常／最終快照與追蹤型別
│   ├── policy.py            有效政策與呈現預設
│   ├── calendar.py          月曆、固定班與排休展開
│   ├── rest.py              個人容量與預排休
│   ├── normal.py            正常班可行性模型
│   ├── staffing.py          每日不同正職下限推算與舊版明示需求讀取
│   ├── solver.py            整月與有限候選的十九順位分層最佳化與週六配對
│   ├── backfill.py          正常快照凍結、雙層動態回補與正常／最終統計
│   ├── exact_ratio.py       精確比例的整數編碼
│   ├── scoring.py           週目標推導、月指標抽取與十九分量獨立評分
│   ├── validation.py        正常與回補兩階段指派之獨立硬條件與指標檢核
│   ├── snapshots.py         不可變輸入快照、兩輪快照無損序列化與純 Python 獨立驗證
│   ├── storage_common.py    儲存層共用例外、UUID 正規化與確定性 JSON 雜湊
│   ├── storage_shared.py    SQLite 與 PostgreSQL 共用之契約驗證、列格式化、UTC ISO 正規化與常數
│   ├── report_store.py      SQLite 報告版本、凍結 HTML 快照與 deliveries.seq 寄送儲存
│   ├── repository.py        SQLite 短交易入口、Auth Session 契約與 create_repository() 工廠
│   ├── pg_repository.py     託管 PostgreSQL 持久化實作（Neon pooled/direct、advisory xact lock、FOR UPDATE、冷啟重試）
│   ├── pg_migrations/
│   │   └── 0001_initial_v4.sql  PostgreSQL 編號初始遷移（13 表、TEXT Canonical JSON、TIMESTAMPTZ、deliveries.seq、單工作空間活躍索引）
│   ├── schema.sql           SQLite 結構 migration v1
│   ├── schema_v2.sql        SQLite 結構 migration v2
│   ├── schema_v3.sql        SQLite 結構 migration v3
│   ├── schema_v4.sql        SQLite 結構 migration v4
│   └── schema_v5.sql        SQLite 結構 migration v5（deliveries.seq 取代 rowid）
├── .github/
│   ├── dependabot.yml       每週群組化 npm／uv／GitHub Actions 依賴更新
│   └── workflows/           PR 閘門（前端、稽核、後端、Playwright E2E、Postgres 16 契約與 Docker/Trivy 冒煙）、每週安全掃描與人力認證
├── web/
│   ├── src/                 React 入口、認證與跨分頁同步、帳號選單（原生 dialog）、ErrorBoundary、法律頁、設定、進度、班表／報告與建議人數頁
│   ├── index.html           Vite 頁面入口
│   ├── package.json         前端依賴與建置命令
│   └── package-lock.json    前端依賴鎖檔
├── tests/                   契約、PostgreSQL 16 等價與閒置／排空、分離儲存、OAuth／刪帳、安全維運、求解、跨規模人力認證、報告與寄送測試
│   ├── browser/             Playwright 瀏覽器操作與 E2E 驗收
│   └── fixtures/            人工可核對的案例
├── validation/              獨立的環境與數值界限實驗
├── data/                    本機執行資料，Git 已忽略
├── .python-version          Python 執行版本
├── pyproject.toml           PEP 517 hatchling 建置設定與鎖版依賴（含 psycopg[binary,pool]、uvicorn）
├── uv.lock                  Python 依賴鎖檔
└── .nvmrc                   Node.js 執行版本
```

當模組責任、執行流程、資料邊界或主要路徑變更時，在同一項變更更新對應圖線、說明與目錄樹。規劃中的流程接通後，依實際入口及驗收證據更新狀態。

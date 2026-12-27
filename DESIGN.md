# 整體技術設計

第一版要在單一本機工作空間重現一次月排班：管理者能找回當次輸入，系統能獨立核對指派，報告能追溯到同一次結果。以下記錄跨模組共同遵循的技術需求。已接通的模組與資料流見 [架構圖](ARCHITECTURE.md)。

## 技術選擇與落地狀態

| 範圍 | 技術與用途 | 目前狀態 |
|---|---|---|
| 使用者介面 | React、TypeScript、Vite。頁首整合 Google OAuth 展開式帳號選單（登出／防誤觸永久刪帳）；內建 `ErrorBoundary`、`/privacy` `/terms` 法律頁與 CSP 相容訪客 `blob:` 列印。 | 設定、工作進度、歷次班表與報告（寄送依後端開關隱藏）、建議人數說明頁、帳號選單與法律頁均已落地。[前端入口](web/src/App.tsx) · [認證與跨分頁同步](web/src/auth.tsx) · [帳號選單](web/src/AccountMenu.tsx) · [錯誤邊界](web/src/ErrorBoundary.tsx) · [法律頁](web/src/LegalPages.tsx) |
| 應用與契約 | Python、FastAPI、Pydantic。集中環境設定（`config.py`），驗證分離診所設定、當月排休、規模上限（30 人／10 職／8 班／100 固定班）與完整合成契約，依 Session Cookie 或訪客暫存識別分流。 | 已接通 `/healthz`、`/readyz`、`/api/auth/*`（含 `DELETE /account`、`features.guestSchedulingEnabled`）、`/api/clinic-settings`、`/api/monthly-leaves`、`/api/guest/*`、`/api/runs`（0-indexed `queueAhead`、`queueTier`、`effectiveBudgetMs`）、`/api/reports`、`/api/deliveries`（預設關閉回 `403 FEATURE_DISABLED`）。[HTTP 入口](src/scheduling/api.py) · [環境設定](src/scheduling/config.py) · [認證](src/scheduling/auth.py) |
| 安全與維運 | 純 ASGI `TrustedProxyMiddleware`（禁 `*` CIDR、XFF 右向左剝除、不讀動態 `X-Forwarded-Host`）、`SecurityAndObservabilityMiddleware`（512 KB 純 ASGI 請求體上限含 chunked、安全標頭、主站 CSP、`/assets/*` 長快取、Fail-Closed 同源防護、`X-Request-Id`、route template 去識別 JSON 日誌、可選脫敏 Sentry）與可抽換滑動視窗 `RateLimiter`。 | 已落地並納入 CI 漏洞掃描（`ci.yml`、`security-weekly.yml`、`dependabot.yml`）與 `uvicorn==0.54.0` 釘版。[安全與觀測中介層](src/scheduling/ops.py) · [速率限制](src/scheduling/rate_limit.py) · [報告 CSP](src/scheduling/reporting.py) |
| 運算與驗證 | OR-Tools CP-SAT（規格不變量 `num_search_workers = 1`）表達硬條件與十九順位嚴格最佳化；獨立驗證器依來源資料檢核正常與回補結果。 | 已完整落地並納入多規模人力認證與隨機休假 Fuzz 驗證。[舒適公平型規格](openspec/specs/comfort-scheduling/spec.md) |
| 持久化與訪客暫存 | 雙後端持久化（正式環境 `psycopg[binary,pool]` 託管 PostgreSQL `PostgresRepository`；本機開發與快速回歸沿用 SQLite v1–v7，含 `schema_v6.sql` `runs_one_active_per_workspace` 單工作空間活躍原子鎖，共用 `storage_shared.py`）與純記憶體 `EphemeralGuestStore`（心跳 30s／最大 300s 逾時清理、同 IP 活躍限制）。PostgreSQL 以 `TEXT` 存快照 JSON 保住 Canonical SHA-256 逐位元等價、`TIMESTAMPTZ` 轉 UTC ISO、`ConnectionPool(min_size=0, max_idle=180, timeout=5.0)` 休眠友善、統一鎖序（`workspaces → users → auth_sessions`）、SQLSTATE 白名單單層重試與 `DATABASE_URL_DIRECT` 交易級鎖遷移；未登入訪客零 DB 寫入。 | 已落地並通過 PostgreSQL 16 契約／SHA-256 逐位元等價、跨帳號隔離、真並發無死鎖、單工作空間活躍鎖、13 表硬刪與 `503 DATABASE_BUSY` 驗證。[PG 儲存](src/scheduling/pg_repository.py) · [PG 遷移](src/scheduling/pg_migrations/0001_initial_v4.sql) · [共用儲存邏輯](src/scheduling/storage_shared.py) · [訪客暫存](src/scheduling/ephemeral.py) · [目標資料契約](openspec/specs/schedule-data/spec.md) |
| 背景工作、容器與交付 | 獨立 `spawn` 子行程求解、純事件驅動登入優先 `RunExecutor`（閒置零 DB 查詢、失敗退避、`budgetMs + 15s` 父行程硬超時看門狗、孤兒行程收尾、`stop(drain_timeout=60s)` 優雅排空）、輕量化 Multi-stage `Dockerfile`（`< 450 MB`、非 root、`root:root` 唯讀 `.venv`）、`docker-compose.yml`（`.env.app` 憑證隔離、`read_only`、`cap_drop ALL`、Caddy TLS、無公網埠暴露）與每日加密 R2 備份腳本。 | 已落地並納入 CI PostgreSQL 16 契約回歸與硬化 `docker-smoke`＋Trivy 映像掃描。[背景排程器](src/scheduling/runner.py) · [Dockerfile](Dockerfile) · [docker-compose.yml](docker-compose.yml) · [R2 備份腳本](scripts/backup_pg_to_r2.sh) · [發布手冊](docs/release-runbook.md) |

## 跨模組需求

1. **輸入可追溯。** 設定使用穩定 ID 引用班別、職務與人員。已登入帳號分離覆寫診所設定與當月排休，建立排班版本時將當下診所設定、當月排休與有效政策凍結為不可變 `input_json` 快照，確保後續覆寫不影響既有歷史班表與報告；PostgreSQL 快照欄位嚴格使用 `TEXT`（不用 `JSONB`）保住 Canonical SHA-256 逐位元等價，輸入與序列化邊界均拒絕 `\x00` NUL 字元。[資料契約](openspec/specs/schedule-data/spec.md) · [SQLite 儲存](src/scheduling/repository.py) · [PostgreSQL 儲存](src/scheduling/pg_repository.py)
2. **求解結果可獨立核對。** 舒適公平型依序處理正常班與回補。公平性比較遵守已核准的十九順位與精確比例；每次交付均需檢核硬條件並重算指標。應分別呈現合法可行、已證明最優、已證明無解及限時未取得解。時數達標型另有自己的政策與核准流程。[舒適公平型運算與驗收](openspec/specs/comfort-scheduling/spec.md) · [時數達標型](openspec/specs/release-scope/spec.md)
3. **報告跟隨選定版本。** 正常班與最終結果各有快照，歷史畫面、凍結網頁報告、瀏覽器列印／另存 PDF 與（啟用後之）已登入郵件均指向管理者選定的版本。求解、報告與寄送分別記錄狀態，郵件關閉或失敗時仍可查閱班表與列印報告。[後端交付規格](openspec/specs/scheduling-service/spec.md) · [前端操作規格](openspec/specs/schedule-view/spec.md)
4. **工作空間隔離、無狀態 OAuth、同源防護與帳號硬刪除。** 每個 Google OAuth 2.0 註冊帳號對應唯一一個 `ACCOUNT` 工作空間，PKCE `state`／`code_verifier` 存於短期簽章加密 `HttpOnly` Cookie（`scheduling_oauth_txn`）防禦 Login CSRF。所有帶 Session Cookie 之狀態變更 API 執行 Fail-Closed 同源驗證（拒 `Origin: null`、跨站 `Sec-Fetch-Site` 與缺來源標頭）。`DELETE /api/auth/account` 單一交易砍 Session 後以 `DELETE FROM runs ... RETURNING` 取得並中止進行中子行程、硬刪 13 表與待寄工作；`runner.py` 遇 `update_run_progress == False` 立即中止子行程。
5. **休眠友善資料庫、優雅停機與去識別觀測。** `RunExecutor` 採純事件驅動喚醒（閒置零 SQL、領取失敗指數退避）且 `ConnectionPool` 設 `min_size=0, max_idle=180, timeout=5.0`，搭配 `GET /healthz` 與預設 `GET /readyz` 零 DB 查詢（僅 `?deep=1` 執行 `SELECT 1`，HTTPS 環境強制必填 `SCHEDULING_READYZ_DEEP_TOKEN` 否則 fail-closed 回 `403`，支援 5 秒快取），避免高頻探針與輪詢阻礙 Neon Free 自動休眠。資料庫瞬態／連線池錯誤依 SQLSTATE 轉為 `503 DATABASE_BUSY`（含 `Retry-After` 與 `Cache-Control: no-store`），永久錯誤轉 `500 INTERNAL_ERROR`；`runner.stop(drain_timeout=60s)` `<` `uvicorn --timeout-graceful-shutdown 75` `<` `stop_grace_period: 85s` 並於排空期回 `503 SERVICE_DRAINING`。結構化 JSON 日誌僅記錄路由樣板，嚴禁記錄 query string、Cookie 或員工排休明細。
6. **登入優先佇列、資源防線、硬超時看門狗與分層限流。** SQLite [schema_v6.sql](src/scheduling/schema_v6.sql) 與 PostgreSQL 均建立部分唯一索引 `runs_one_active_per_workspace`（`WHERE job_state IN ('QUEUED', 'RUNNING')`），原子強制單工作空間同時最多 1 筆活躍工作（衝突回 `409 ACTIVE_RUN_EXISTS`，同 `Idempotency-Key` 仍優先重播）。[contracts.py](src/scheduling/contracts.py) 限制輸入規模（`staff <= 30`、`roles <= 10`、`shifts <= 8`、`fixed_assignments <= 100`）；[ops.py](src/scheduling/ops.py) 以純 ASGI `receive()` 包裝強制請求體上限（`SCHEDULING_MAX_BODY_BYTES=524288`，含 chunked，超限回 `413 CONTENT_TOO_LARGE`）。求解器維持 `num_search_workers = 1` 不變量，父行程看門狗於 `budgetMs + 15s` 強制終止失控子行程標為 `FAILED`（`WORKER_HARD_TIMEOUT`）。`budgetMs` 依身分驗證（未傳預設已登入 `60s`／訪客 `45s`，超限回 `422 INVALID_BUDGET` 並附 `effectiveBudgetMs`）。[ephemeral.py](src/scheduling/ephemeral.py) 實施訪客心跳逾時與最大排隊壽命自動釋放（回 `404 GUEST_QUEUE_EXPIRED`）與同 IP 活躍限制；`GET /api/runs/{runId}` 回傳 0-indexed `queueAhead` 與 `queueTier`。[rate_limit.py](src/scheduling/rate_limit.py) 提供可抽換 `RateLimiter` Protocol 與 `InMemorySlidingWindowRateLimiter`（僅記 allowed、原子雙趟 `check_limits`、`max_keys` 防 OOM；建單核心額度僅於 `202` 扣減，排除 `409`/`422`/重播；超限統一回 `429 RATE_LIMITED` + `Retry-After`；`/healthz`、`/readyz`、`/api/guest/session/clear` 與 SPA/靜態檔免限流）。相關環境變數預設值：`GUEST_SCHEDULING_ENABLED=1`、`SCHEDULING_GUEST_QUEUE_HEARTBEAT_SEC=30`、`SCHEDULING_GUEST_QUEUE_MAX_WAIT_SEC=300`、`SCHEDULING_MAX_BODY_BYTES=524288`、`SCHEDULING_MAX_AUTH_BUDGET_MS=90000`、`SCHEDULING_MAX_GUEST_BUDGET_MS=60000`、`SCHEDULING_MAX_AUTH_QUEUE=50`、`SCHEDULING_MAX_GUEST_QUEUE=20`、`SCHEDULING_RATELIMIT_MAX_KEYS=10000`、`SCHEDULING_RL_AUTH_RUN_PER_MIN=3`、`SCHEDULING_RL_AUTH_RUN_PER_HOUR=30`、`SCHEDULING_RL_GUEST_RUN_PER_10MIN=3`、`SCHEDULING_RL_GUEST_RUN_PER_HOUR=10`、`SCHEDULING_RL_OAUTH_PER_MIN=10`、`SCHEDULING_RL_WRITE_PER_MIN=60`、`SCHEDULING_RL_READ_AUTH_PER_MIN=180`、`SCHEDULING_RL_READ_GUEST_PER_MIN=300`。

## 建置與驗證

Python 由 uv 依 [.python-version](.python-version)、[pyproject.toml](pyproject.toml)（PEP 517 `hatchling`，釘版 `uvicorn==0.54.0` 與 `psycopg[binary,pool]==3.3.11`）與 [uv.lock](uv.lock) 重建；前端由 nvm 選用 [.nvmrc](.nvmrc) 指定的 Node.js，再由 npm 依 [套件宣告](web/package.json) 與 [鎖檔](web/package-lock.json) 建置。PR CI 強制執行生產環境 `npm audit --package-lock-only --omit=dev --audit-level=high`、`pip-audit`、核心 Playwright E2E、PostgreSQL 16 契約測試與 `docker-smoke`（`< 450 MB`、非 root、Trivy `HIGH`/`CRITICAL` 掃描）；另有每週全量掃描（`security-weekly.yml`）與群組化 Dependabot。

pytest 驗證契約、保存交易與求解規則，Playwright 驗證管理者從瀏覽器完成的操作。小型窮舉案例用來核對公平性順位；完整月份需另行驗證求解、版本及報告。診所端到端驗收使用[已核准的實際參數](docs/clinic-profile.md)，執行結果記在對應 [OpenSpec change](openspec/changes/) 的 tasks.md。

| 操作 | 根目錄命令 |
|---|---|
| 重建 Python 與前端環境 | 依序執行 `uv sync --locked`、`nvm use`、`npm --prefix web ci` |
| 驗證公平性、完整應用、PostgreSQL 或瀏覽器操作 | `uv run --locked pytest tests/test_scoring.py -q`、`TEST_DATABASE_URL=... uv run --locked pytest tests/test_postgres_repository.py -q`、`uv run --locked pytest -m "not staffing_certified and not staffing_fuzz" -q` |
| 建置單一同源容器與本地啟動 | `docker build -t clinic-scheduling:local .`；本機開發：`npm --prefix web run build && uv run --locked uvicorn scheduling.api:create_app --factory --host 127.0.0.1 --reload` |
| 啟動前端開發服務 | `npm --prefix web run dev` |

## Change D 執行與配額

預設 inline 保留背景 RunExecutor。cloud_run_job 模式在建單交易中先處理冪等回放、活躍鎖及輸入確認，再序列化配額檢查。SQLite 用 BEGIN IMMEDIATE，PostgreSQL 鎖定派發狀態單列。交易提交後才呼叫 Jobs API。待認領派發保留 30 秒，排隊與最近派發均超過 15 秒時由進度查詢補派。求解端認領時再檢查並行上限。

Job 最多處理 10 筆，180 秒後停止認領。每 10 秒更新心跳，逾最後心跳（缺值則用開始或建立時間）加上求解預算與 60 秒寬限時回收，保留正常班檢查點。發布後同步建立報告。

設定訪客服務 URL 後，主站先驗證資料與 Turnstile，按台北日預扣匿名額度，失敗退回原扣款日期。獨立服務僅在記憶體求解及驗證，最多 45 秒。瀏覽器以 sessionStorage 保留最近三筆，容量不足先淘汰舊版，再退回記憶體。詳見[部署與成本限制](docs/cloud-run-deployment.md)。

### 同步訪客重送與 Job 續派

Web 將訪客分頁 UUID 和 Idempotency-Key 合成匿名摘要，以同一交易取得 24 小時去重記錄並預扣額度。資料庫只存該摘要和到期時間，逾期記錄於後續預扣時清理。輸入內容、輸入指紋、權杖、班表和報告均不落盤。轉發失敗退額，保留去重記錄以防遠端仍在求解。

原實例在記憶體暫存最多 128 筆成功回應，合計上限 16 MiB，五分鐘內相同輸入可重播，清除分頁工作階段時同步移除。相同 key 但不同輸入回 409。跨實例、求解中或已無暫存時，通過驗證及限流的重複請求回 409 GUEST_REQUEST_ALREADY_SUBMITTED。內外層回應均標示 no-store。

Job 因達到軟時限或筆數上限結束時，透過與 Web 共用的派發交易檢查剩餘工作及可用名額。空佇列或已滿載時不續派。進度查詢仍保留補派機制。

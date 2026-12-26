# 診所排班系統架構

目前可從瀏覽器操作的流程已涵蓋：頁首右上方 **Google OAuth 2.0 登入／展開式帳號選單（登出／永久硬刪除帳號）**、**已登入帳號之三層分離儲存**（唯一一份覆寫式診所設定含凍結保護與「編輯設定／完成編輯」切換、進入設定頁預設下個月 `n+1` 並自動跳轉「當月排休」、每月一份覆寫式當月排休、同月多份凍結快照排班版本與可開關式受控 SMTP 寄送，預設關閉回 `403 FEATURE_DISABLED`），**未登入訪客零持久化記憶體暫存排班**（不寫入 SQLite、完整顯示月班表與 CSP 相容 `blob:` 網頁報告／瀏覽器列印 PDF，關閉分頁後清除），以及**全站安全標頭、Fail-Closed 同源防護、單一 ASGI 可信任代理、不喚醒資料庫之健康探針、去識別 JSON 日誌、前端 `ErrorBoundary` 與 `/privacy` `/terms` 靜態頁**。

## 整體架構圖

實線是現有操作或測試呼叫，虛線是待開發或待正式部署驗收的流程。

```mermaid
flowchart TB
    User["排班管理者／訪客"]
    subgraph App["現況 · 同源前後端應用（含 Google OAuth 2.0、帳號硬刪除、安全中介層與訪客暫存）"]
        UI["React SPA · 展開式帳號選單與防誤觸刪帳、ErrorBoundary、/privacy 與 /terms、設定、工作進度、歷次班表／報告、建議人數頁"]
        Ops["Ops 中介層 · TrustedProxyMiddleware、安全標頭／主站 CSP、assets 長快取、Fail-Closed 同源保護、X-Request-Id 與去識別 JSON 日誌"]
        API["FastAPI · /healthz、/readyz、/api/auth/*（含 DELETE /account）、/api/clinic-settings、/api/monthly-leaves、/api/guest/*、/api/runs、/api/reports、/api/deliveries（開關預設關閉）"]
        Cfg["config.py · 統一環境變數解析與正式啟動檢核"]
        Auth["AuthService · Google OAuth 2.0 (PKCE + 無狀態加密 oauth_txn Cookie) 與 DB Session"]
        Input["Pydantic 分離與合成契約、日曆衝突檢核與缺漏確認"]
        Runner["RunExecutor · 統一認領 SQLite 與訪客記憶體工作、中止刪帳求解與獨立驗證"]
        ReportSvc["ReportService · 凍結版報告資料與列印友善 Jinja2 HTML"]
        DelivSvc["DeliveryService · 僅開關啟用時啟動、已登入專用冪等寄送與待寄取消"]
        Worker["Spawn 子行程 · 整月十九順位最佳化與雙層動態回補"]
        Repo["Repository · SQLite 短交易（ACCOUNT／LOCAL、單一交易 13 表硬刪除與 ping）"]
        GuestRAM["EphemeralGuestStore · 分頁專屬記憶體暫存（零 SQLite 寫入、關頁／TTL 回收）"]
        DB[("SQLite v1–v4 · users、auth_sessions、clinic_settings、monthly_leaves、runs、run_results、reports、deliveries")]
        UI -->|"OAuth 登入／登出／刪帳、分離設定與排休覆寫、開始排班、回看版本與列印報告"| Ops
        Ops --> API
        API -.->|"啟動載入設定"| Cfg
        API -->|"驗證 Session Cookie 或 OAuth 握手"| Auth
        Auth --> Repo
        API -->|"保存與發起前檢核"| Input
        API -->|"已登入：讀寫唯一診所設定、按月排休、歷史版本與 13 表硬刪"| Repo
        API -->|"未登入訪客：分頁暫存排班、查詢與關頁清除"| GuestRAM
        API -->|"喚醒排程器／中止已清除訪客或已刪帳求解"| Runner
        API -->|"觸發或重試同版凍結 HTML 報告（持久化／暫存）"| ReportSvc
        API -->|"開關啟用時發起寄送或刪帳取消待寄"| DelivSvc
        Runner -->|"已登入工作認領與發布"| Repo
        Runner -->|"訪客工作認領與發布（零 SQLite 寫入）"| GuestRAM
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
    Worker --> Normal
    Worker --> Rank
    Runner --> Check
    Google["Google OAuth 2.0 授權與 UserInfo 端點"]
    Auth -->|"Authorization Code + PKCE"| Google
    SMTP["受控 SMTP 伺服器（由環境變數設定）"]
    DelivSvc -->|"交易外送出表格式 HTML 與純文字郵件"| SMTP
    subgraph Site["公開上線門檻 · 規劃（Change B / C，FUT-005 / FUT-008）"]
        Proxy["Cloudflare Proxy → VPS Caddy HTTPS 入口 → 單容器 + 託管 PG"]
    end
    User -.-> Proxy
    Proxy -.-> Ops
```

### 現有的執行與資料邊界

- **統一設定、安全中介層、無狀態 OAuth 與健康探針。** [config.py](src/scheduling/config.py) 集中解析環境變數（相容 `SCHEDULING_COOKIE_SECURE`／`COOKIE_SECURE`、`SCHEDULING_PUBLIC_ORIGIN`、`SCHEDULING_ALLOWED_ORIGINS`、`SCHEDULING_TRUSTED_PROXIES` 禁止 `*`、`SCHEDULING_TRUST_CF_HEADER`、`SCHEDULING_SESSION_SECRET` 於 HTTPS 正式環境強制提供、`SCHEDULING_EMAIL_DELIVERY_ENABLED` 預設關閉與 `SENTRY_DSN`）。[ops.py](src/scheduling/ops.py) 以純 ASGI `TrustedProxyMiddleware`（由右向左剝除受信任 CIDR，不讀動態 `X-Forwarded-Host`）搭配 `SecurityAndObservabilityMiddleware` 套用全站安全標頭、主站 CSP、`/assets/*` 一年不可變快取、帶 Cookie 寫入 Fail-Closed 同源防護（`403 ORIGIN_FORBIDDEN`）、`X-Request-Id` 白名單驗證、記錄 route template 而不含 query string 的去識別 JSON 日誌與可選脫敏 Sentry。[reporting.py](src/scheduling/reporting.py) 之 `REPORT_HTML_CSP` 補齊 `frame-ancestors 'none'; base-uri 'none'; form-action 'none'`。`GET /healthz` 與預設 `GET /readyz` 不查詢資料庫（避免喚醒休眠託管 DB），僅 `GET /readyz?deep=1` 主動執行 `SELECT 1`。
- **Google OAuth 2.0 認證、Login CSRF 修補、帳號硬刪除與跨帳號隔離。** 透過 `GET /api/auth/google/login`、`GET /api/auth/google/callback`、`GET /api/auth/me`、`POST /api/auth/logout` 與 `DELETE /api/auth/account` 管理帳號生命週期。OAuth PKCE `state`／`code_verifier`／`return_to` 改存短期 Encrypt-then-MAC `HttpOnly; SameSite=Lax` Cookie（`scheduling_oauth_txn`，移除記憶體 `_states` 並加有界重放防護），回呼一律清除 Cookie。帳號刪除於單一 `BEGIN IMMEDIATE` 交易內確認 `kind='ACCOUNT'`、先砍 `auth_sessions` 阻斷並發寫入、查出活躍 `run_id`、由子至父硬刪 13 張表（拒絕 `LOCAL`），Commit 後呼叫 `RunExecutor.cancel_runs()` 與 `DeliveryService.cancel_workspace_deliveries()` 並清除 Cookie。`runner.py` 遇 `update_run_progress` 回傳 `False` 時立即中止子行程，並以 `OrderedDict` 限制 `_cancelled_run_ids` 上限。[認證模組](src/scheduling/auth.py) · [資料表 v4](src/scheduling/schema_v4.sql) · [分離儲存測試](tests/test_split_storage.py) · [認證與刪帳測試](tests/test_auth.py) · [安全與維運測試](tests/test_ops_security.py)
- **未登入訪客零持久化記憶體暫存執行與 CSP 相容列印。** 未登入訪客由前端分頁級 `sessionStorage` 維護獨立 `X-Guest-Session-Id` 與當次草稿，透過 `POST /api/guest/runs` 提交至純記憶體 `EphemeralGuestStore`，共用同一個 `RunExecutor`、`spawn` 求解子行程、獨立驗證器與凍結 HTML 報告渲染器，對 SQLite 保持零寫入。訪客以 `fetch` + `Blob` URL 開啟網頁報告時，前端移除內聯 `<script>` 並由同源父視窗直接綁定 `#print-report-btn` 列印，兼顧主站嚴格 CSP 零錯誤。關閉分頁時前端以 `pagehide` `sendBeacon` 呼叫 `POST /api/guest/session/clear` 立即清除暫存，後端另設閒置 TTL 與上限回收。[訪客暫存儲存](src/scheduling/ephemeral.py) · [訪客暫存測試](tests/test_guest_ephemeral.py) · [瀏覽器登入、刪帳與訪客測試](tests/browser/test_browser_auth_and_split_storage.py)
- **求解、回補、報告、開關式受控寄送與重啟復原。** `RunExecutor`、`ReportService` 與 `DeliveryService` 維持父行程零 OR-Tools／Playwright 依賴、`worker.py` 零 SQLite 依賴與啟動復原語義。`SCHEDULING_EMAIL_DELIVERY_ENABLED` 預設 `"0"`：關閉時不啟動 `DeliveryService` 背景執行緒、`/api/auth/me` 回傳 `features.emailDeliveryEnabled: false`、前端隱藏整個寄送面板，且所有 3 個寄送端點優先回傳確定性 `403 FEATURE_DISABLED`。預設資料庫為 `data/scheduling.sqlite3`（可由 `SCHEDULING_DATA_DIR` 指定）。[API 入口](src/scheduling/api.py) · [背景排程器](src/scheduling/runner.py) · [報告協調服務](src/scheduling/report_service.py) · [報告資料與列印友善 HTML 渲染](src/scheduling/reporting.py) · [寄送協調服務](src/scheduling/delivery_service.py) · [郵件組裝與 SMTP 轉接](src/scheduling/mail.py) · [獨立求解子行程](src/scheduling/worker.py) · [保存交易](src/scheduling/repository.py) · [報告與寄送儲存](src/scheduling/report_store.py) · [快照序列化與獨立驗證](src/scheduling/snapshots.py) · [資料表 v1](src/scheduling/schema.sql) · [資料表 v2](src/scheduling/schema_v2.sql) · [資料表 v3](src/scheduling/schema_v3.sql)

### 規劃中的執行與資料邊界

資源優先佇列、忙線等待動畫與速率限制（Change B），以及託管 PostgreSQL 遷移、輕量 Multi-stage Dockerfile、R2 備份與公開 HTTPS 代理驗收（Change C，FUT-005 / FUT-008），保留於後續里程碑。[網站與未來開發範圍](openspec/specs/release-scope/spec.md)

## 專案目錄樹

```text
Scheduling-CPSAT/
├── AGENTS.md                專案摘要與文件索引
├── ARCHITECTURE.md          架構圖、資料流與主要目錄
├── DESIGN.md                跨模組技術需求與選型
├── PLAN.md                  開發階段與雲端里程碑
├── docs/
│   ├── clinic-profile.md         診所月排班驗收參數及填值狀態
│   ├── cloud-deployment-cost.md  雲端部署選型與各階段月成本試算
│   ├── spec-writing.md           規格撰寫與更新規則
│   └── cp-sat-handoff/           本機舊系統參考資料，Git 已忽略
├── openspec/
│   ├── config.yaml          OpenSpec 工作流程設定
│   ├── specs/               正式能力與驗收情境
│   └── changes/             變更提案與 archive/ 封存目錄
├── src/scheduling/
│   ├── api.py               HTTP API（探針、OAuth／刪帳、分離儲存、訪客暫存、工作、報告與開關式寄送）、SPA 路由（含 /privacy、/terms）
│   ├── config.py            集中環境變數解析與正式環境啟動防呆
│   ├── ops.py               純 ASGI TrustedProxyMiddleware、安全標頭／主站 CSP、Fail-Closed 同源防護、JSON 日誌與脫敏 Sentry
│   ├── auth.py              Google OAuth 2.0 (PKCE + 加密 oauth_txn Cookie)、可注入測試替身與 SQLite Session 管理
│   ├── ephemeral.py         未登入訪客純記憶體暫存工作與報告儲存（零 SQLite 寫入、TTL／關頁清除）
│   ├── runner.py            背景工作排程器：啟動復原、統一認領 SQLite／訪客工作、中止刪帳求解與獨立驗證發布（零 OR-Tools）
│   ├── report_service.py    同版報告協調服務：啟動復原與凍結快照 HTML 重試（支援 SQLite／記憶體儲存）
│   ├── reporting.py         純報告資料建構與列印友善 Jinja2 HTML 渲染（含加固 REPORT_HTML_CSP，零 OR-Tools／SQLite／FastAPI／Playwright）
│   ├── delivery_service.py  同版報告寄送協調服務：開關啟用時啟動、冪等意圖、刪帳取消待寄與交易外 SMTP 派送
│   ├── mail.py              純郵件表格組裝與受控 SMTP 轉接（零 OR-Tools／SQLite／FastAPI／Playwright）
│   ├── worker.py            獨立 spawn 求解子行程：接收序列化輸入、回報進度與快照（零 SQLite）
│   ├── contracts.py         分離（診所設定／當月排休）與完整月份設定契約驗證
│   ├── domain.py            純資料指派、計分、正常／最終快照與追蹤型別（零內部依賴）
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
│   ├── report_store.py      報告版本、凍結 HTML 快照與冪等寄送意圖儲存
│   ├── repository.py        工作空間、三層分離儲存、13 表帳號硬刪除、ping、工作、結果、報告與寄送之 SQLite 短交易入口
│   ├── schema.sql           SQLite 結構 migration v1（工作空間、設定、員工與冪等）
│   ├── schema_v2.sql        SQLite 結構 migration v2（runs 與 run_results）
│   ├── schema_v3.sql        SQLite 結構 migration v3（reports 與 deliveries）
│   └── schema_v4.sql        SQLite 結構 migration v4（ACCOUNT 工作空間、users、auth_sessions、clinic_settings、monthly_leaves 與可空 runs.configuration_id）
├── .github/
│   ├── dependabot.yml       每週 npm／uv／GitHub Actions 依賴更新
│   └── workflows/           PR 閘門與依賴稽核（ci.yml）、每週全量安全掃描（security-weekly.yml）與人力認證（staffing-certification.yml）
├── web/
│   ├── src/                 React 入口、認證與跨分頁同步（auth.tsx）、帳號選單與防誤觸刪帳（AccountMenu）、ErrorBoundary、法律頁（LegalPages）、設定、工作進度、歷次班表與報告（ScheduleView）、建議人數頁（StaffingGuide）
│   ├── index.html           Vite 頁面入口
│   ├── package.json         前端依賴與建置命令
│   └── package-lock.json    前端依賴鎖檔
├── tests/                   契約、分離儲存、OAuth CSRF／帳號硬刪、安全與維運、求解、跨規模人力認證、同版報告與開關式寄送測試
│   ├── browser/             Playwright 瀏覽器操作（含離線 FakeGoogleOAuthClient 測試伺服器）、登入／刪帳／訪客 CSP 列印、ErrorBoundary 與法律頁驗收
│   └── fixtures/            人工可核對的案例
├── validation/              獨立的環境與數值界限實驗
├── data/                    本機執行資料，Git 已忽略
├── .python-version          Python 執行版本
├── pyproject.toml           應用與測試依賴（uvicorn==0.54.0 釘版）
├── uv.lock                  Python 依賴鎖檔
└── .nvmrc                   Node.js 執行版本
```

當模組責任、執行流程、資料邊界或主要路徑變更時，在同一項變更更新對應圖線、說明與目錄樹。規劃中的流程接通後，依實際入口及驗收證據更新狀態。

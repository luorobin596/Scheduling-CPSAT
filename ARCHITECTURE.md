# 診所排班系統架構

目前可從瀏覽器操作的流程已涵蓋：頁首右上方 **Google OAuth 2.0 登入／登出**、**已登入帳號之三層分離儲存**（唯一一份覆寫式診所設定含凍結保護與「編輯設定／完成編輯」切換、進入設定頁預設下個月 `n+1` 並自動跳轉「當月排休」、每月一份覆寫式當月排休、同月多份凍結快照排班版本與受控 SMTP 寄送），以及 **未登入訪客零持久化記憶體暫存排班**（不寫入 SQLite、完整顯示月班表與網頁報告／瀏覽器列印 PDF，關閉分頁後清除）。

## 整體架構圖

實線是現有操作或測試呼叫，虛線是待開發或待正式部署驗收的流程。

```mermaid
flowchart TB
    User["排班管理者／訪客"]
    subgraph App["現況 · 同源前後端應用（含 Google OAuth 2.0、分離儲存與訪客暫存）"]
        UI["React SPA · 頁首登入／登出、設定（凍結／跳轉當月排休）、工作進度、歷次班表／報告／寄送與建議人數頁"]
        API["FastAPI · /api/auth/*、/api/clinic-settings、/api/monthly-leaves、/api/guest/*、/api/runs、/api/reports、/api/deliveries"]
        Auth["AuthService · Google OAuth 2.0 (PKCE + state) 與 HttpOnly Session Cookie"]
        Input["Pydantic 分離與合成契約、日曆衝突檢核與缺漏確認"]
        Runner["RunExecutor · 統一認領 SQLite 與訪客記憶體工作並獨立驗證"]
        ReportSvc["ReportService · 凍結版報告資料與列印友善 Jinja2 HTML"]
        DelivSvc["DeliveryService · 已登入專用冪等寄送與受控 SMTP"]
        Worker["Spawn 子行程 · 整月十九順位最佳化與雙層動態回補"]
        Repo["Repository · SQLite 短交易（ACCOUNT／LOCAL 工作空間）"]
        GuestRAM["EphemeralGuestStore · 分頁專屬記憶體暫存（零 SQLite 寫入、關頁／TTL 回收）"]
        DB[("SQLite v1–v4 · users、auth_sessions、clinic_settings、monthly_leaves、runs、run_results、reports、deliveries")]
        UI -->|"OAuth 登入／登出、分離設定與排休覆寫、開始排班、回看版本與列印報告"| API
        API -->|"驗證 Session Cookie 或 OAuth 回呼"| Auth
        Auth --> Repo
        API -->|"保存與發起前檢核"| Input
        API -->|"已登入：讀寫唯一診所設定、按月排休與歷史版本"| Repo
        API -->|"未登入訪客：分頁暫存排班、查詢與關頁清除"| GuestRAM
        API -->|"喚醒排程器／中止已清除訪客求解"| Runner
        API -->|"觸發或重試同版凍結 HTML 報告（持久化／暫存）"| ReportSvc
        API -->|"已登入明確發起同版報告寄送"| DelivSvc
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
    subgraph Site["公開上線門檻 · 規劃（FUT-005 / FUT-008）"]
        Proxy["公開 HTTPS 入口與反向代理"]
    end
    User -.-> Proxy
    Proxy -.-> API
```

### 現有的執行與資料邊界

- **Google OAuth 2.0 認證、三層分離儲存與跨帳號隔離。** 透過 `GET /api/auth/google/login`、`GET /api/auth/google/callback`、`GET /api/auth/me` 與 `POST /api/auth/logout` 完成 Authorization Code + PKCE + 單次消耗 `state` 驗證，建立 `HttpOnly; SameSite=Lax` Session Cookie（雜湊保存於 `auth_sessions`），每位 Google 使用者（`users.google_sub`）唯一對應一個 `ACCOUNT` 工作空間。已登入狀態下以 `GET`/`PUT /api/clinic-settings` 單筆覆寫診所常態設定（`clinic_settings`，每個工作空間僅 1 筆）、以 `GET`/`PUT /api/monthly-leaves` 按月單筆覆寫特殊休診與個人排休（`monthly_leaves`，每月僅 1 筆），並以 `POST /api/runs` 合成當下診所設定與當月排休、凍結完整 `input_json` 新增排班版本（`runs` 每月多筆，歷史版本不受後續覆寫影響）。前端進入 `/settings` 時預設下個月（`n+1`），已登入且已有診所設定時自動載入並凍結診所輸入框、跳轉至「當月排休」，提供「編輯設定／完成編輯」切換，並在「開始排班」時依序先儲存未完成編輯的診所設定 → 覆寫有變更的當月排休 → 發起排班。[認證模組](src/scheduling/auth.py) · [資料表 v4](src/scheduling/schema_v4.sql) · [分離儲存測試](tests/test_split_storage.py) · [認證與隔離測試](tests/test_auth.py)
- **未登入訪客零持久化記憶體暫存執行。** 未登入訪客由前端分頁級 `sessionStorage` 維護獨立 `X-Guest-Session-Id` 與當次草稿，透過 `POST /api/guest/runs` 將完整草稿提交至純記憶體 `EphemeralGuestStore`，共用同一個 `RunExecutor`、`spawn` 求解子行程、獨立驗證器與凍結 HTML 報告渲染器，對 SQLite 保持零寫入。訪客可於同分頁檢視完整月班表、以 `fetch` + `Blob` URL 開啟網頁報告並列印／另存 PDF（不開放資料庫寄送紀錄，回傳 `401 AUTH_REQUIRED`）。關閉分頁時前端以 `pagehide` `sendBeacon` 呼叫 `POST /api/guest/session/clear` 立即清除記憶體暫存（並中止進行中求解行程），後端另設閒置 TTL 與上限回收。[訪客暫存儲存](src/scheduling/ephemeral.py) · [訪客暫存測試](tests/test_guest_ephemeral.py) · [瀏覽器登入與訪客測試](tests/browser/test_browser_auth_and_split_storage.py)
- **求解、回補、報告、受控寄送與重啟復原。** `RunExecutor`、`ReportService` 與 `DeliveryService` 維持父行程零 OR-Tools／Playwright 依賴、`worker.py` 零 SQLite 依賴與啟動復原語義（殘留 `RUNNING` → `INTERRUPTED`、`BUILDING` → `PENDING`、`SENDING` → `UNKNOWN`）。受控 SMTP 寄送僅限已登入帳號工作空間使用，表格式 HTML 內文與純文字備援皆引用選定版本凍結報告。預設資料庫為 `data/scheduling.sqlite3`（可由 `SCHEDULING_DATA_DIR` 指定），OAuth 與 SMTP 參數皆由環境變數注入（`GOOGLE_CLIENT_ID`、`GOOGLE_CLIENT_SECRET`、`GOOGLE_REDIRECT_URI`、`COOKIE_SECURE`、`SMTP_*`）。[API 入口](src/scheduling/api.py) · [背景排程器](src/scheduling/runner.py) · [報告協調服務](src/scheduling/report_service.py) · [報告資料與列印友善 HTML 渲染](src/scheduling/reporting.py) · [寄送協調服務](src/scheduling/delivery_service.py) · [郵件組裝與 SMTP 轉接](src/scheduling/mail.py) · [獨立求解子行程](src/scheduling/worker.py) · [保存交易](src/scheduling/repository.py) · [報告與寄送儲存](src/scheduling/report_store.py) · [快照序列化與獨立驗證](src/scheduling/snapshots.py) · [資料表 v1](src/scheduling/schema.sql) · [資料表 v2](src/scheduling/schema_v2.sql) · [資料表 v3](src/scheduling/schema_v3.sql)

### 規劃中的執行與資料邊界

公開網域 TLS 反向代理驗收（FUT-005）、網站容器化部署（FUT-008）、跨月延續（FUT-001）、多管理者共享、員工自填排休（FUT-006）與時數達標型均保留於後續里程碑。[網站與未來開發範圍](openspec/specs/release-scope/spec.md)

## 專案目錄樹

```text
Scheduling-CPSAT/
├── AGENTS.md                專案摘要與文件索引
├── ARCHITECTURE.md          架構圖、資料流與主要目錄
├── DESIGN.md                跨模組技術需求與選型
├── PLAN.md                  五階段開發順序與交付條件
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
│   ├── api.py               HTTP API（OAuth、分離儲存、訪客暫存、工作、同版報告與受控寄送）、lifespan 復原與靜態檔入口
│   ├── auth.py              Google OAuth 2.0 (PKCE + state)、可注入測試替身與 SQLite Session 管理
│   ├── ephemeral.py         未登入訪客純記憶體暫存工作與報告儲存（零 SQLite 寫入、TTL／關頁清除）
│   ├── runner.py            背景工作排程器：啟動復原、統一認領 SQLite／訪客工作、spawn 協調與獨立驗證發布（零 OR-Tools）
│   ├── report_service.py    同版報告協調服務：啟動復原與凍結快照 HTML 重試（支援 SQLite／記憶體儲存）
│   ├── reporting.py         純報告資料建構與列印友善 Jinja2 HTML 渲染（零 OR-Tools／SQLite／FastAPI／Playwright）
│   ├── delivery_service.py  同版報告寄送協調服務：已登入專用冪等意圖、啟動復原與交易外 SMTP 派送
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
│   ├── repository.py        工作空間、三層分離儲存、工作、結果、報告與寄送之 SQLite 短交易入口
│   ├── schema.sql           SQLite 結構 migration v1（工作空間、設定、員工與冪等）
│   ├── schema_v2.sql        SQLite 結構 migration v2（runs 與 run_results）
│   ├── schema_v3.sql        SQLite 結構 migration v3（reports 與 deliveries）
│   └── schema_v4.sql        SQLite 結構 migration v4（ACCOUNT 工作空間、users、auth_sessions、clinic_settings、monthly_leaves 與可空 runs.configuration_id）
├── .github/workflows/       GitHub Actions：PR 快速閘門（ci.yml）與跨規模人力認證排程（staffing-certification.yml）
├── web/
│   ├── src/                 React 入口、認證與訪客工作階段（auth.tsx）、設定元件（凍結／跳轉當月排休）、工作進度頁（RunStatus）、歷次班表與報告／寄送頁（ScheduleView）、建議人數說明頁（StaffingGuide）
│   ├── index.html           Vite 頁面入口
│   ├── package.json         前端依賴與建置命令
│   └── package-lock.json    前端依賴鎖檔
├── tests/                   契約、分離儲存、OAuth 隔離、訪客零持久化、求解、跨規模人力認證、同版報告與受控寄送測試
│   ├── browser/             Playwright 瀏覽器操作（含離線 FakeGoogleOAuthClient 測試伺服器）、登入／訪客、建議人數頁與報告列印驗收
│   └── fixtures/            人工可核對的案例
├── validation/              獨立的環境與數值界限實驗
├── data/                    本機執行資料，Git 已忽略
├── .python-version          Python 執行版本
├── pyproject.toml           應用與測試依賴
├── uv.lock                  Python 依賴鎖檔
└── .nvmrc                   Node.js 執行版本
```

當模組責任、執行流程、資料邊界或主要路徑變更時，在同一項變更更新對應圖線、說明與目錄樹。規劃中的流程接通後，依實際入口及驗收證據更新狀態。

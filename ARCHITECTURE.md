# 診所排班系統架構

目前可從瀏覽器操作的流程是「編輯每月設定 → 檢核 → 保存與讀回」。舒適公平型求解器已有可由測試呼叫的元件。第一版要將它們串成完整月排班，再交付同一版本的班表與報告。

## 整體架構圖

實線是現有操作或測試呼叫，虛線是待整合或待開發的流程。圖中的「工作」指管理者用某一版設定發起的一次排班。

```mermaid
flowchart TB
    User["排班管理者"]
    subgraph Local["現況 · 本機應用"]
        UI["React 設定頁"]
        API["FastAPI 設定 API"]
        Input["Pydantic 契約與日曆衝突檢核"]
        Repo["Repository · LOCAL 工作空間"]
        DB[("SQLite · 設定版本與員工編號")]
        UI -->|"讀取或保存設定"| API
        API -->|"保存前檢核"| Input
        API -->|"讀取或提交已檢核設定"| Repo
        Repo --> DB
    end
    subgraph Core["現況 · 已整合的階段 1 後端排班計算"]
        Normal["月份輸入展開、個人容量、預排休與正常班可行性"]
        Rank["整月十九順位最佳化、週六配對與雙層動態回補"]
        Check["依原始設定獨立檢核正常／最終指派與指標"]
    end
    Tests["pytest · 人工案例、窮舉對照與兩階段回補驗收"]
    User --> UI
    Tests --> Normal
    Tests --> Rank
    Tests --> Check
    subgraph V1["本機第一版 · 規劃"]
        Run["建立排班工作與不可變輸入快照"]
        Month["背景月求解 · 正常班最佳化與回補"]
        Verify["獨立重算硬條件與結果指標"]
        Result[("SQLite · 工作狀態與結果版本")]
        View["歷史班表、網頁報告與 PDF"]
        Mail["管理者選擇寄送 · SMTP"]
        Run -.-> Month -.-> Verify -.-> Result
        Result -.-> View -.-> Mail
    end
    UI -.->|"發起排班"| Run
    DB -.->|"選定的設定版本"| Run
    Normal -.-> Month
    Rank -.-> Month
    Check -.-> Verify
    User -.->|"查看選定版本"| View
    subgraph Site["網站階段 · 規劃"]
        Proxy["公開 HTTPS 入口與反向代理"]
        Scope["帳號所屬診所或訪客暫存工作空間"]
        Proxy -.-> Scope
    end
    User -.-> Proxy
    Scope -.->|"同源應用依身分限定資料範圍"| API
```

### 現有的執行與資料邊界

- **設定、工作、報告與寄送讀寫。** FastAPI 提供建置後的網頁，瀏覽器從 `/settings` 操作，以 `GET /api/configuration` 讀取月份設定，以 `PUT /api/configuration` 保存。保存時展開日曆、檢查排休衝突，再由後端選定工作空間。SQLite 透過版本化 migration（v1 設定與員工編號、v2 `runs` 與 `run_results`、v3 `reports` 與 `deliveries`）在短交易內保存設定版本、不可變工作輸入、已驗證正常檢查點、原子發布的最終班表，以及同版報告資料、HTML、PDF BLOB 與冪等寄送意圖，並嚴格維持 `domain`／`storage` 零 OR-Tools 依賴邊界。預設資料庫為 `data/scheduling.sqlite3`，目錄可由 `SCHEDULING_DATA_DIR` 指定。[API 入口](src/scheduling/api.py) · [保存交易](src/scheduling/repository.py) · [報告與寄送儲存](src/scheduling/report_store.py) · [快照序列化與獨立驗證](src/scheduling/snapshots.py) · [資料表 v1](src/scheduling/schema.sql) · [資料表 v2](src/scheduling/schema_v2.sql) · [資料表 v3](src/scheduling/schema_v3.sql) · [工作版本測試](tests/test_run_versions.py) · [報告與寄送測試](tests/test_report_deliveries.py)
- **求解、回補與獨立驗證。** 階段 1 後端計算已可從純後端輸入展開完整月份與條件式虛擬週、求得合法正常班並依十九順位與週六配對最佳化，再凍結正常快照並執行雙層動態回補，最後由零 CP-SAT 依賴的獨立檢核器重算兩階段硬條件、工時、單節、週六與剩餘缺額。接下來階段 3–5 將接通前端設定與工作執行 API、歷史班表與中文 PDF 報告渲染、SMTP 寄送與診所端到端驗收。[硬條件案例](tests/test_hard_constraints.py) · [整月最佳化](tests/test_month_optimization.py) · [動態回補與兩階段驗收](tests/test_extra_shifts.py) · [有限候選對照](tests/test_solver_oracle.py) · [既有驗收證據](openspec/changes/archive/2026-11-26-migrate-scheduling-specifications/implementation-evidence.md)

### 規劃中的執行與資料邊界

第一版由應用層協調工作。求解器接收選定版本的有效輸入；驗證器從原始設定核對指派與指標。正常班及回補後的結果各自保存，報告與歷史查詢引用選定的結果版本。圖中的兩個 SQLite 節點代表同一本機資料庫在不同階段承擔的責任。背景行程與復原方式仍屬設計提案。[模組分工與工作設計](openspec/specs/scheduling-service/spec.md) · [快照與資料契約](openspec/specs/schedule-data/spec.md)

網站階段將由後端根據登入帳號或訪客工作階段決定資料歸屬，並延伸到工作、歷史班表與報告。公開入口及 HTTPS 驗收依 FUT-005，帳號、訪客及資料保存依 FUT-007。[網站開發範圍](openspec/specs/release-scope/spec.md)

## 專案目錄樹

```text
Scheduling-CPSAT/
├── AGENTS.md                專案摘要與文件索引
├── ARCHITECTURE.md          架構圖、資料流與主要目錄
├── DESIGN.md                跨模組技術需求與選型
├── PLAN.md                  五階段開發順序與交付條件
├── docs/
│   ├── clinic-profile.md    診所月排班驗收參數及填值狀態
│   ├── spec-writing.md      規格撰寫與更新規則
│   └── cp-sat-handoff/      本機舊系統參考資料，Git 已忽略
├── openspec/
│   ├── config.yaml          OpenSpec 工作流程設定
│   ├── specs/               七項正式能力與驗收情境
│   └── changes/             變更提案與 archive/ 封存目錄
├── src/scheduling/
│   ├── api.py               HTTP 與前端靜態檔入口
│   ├── contracts.py         設定資料與輸入檢核
│   ├── domain.py            純資料指派、計分、正常／最終快照與追蹤型別（零內部依賴）
│   ├── policy.py            有效政策與呈現預設
│   ├── calendar.py          月曆、固定班與排休展開
│   ├── rest.py              個人容量與預排休
│   ├── normal.py            正常班可行性模型
│   ├── solver.py            整月與有限候選的十九順位分層最佳化與週六配對
│   ├── backfill.py          正常快照凍結、雙層動態回補與正常／最終統計
│   ├── exact_ratio.py       精確比例的整數編碼
│   ├── scoring.py           週目標推導、月指標抽取與十九分量獨立評分
│   ├── validation.py        正常與回補兩階段指派之獨立硬條件與指標檢核
│   ├── snapshots.py         不可變輸入快照、兩輪快照無損序列化與純 Python 獨立驗證
│   ├── storage_common.py    儲存層共用例外、UUID 正規化與確定性 JSON 雜湊
│   ├── report_store.py      報告版本、HTML／PDF BLOB 與冪等寄送意圖儲存
│   ├── repository.py        工作空間、設定、工作、結果、報告與寄送之 SQLite 短交易入口
│   ├── schema.sql           SQLite 結構 migration v1（工作空間、設定、員工與冪等）
│   ├── schema_v2.sql        SQLite 結構 migration v2（runs 與 run_results）
│   └── schema_v3.sql        SQLite 結構 migration v3（reports 與 deliveries）
├── web/
│   ├── src/                 React 入口、設定元件與 API 存取
│   ├── index.html           Vite 頁面入口
│   ├── package.json         前端依賴與建置命令
│   └── package-lock.json    前端依賴鎖檔
├── tests/                   契約、保存交易與求解的應用測試
│   ├── browser/             瀏覽器操作驗收
│   └── fixtures/            人工可核對的案例
├── validation/              獨立的環境與數值界限實驗
├── data/                    本機執行資料，Git 已忽略
├── .python-version          Python 執行版本
├── pyproject.toml           應用與測試依賴
├── uv.lock                  Python 依賴鎖檔
└── .nvmrc                   Node.js 執行版本
```

當模組責任、執行流程、資料邊界或主要路徑變更時，在同一項變更更新對應圖線、說明與目錄樹。規劃中的流程接通後，依實際入口及驗收證據更新狀態。

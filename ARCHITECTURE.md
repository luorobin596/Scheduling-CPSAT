# 診所排班系統架構

目前可從瀏覽器操作的流程已涵蓋「編輯每月設定 → 檢核與保存 → 缺漏排休確認 → 發起背景排班工作 → 查詢進度與經驗證發布結果 → 依月份與版本回看歷次唯讀月班表 → 產生、檢視與下載同版網頁／中文 PDF 報告（含失敗重試）」。後續階段 5 將接通受控 SMTP 寄送與診所端到端驗收。

## 整體架構圖

實線是現有操作或測試呼叫，虛線是待整合或待開發的流程。圖中的「工作」指管理者用某一版設定發起的一次排班。

```mermaid
flowchart TB
    User["排班管理者"]
    subgraph Local["現況 · 本機應用（階段 1–4 已接通）"]
        UI["React 設定、工作進度與歷次月班表／報告頁（/settings、/runs/:runId、/schedules/:runId）"]
        API["FastAPI 設定、工作與報告 API（/api/configuration、/api/runs、/api/reports）"]
        Input["Pydantic 契約、日曆衝突檢核與缺漏確認"]
        Runner["RunExecutor · 啟動復原、條件認領與獨立驗證"]
        ReportSvc["ReportService · 凍結版報告資料、Jinja2 HTML 與 Chromium 中文 PDF"]
        Worker["Spawn 子行程 · 整月十九順位最佳化與雙層動態回補"]
        Repo["Repository · LOCAL 工作空間短交易"]
        DB[("SQLite · 設定、工作、檢查點、結果、報告與寄送表")]
        UI -->|"保存設定、發起與查詢工作、回看指定版本與下載報告"| API
        API -->|"保存與發起前檢核"| Input
        API -->|"讀寫設定、建立工作與讀回歷史快照／報告"| Repo
        API -->|"喚醒排程器"| Runner
        API -->|"觸發或重試同版報告渲染"| ReportSvc
        Runner -->|"條件認領與保存已驗證快照"| Repo
        Runner -->|"發布後非阻塞觸發"| ReportSvc
        Runner -->|"序列化輸入／進度佇列"| Worker
        ReportSvc -->|"依選定 resultId 讀寫凍結 HTML／PDF"| Repo
        Repo --> DB
    end
    subgraph Core["現況 · 階段 1 後端運算與獨立驗證"]
        Normal["月份輸入展開、個人容量、預排休與正常班可行性"]
        Rank["整月十九順位最佳化、週六配對與雙層動態回補"]
        Check["依原始設定獨立檢核正常／最終指派與指標"]
    end
    User --> UI
    Worker --> Normal
    Worker --> Rank
    Runner --> Check
    subgraph V1["本機第一版 · 後續交付（階段 5）"]
        Mail["管理者選擇寄送 · 受控 SMTP"]
    end
    DB -.->|"選定版本之凍結報告與 PDF"| Mail
    User -.->|"指定收件者發起寄送"| Mail
    subgraph Site["網站階段 · 規劃"]
        Proxy["公開 HTTPS 入口與反向代理"]
        Scope["帳號所屬診所或訪客暫存工作空間"]
        Proxy -.-> Scope
    end
    User -.-> Proxy
    Scope -.->|"同源應用依身分限定資料範圍"| API
```

### 現有的執行與資料邊界

- **設定、工作、歷次班表、同版報告與寄送儲存。** FastAPI 提供建置後的網頁，瀏覽器可從 `/settings` 以 `GET`/`PUT /api/configuration` 讀取與一次保存月份設定，經 `POST /api/runs`（含 `UI-REQ-015`／`API-REQ-009` 未填排休確認與 `Idempotency-Key` 重放）發起排班工作，於 `/runs/:runId` 輪詢進度，並於 `/schedules`／`/schedules/:runId` 透過工作空間限定的 `GET /api/runs` 與 `GET /api/runs/{runId}`（含不可變 `inputSnapshot` 與已發布 `solution`）回看同月歷次版本之唯讀月班表（固定雙向表頭／日期欄、預設黑字配指定職務字色、來源底色、停開、兼職缺額與完整週班型統計）。同時透過 `POST /api/runs/{runId}/report`、`GET /api/reports/{reportId}`、`GET /api/reports/{reportId}/pdf` 與 `POST /api/reports/{reportId}/retry` 提供嚴格綁定 `(resultId, templateVersion)` 的凍結網頁報告與無頭 Chromium 中文 PDF（涵蓋正常／回補／總工時、正常達成率、自願與非自願單節、週班型未達軟目標缺口、週六最終分配與剩餘缺額；失敗時從凍結快照重建且不重排）。SQLite 透過版本化 migration（v1–v3）在短交易內保存設定、工作、檢查點、最終班表、報告與寄送資料，並嚴格維持 `reporting.py` 零 OR-Tools／SQLite／FastAPI 依賴、父行程零 OR-Tools 依賴與子行程零 SQLite 依賴。預設資料庫為 `data/scheduling.sqlite3`，目錄可由 `SCHEDULING_DATA_DIR` 指定。[API 入口](src/scheduling/api.py) · [背景排程器](src/scheduling/runner.py) · [報告協調服務](src/scheduling/report_service.py) · [報告資料與 HTML／PDF 渲染](src/scheduling/reporting.py) · [獨立求解子行程](src/scheduling/worker.py) · [保存交易](src/scheduling/repository.py) · [報告與寄送儲存](src/scheduling/report_store.py) · [快照序列化與獨立驗證](src/scheduling/snapshots.py) · [資料表 v1](src/scheduling/schema.sql) · [資料表 v2](src/scheduling/schema_v2.sql) · [資料表 v3](src/scheduling/schema_v3.sql) · [工作版本測試](tests/test_run_versions.py) · [工作執行與復原測試](tests/test_execute_saved_month.py) · [歷次班表測試](tests/test_browse_version_schedules.py) · [同版報告與 PDF 測試](tests/test_render_version_reports.py) · [報告與寄送儲存測試](tests/test_report_deliveries.py)
- **求解、回補與獨立驗證。** 背景排程器 `RunExecutor` 於服務啟動時將殘留 `RUNNING` 標為 `INTERRUPTED`（保留正常檢查點且不視為已發布）並重排 `QUEUED` 工作；`ReportService` 啟動時亦將殘留 `BUILDING` 之報告產物重置為 `PENDING` 供重試。單一背景執行緒依建立時間條件認領工作，以 `multiprocessing` `spawn` 啟動純計算子行程 `worker.py`（不持有資料庫連線），由父行程接收進度與快照，並在每次保存正常檢查點與原子發布最終班表前執行零 CP-SAT 依賴的獨立驗證，發布後非阻塞觸發同版報告與 PDF 渲染。接下來階段 5 將接通受控 SMTP 寄送與診所端到端驗收。[硬條件案例](tests/test_hard_constraints.py) · [整月最佳化](tests/test_month_optimization.py) · [動態回補與兩階段驗收](tests/test_extra_shifts.py) · [有限候選對照](tests/test_solver_oracle.py) · [既有驗收證據](openspec/changes/archive/2026-11-26-migrate-scheduling-specifications/implementation-evidence.md)

### 規劃中的執行與資料邊界

階段 5 將接通管理者選擇寄送之受控 SMTP（含 `UNKNOWN` 狀態、冪等鍵與從凍結報告重試），並完成已核准診所參數之端到端驗收。[模組分工與工作設計](openspec/specs/scheduling-service/spec.md) · [快照與資料契約](openspec/specs/schedule-data/spec.md)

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
│   ├── api.py               HTTP API（設定、工作與同版報告／PDF）、lifespan 復原與前端靜態檔入口
│   ├── runner.py            背景工作排程器：啟動復原、條件認領、spawn 協調與獨立驗證發布（零 OR-Tools）
│   ├── report_service.py    同版報告協調服務：啟動復原、背景 PDF 渲染與凍結快照重試（零 OR-Tools）
│   ├── reporting.py         純報告資料建構、Jinja2 HTML 與 Chromium 中文 PDF 渲染（零 OR-Tools／SQLite／FastAPI）
│   ├── worker.py            獨立 spawn 求解子行程：接收序列化輸入、回報進度與快照（零 SQLite）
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
│   ├── src/                 React 入口、設定元件、工作進度頁（RunStatus）、歷次班表與報告頁（ScheduleView）
│   ├── index.html           Vite 頁面入口
│   ├── package.json         前端依賴與建置命令
│   └── package-lock.json    前端依賴鎖檔
├── tests/                   契約、保存交易、求解與同版報告／PDF 的應用測試
│   ├── browser/             瀏覽器操作與報告下載驗收
│   └── fixtures/            人工可核對的案例
├── validation/              獨立的環境與數值界限實驗
├── data/                    本機執行資料，Git 已忽略
├── .python-version          Python 執行版本
├── pyproject.toml           應用與測試依賴
├── uv.lock                  Python 依賴鎖檔
└── .nvmrc                   Node.js 執行版本
```

當模組責任、執行流程、資料邊界或主要路徑變更時，在同一項變更更新對應圖線、說明與目錄樹。規劃中的流程接通後，依實際入口及驗收證據更新狀態。

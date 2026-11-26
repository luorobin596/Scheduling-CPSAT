# 後端技術規格

> 本文保留首次移交的決策來源。現行需求與驗收情境見[正式規格](../../openspec/specs/scheduling-service/spec.md)。

2026-11-18。由原合併文件拆分；需求與模組分工沿用既有核准狀態，具體設計仍為集中審閱稿，尚未實作。既有需求、驗收及設計 ID 保留，不因本次拆分重新編號或改變確認狀態。

## 文件責任

本文件定義技術選擇、模組邊界、驗證流程、HTTP API、求解協調、工作狀態、復原及報告交付。欄位、快照、SQLite Schema 與保存交易以 [資料契約](data-contract.md) 為唯一主要定義，本文件引用使用。算法與前端操作維持各自規格。

## 網站目標與開發前待確認

2026-11-18 使用者明確指定：本專案未來以正式上線網站為目標。本機 HTTP＋SQLite 是目前開發階段，不代表最終產品只供本機使用；資料庫產品與部署平台仍依既有未來項目另議。

### 已確認的網站使用方式

- 未來同一網站供多間診所使用，不能採全站共用一份診所設定。
- 第一版由排班管理者統一設定與輸入；員工登入自行填排休留待後續版本。
- 訪客可一次性完成設定、排班及查看輸出；關閉網頁後重新開啟，不還原先前設定與結果。
- 註冊使用者可保存先前設定，之後沿用常態設定，每月更新個人排休及特殊休診，不必重新填寫全部設定。設定、每月排休、歷次班表及報告皆跨次登入保留。初期一個註冊帳號管理一間診所，網站可服務多間診所。
- 本機第一版先完成排班驗收，不實作註冊／登入或訪客網站流程；網站階段完成兩種模式，現在先完成資料歸屬邊界。
- 第一版排班結果唯讀，包含正職與兼職；目前不提供人工改班後的重算與保存。

### 尚待確認的網站邊界

| 項目 | 待確認內容 |
|---|---|
| 訪客生命週期細節 | 同頁重新整理的行為、關閉後後端暫存清除期限、未完成工作與寄送的處理；不能把關閉網頁等同已完成後端實體刪除 |
| 權限與個資生命週期 | 是否有多位管理者、分享範圍、保存期限、刪除／匯出與備份復原 |
| 支援規模與驗收 | 第一版支援人數／職務範圍、排隊與時間預算；120 秒仍為工程提案，尚無效能保證 |

本機版以單一 LOCAL 工作空間驗證排班，資料契約已補齊 workspaceId 邊界；網站階段再加入帳號與訪客生命週期，不把本機持久保存行為直接套用於訪客。查詢、背景工作與報告均應沿用有效資料歸屬；具體設計見資料契約的修訂邊界，隔離原則參考 [OWASP 多租戶設計](https://cheatsheetseries.owasp.org/cheatsheets/Multi_Tenant_Security_Cheat_Sheet.html)。

雲端供應商、網域、憑證／代理產品及後續資料庫產品可依 FUT-002／005 延後選定；跨月延續、時數達標型與兼職人工填班仍維持原先範圍，不因網站目標自動納入第一版。

### 本機與網站的資料範圍傳遞（設計提案）

本機由後端設定唯一 LOCAL workspaceId，前端不提供選診所或任意覆寫歸屬。應用與儲存介面明確接收該範圍；查詢、寫入、run 輸入快照、排隊工作及報告沿用同一範圍。算法只接本次有效輸入，不查詢其他診所資料。

網站階段由後端驗證登入狀態後解析該帳號唯一診所的工作空間；訪客由後端建立獨立暫存範圍。資源 ID 或前端傳入 workspaceId 都不能單獨作為授權憑據。帳號、訪客辨識與失效清理的實作留在網站階段，對應 [FUT-007](../future-development.md#fut-007-網站帳號訪客與資料保存)。資料結構與複合外鍵見 [資料契約 D-DATA-03](data-contract.md#d-data-03-工作空間與階段邊界)。

## 呼叫流程

前端輸入 → 後端驗證並形成設定快照 → 依模式選擇排班算法 → 獨立驗證 → 回傳班表與報告。

舒適公平型運算依 [comfort-solver.md](comfort-solver.md)，時數達標型運算依 [hours-target-solver.md](hours-target-solver.md)。介面依 frontend.md，診所填值與驗收依 clinic-profile.md。使用穩定 ID 引用人員、職務與班別，保存原始意願及設定版本。

## 檢核

檢查 ID 與引用、時間、期間、開班範圍、員工資格及人數一致性。保留固定與休假衝突的人員、日期、班別及規則來源。

本人指定班由原始排休推導：部分排休選中的班為不可排，當日其他開放班別為指定上班；全天休沒有指定班，未設定日期不推導指定班。後端驗證推導結果與當日開班、資格及可用性一致，保留原始排休來源。

推導的本人指定班超出常態可用時段時，回傳員工、日期、班別的輸入衝突供修改，通過檢核後才進入求解。職務固定另依代班／停開政策處理。

未填當月意願時，先回傳未填人員與月份供前端確認；收到使用者本次確認後，依員工常態可用時段，按沒有額外個人排休計算並套用預排休與回補。內部保留提交狀態與本次確認紀錄，報告無須特別註明未填資料。容量及指標依實際採用的設定正常計算。

職務固定班與本人指定上班使用可區分的來源。職務固定人員可出勤時保留原指派；休假時依代班政策選具同職務資格、可出勤且符合每日限制的正職，多位候選交由完整公平性順位選擇。允許代班卻無合法候選，且仍為必要職務時，回報硬條件無法滿足並指出職務、日期、班別與原固定人員。

固定人員無法出勤且不允許代班時，產生職務停開狀態，取消對應職務、日期、時段的有效人力需求。資料保存原固定人員、職務、日期、影響時段及停開原因，供前端顯示淺紅底 OFF／「-」。

職務停開與全院休診分別記錄。保留原設定與本次停開形成的有效開班／需求，便於求解、缺額計算及驗證使用一致依據。共用模式下，取消停開職務的要求，共同總人數需求維持原值，名額可由符合其他開放職務資格的人員承接。

共用模式驗收例：總需求三人、其中兒童至少一人，兒童因固定人員不能出勤且不允許代班而停開後，共同總需求仍為三人，可安排三位合法骨科人員，這些人不需要兒童資格。各開放職務的人數上限及員工限制仍須滿足。

共用需求的總人數按同時段不同員工計算，各職務員工計入此總數；同一人當時只執行一個職務，同時滿足共同總人數及各職務最低需求。

## Requirements 後端操作

### API-REQ-005 指定版本報告寄送（已核准）

當後端收到使用者對指定版本及收件信箱的寄送請求時，應使用該版本的報告產生表格郵件內文與 PDF 附件，並記錄寄送結果。

驗收 API-AC-005：寄信前後所引用的版本與 PDF 資料一致，成功與失敗均可辨識。具體郵件服務、失敗重試及重複點擊依 D-API-07–10 集中審閱設計。

### API-REQ-007 輸入檢核（已確認範圍）

當後端收到設定或排班請求時，應驗證 ID 引用、日期時段、開班範圍、員工資格、可用性及人數一致性，回傳可定位的輸入問題。

驗收 API-AC-007：錯誤對應人員、日期、班別或欄位，未通過驗證不產生成功班表。

### API-REQ-009 缺漏確認資料（已確認範圍）

當意願未填且使用者確認繼續時，後端應保留未提交狀態及本次確認，按無額外個人排休提供運算輸入。

驗收 API-AC-009：未確認時可回傳待確認名單，確認後可正常求解且報告不加缺漏註記。

### API-REQ-012 交付與求解狀態（已確認範圍）

當產生班表與報告時，後端應分別記錄求解、報告、PDF 與寄送狀態，所有交付應引用指定版本及同次快照。

驗收 API-AC-012：未證明最優的合法結果可交付，寄送失敗不改寫求解成功狀態。

## 設計與驗收

非同步執行、HTTP、報告產物重建與寄送見本文件 Design；時數單位、SQLite Schema 與設定資料見資料契約，草稿互動見前端 D-UI-01。這些具體技術設計本次集中送審。常態不可排維持固定限制，當月排休不得擴大可用範圍。

以診所參數轉為輸入，確認可由前端提交、後端完整取得與驗證、交付求解核心，最後回傳足以依診所規則獨立驗收的結果。

## 資料流程驗收案例

1. 依 clinic-profile.md 的實際診所參數填寫前端，核對送出資料與本契約一致。
2. 後端取得本次輸入、驗證並交由選定算法運算。
3. 依算法規格檢查硬條件、班型目標與公平性，並依診所參數核對需求與缺額。
4. 核對回傳的正常與最終結果、來源、工時及報告資料一致，前端依 frontend.md 呈現。

排休推導驗收：休 AB 得指定 C、休 A 得指定 BC；未設定日期不生成指定 ABC。未填當月資料時先確認，確認後按無額外個人排休計算並正常套用預排休與回補，報告不另加缺漏註記。

## Design 模組相依（已核准）

以下第一版模組責任與相依方向已獲使用者核准。具體技術與資料設計另標示狀態。

| 模組 ID | 責任 | 相依 | 主要規格 |
|---|---|---|---|
| domain | 設定、原始意願、指派與結果的資料定義 | 無 | data-contract.md |
| comfort-solver | 正常排班、十九順位、預排休與回補 | domain | comfort-solver.md |
| result-validation | 依原始設定獨立重算硬條件與結果指標 | domain | comfort-solver.md |
| storage | 本機 SQLite、完整設定保存及版本快照 | domain | data-contract.md |
| reporting | 已驗證快照的報告資料、網頁報告、PDF 及選擇寄送 | domain | 本文件、data-contract.md、frontend.md |
| application | 驗證請求、協調求解與驗證、保存及查詢結果、發出報告請求 | 上述模組 | 本文件 |
| frontend | 設定流程、一鍵保存、執行與結果查看、下載及寄送操作 | application | frontend.md |

相依方向為 domain → 運算／驗證／儲存／報告 → application → frontend。

端到端執行流程為完整設定一鍵保存 → 建立不可變輸入快照 → 排班及獨立驗證 → 保存新版本 → 產生所選版本報告 → 查看、下載或由使用者選擇寄送。

按已核准模組與功能切片展開 [實作計畫](../../tasks/plan.md) 與 [TDD 任務](../../tasks/todo.md)。每個任務回連需求 ID，先列預期失敗測試及成功條件，再採 RED → GREEN → REFACTOR 實作。

### 設計階段需處理的事項

- 分層目標的時間預算、可行解保留與比例計算精度。
- 制度容量與實際計薪工時分別建模，採已核准的一日八小時、半日四小時扣除。
- 常態不可排固定限制與當月排休的交集驗證，不提供日期可用性例外。
- SQLite Schema、保存交易、版本查詢、寄送重試及防止重複提交。
- 第一版前端框架、HTTP 介面及長時間求解的執行方式。

上述模組分工已核准，以下具體設計仍待審閱。

## Design 執行與交付（集中審閱稿）

### D-API-01 技術與執行環境

- Python＋OR-Tools CP-SAT 負責運算，FastAPI＋Pydantic 負責 HTTP 與邊界資料驗證。
- React＋TypeScript＋Vite 負責網頁，正式本機執行由 API 提供建置後靜態頁面。
- 使用 Python sqlite3 與本機 SQLite；完整版本快照及狀態由此保存。
- pytest 驗證 Python，pytest-playwright 驗證瀏覽器，Chromium 從同版報告 HTML 產生 PDF。
- Jinja2 以自動跳脫產生表格報告，Python email／smtplib 處理指定信箱的郵件與 PDF 附件。
- 開發與環境管理依使用者提供的 uv／nvm／npm 方案。使用者其後授權先驗證：Python 3.12.14、OR-Tools 9.15.6755 等已在專案 .venv 執行基礎測試，依賴鎖於 validation/uv.lock；詳見驗證報告。正式應用設定及 Node 版本仍待實測，不沿用主機預設值。

驗證結果與適用限制見 [開發前驗證報告](../../validation/README.md)。

#### 專案版本與環境管理（方案整理）

| 項目 | 管理方式 | 專案記錄 |
|---|---|---|
| Python runtime | uv 選用及管理，保留電腦既有 Python | 根目錄 .python-version；pyproject.toml 的 requires-python 與實測版本相容 |
| Python 套件／虛擬環境 | uv＋專案 .venv，隔離 OR-Tools、FastAPI、Pydantic 與測試依賴 | pyproject.toml、uv.lock；.venv 不納入 Git |
| Node.js | nvm 選用專案版本 | 根目錄 .nvmrc；不以主機 node 版本代替專案版本 |
| 前端套件 | npm 管理 React、Vite、TypeScript | web/package.json、web/package-lock.json；web/node_modules 不納入 Git |
| SQLite | 本機第一版保存設定、排班及報告 | 資料位置依資料契約，不納入程式版本庫 |
| Docker | 本機完整流程跑通後導入 | 延後至 FUT-008，不在目前建立 Dockerfile 或映像 |

Python 確切版本須先驗證 OR-Tools wheel、API 與測試依賴可用，再寫入 .python-version 及相容的 requires-python。Node 亦依前端依賴驗證後記錄 .nvmrc；套件與工具的實測版本一併記錄環境證據。uv 管 Python，不混用主機 pip 修改專案環境；nvm 管 Node，npm 管前端依賴，兩者責任分開。

依賴初建／有意更新時產生或更新鎖檔；重建既有環境時使用 uv sync --locked 與 npm ci。uv run 是統一 Python 入口；驗收與日常規劃命令採 uv run --locked，避免執行時默默改鎖檔。npm ci 必須已有與 package.json 一致的鎖檔，不能作為無鎖檔的初建步驟。驗證專案已實際執行 uv sync／run 並保存證據；正式應用及 npm 操作仍待建立與驗收。[uv 鎖定與同步](https://docs.astral.sh/uv/concepts/projects/sync/)、[nvm 的 .nvmrc](https://github.com/nvm-sh/nvm#nvmrc)、[npm ci](https://docs.npmjs.com/cli/v11/commands/npm-ci/)

預計納入 Git：.python-version、pyproject.toml、uv.lock、.nvmrc、web/package.json、web/package-lock.json；排除 .venv/、web/node_modules/、本機資料庫及機密環境檔。正式工具鏈及前端建置已依 T01、T01N、T01B 驗收，證據見 tasks/todo.md。

Docker 後續沿用 uv.lock 及 package-lock.json，在映像內依目標平台重建依賴，不複製主機的 .venv 或 node_modules；資料庫使用獨立持久儲存，機密由執行環境提供，詳見 [FUT-008](../future-development.md#fut-008-docker-網站測試與部署環境)。


本機開發與第一版本機執行先使用 HTTP。本機 API 綁定 127.0.0.1，正式網頁與 API 同源。開發時僅允許 Vite 本機來源。網站營運模式、帳號角色及資料歸屬須依前述待確認項目先定邊界；完整上線功能與部署驗收依後續規劃落實，本機版本不直接視為可公開部署。

HTTPS 採公開入口反向代理終止 TLS、應用服務置於內部的部署方向；實作與 HTTPS 測試列為未來項目，且為對外上線前必要條件。架構、範圍及驗收唯一追蹤於 [FUT-005](../future-development.md#fut-005-https-部署與上線前驗收)，不代表目前已部署或通過測試。

來源支持工具能力；組合與版本策略屬本專案設計。[FastAPI](https://fastapi.tiangolo.com/async/)、[Vite](https://vite.dev/guide/)、[Playwright PDF](https://playwright.dev/python/docs/api/class-page#page-pdf)

### D-API-07 重試與寄送協調

保存交易及版本競爭見 [資料契約 D-DATA-01](data-contract.md#d-data-01-保存交易與版本競爭)。

1. 報告／PDF 生成與外部 SMTP 呼叫在交易外執行，再以短交易更新狀態，不能長期鎖住 SQLite。
2. 所有變更請求帶 Idempotency-Key。同一操作重試保留同一 key，不同意圖用新 key。workspaceId＋operation＋key 以唯一約束與資源建立同交易認領。同 key 同內容回放原資源／回應；同 key 不同內容回 409；初版不自動過期 key。
3. 郵件先記錄 QUEUED，送出前切 SENDING。SMTP 成功後切 SENT；可確定未送出的錯誤切 FAILED；發送後結果不明或 SENDING 時程式中斷切 UNKNOWN。不自動重送 UNKNOWN，使用者明確再次寄送才建立新意圖。

### D-API-08 HTTP 契約

所有 API 使用 /api 前綴。JSON 成功回應為 {data:...}；錯誤為 {error:{code,message,details:[{path,staffId,date,shiftId,ruleId,message}]}}，不適用定位欄位可省略。binary／HTML 端點依媒體型別回傳。

| 動作 | 方法與路徑 | 輸入 | 成功輸出 |
|---|---|---|---|
| 讀設定 | GET /api/configuration?month=YYYY-MM | month | 200 configurationId、configuration、effectivePolicy；無保存版本時 configurationId=null 及空草稿範本 |
| 儲存 | PUT /api/configuration | baseConfigurationId、configuration；Idempotency-Key | 200 configurationId、完整正規化設定、員工正式編號及有效預設 |
| 建立排班 | POST /api/runs | configurationId、acceptMissingRequests、confirmedMissingStaffIds；Idempotency-Key | 202 runId、jobState、statusUrl |
| 月版本列表 | GET /api/runs?month=...&page=1&pageSize=20 | pageSize 1–100 | 200 items、page、pageSize、total |
| 進度與結果 | GET /api/runs/{runId} | runId | 200 RunView，含報告連結及結果可用狀態 |
| 網頁報告 | GET /api/reports/{reportId} | reportId | 200 text/html；生成中以 JSON 狀態回 202；失敗 409 REPORT_NOT_READY |
| PDF | GET /api/reports/{reportId}/pdf | reportId | 200 application/pdf＋下載檔名；生成中 202；失敗 409 REPORT_NOT_READY |
| 寄送 | POST /api/reports/{reportId}/deliveries | recipient；Idempotency-Key | 202 deliveryId、state、statusUrl |
| 寄送狀態 | GET /api/deliveries/{deliveryId} | deliveryId | 200 reportId、recipient、state、error（如有） |

無此資源回 404；不合法資料或不支援日曆政策回 422；未填資料需確認回 409 MISSING_REQUESTS_CONFIRMATION_REQUIRED（不建立 run）；HOURS_TARGET 回 422 MODE_NOT_AVAILABLE。第一版遇 FUT-003 不支援的固定休診安排時清楚提示不支援，不自行套用最低取零。內部錯誤回 500 INTERNAL_ERROR，SQLite 暫時忙碌回 503 DATABASE_BUSY，可用同 key 重試。

回應欄位 RunView 與 objective 型別見 [資料契約 D-DATA-02](data-contract.md#d-data-02-執行結果資料)。

### D-API-09 執行狀態與復原

jobState：QUEUED → RUNNING → COMPLETED；執行失敗為 FAILED，程式中斷為 INTERRUPTED。COMPLETED 表示本次計算已結束，需另看 outcome，不等於排班成功。

outcome：SOLVED、NO_SOLUTION_FOUND、INFEASIBLE、INVALID_INPUT、MODEL_ERROR、INTERNAL_ERROR。solverInfo 另保留官方求解狀態及各階段證明資訊。NORMAL、EXTRA、VERIFYING、REPORTING 是 phase，百分比不以十九層直接假造整體完成比例。

第一版本機只使用一個應用實例及一個排班工作行程，run 在本機佇列依建立時間處理。使用 multiprocessing spawn，工作行程接收序列化快照與進度佇列，資料庫更新由父應用負責。依 Python 行程介面設計，不傳入共享 SQLite 連線。[Python 行程執行](https://docs.python.org/3/library/concurrent.futures.html)

啟動時將前次 RUNNING run 標 INTERRUPTED；QUEUED 可重新排入，同一 run 以狀態條件更新認領，不能重複執行。若保留正常檢查點，標示尚未完成，不聲稱已有完整回補結果。使用者重排建立新 run。主程式仍存活但 worker 異常時記錄失敗，保留已存檢查點。

報告狀態與 run 分開：data／html／pdf 各為 PENDING、BUILDING、READY、FAILED。重啟後可從固定資料重試內部 HTML／PDF 生成，不重跑 solver，不自動重寄郵件。

### D-API-10 報告與環境設定

報告資料使用 result_id 與 normal／final 快照。初版 templateVersion=report-1，同一結果與範本版本產物唯一。HTML 報告與 email 內文由同一資料模型渲染；PDF 使用列印 CSS、背景色及本機中文字型。PDF 存 SQLite BLOB，保留對應 reportId，避免資料庫與外部檔案分開提交造成版本不一致。

.env 或本機程序環境提供 SCHEDULING_DATA_DIR、SMTP_HOST、SMTP_PORT、SMTP_USER、SMTP_PASSWORD、SMTP_FROM、SMTP_SECURITY。SMTP 密碼不進排班設定 JSON、SQLite 快照或日誌。未配置 SMTP 時查看與 PDF 仍可使用，寄送請求回 409 MAIL_NOT_CONFIGURED。每次收件信箱由結果頁提供。

收件人輸入採單一信箱欄位，允許重複由使用者發起新的寄送意圖。對同一報告可保存多筆寄送紀錄。初版不增加自動寄送排程。

### D-API-11 設計驗收與追溯

| 設計 | 需求 | 主要任務／失敗案例 |
|---|---|---|
| D-API-01 | 已核准模組分工 | T01、T01N、T01B；依賴版本不一致 |
| 檢核流程、D-API-07–09 | API-REQ-007、009、012 | T04、10、18、23；確認錯版本、工作重複、時限被當無解 |
| D-API-07、10 | API-REQ-005、012、UI-REQ-006、018 | T20–22；HTML／PDF 版本不同、未知結果重寄 |

資料型別、Schema 與保存交易的追溯見 [資料契約](data-contract.md#資料驗收與追溯)。實際診所名單、固定班模板及 SMTP 連線資料尚未由代理填入假值；任務完成狀態與測試證據以 [todo.md](../../tasks/todo.md) 為準。

# 後端與資料契約設計附件

Python、OR-Tools CP-SAT、本機 SQLite 及七個模組的責任已核准。以下保留 D-API-01 至 D-API-11、D-DATA-01 至 D-DATA-03 的工程提案與驗收方法。設定 API、部分資料表及測試已有實作；採用某項工具或通過局部測試，不會改變原設計的審閱狀態。

## D-API-01．執行邊界與環境

| 已核准模組 | 接受的輸入與交付 |
|---|---|
| domain | 定義設定、原始意願、指派與結果，無其他模組依賴。 |
| comfort-solver | 就 domain 輸入計算正常班、十九順位及回補，求解時不讀取資料庫。 |
| result-validation | 只依 domain 與原輸入獨立重算硬條件、指派來源與指標。 |
| storage | 依 domain 保存設定與歷次快照，限定工作空間。 |
| reporting | 依 domain 的已驗證資料建立 HTML、PDF 與使用者指定的郵件。 |
| application | 協調請求檢核、保存、選擇算法、獨立驗證、查詢及產物生成。 |
| frontend | 透過 application 操作設定、工作、結果與交付。 |

本機工程方案以 FastAPI／Pydantic 處理同源 HTTP 與驗證，綁定 127.0.0.1，僅開發時允許 Vite 本機來源。React＋TypeScript 的建置結果由 API 提供，sqlite3 處理本機交易。以 pytest 核對契約與運算，以 pytest-playwright 驗收瀏覽器。報告方案以 Jinja2 自動跳脫 HTML、Chromium 產 PDF，Python email／smtplib 發信。公開 HTTPS 依 FUT-005 在上線前驗收。

Python 與套件以 uv、.python-version、pyproject.toml、uv.lock 及專案 .venv 管理，避免變動主機 Python；Node.js 讀 .nvmrc 並用 nvm 切換，npm 使用 web/package.json、web/package-lock.json。先驗 runtime 與套件相容性再鎖版。初建或刻意更新時產生鎖檔，重建使用 `uv sync --locked`、`uv run --locked`、`npm ci`。鎖檔及 runtime 宣告進版控，排除虛擬環境、node_modules、本機資料庫及機密。validation 為獨立實驗，留有 Python 3.12.14、OR-Tools 9.15.6755 的證據；正式工具鏈與網頁入口的紀錄見 T01／T01N／T01B。Docker 依 FUT-008 延後。

## D-API-02．跨層傳值

| 值 | 傳輸與判讀 |
|---|---|
| 串接與版本 | JSON 用 camelCase，列舉狀態用 UPPER_SNAKE，Python 內部用 snake_case。schemaVersion 起始為 1；policyVersion、模型版本、報告範本版本分別辨認。 |
| 引用 | UUID 字串連接班別、職務、人員及資源。草稿先以 staffId 引用新員工，employeeNumber 留 null；後端在保存交易中配置不可重用的正整數編號。跨版本認人依 staffId。 |
| 日期與時間 | 年月 YYYY-MM、日期 YYYY-MM-DD、時刻 HH:MM；星期 0 為週日、6 為週六，介面顯示與語言內建值需轉換。時段為同日的半開區間，endTime 晚於 startTime，相接不重疊。 |
| 數值 | paidMinutes 是獨立的非負整數；以小時輸入須能精確還原整分鐘。達成率保留分子與分母，僅顯示百分比時取近似；不適用以 null 與原因表達。 |
| 來源 | 本人的原始意願及其推導指定、固定職務、代班、一般正常班、系統預排休、回補各有識別與引用，使資料跨層後仍可回查。 |

## D-API-03．完整設定的欄位與前端來源

以下 `configuration` 隨一次保存提交，Pydantic／OpenAPI 與前端型別應能交叉核對。設定解析不依職務中文名稱猜測規則。

| 欄位群組 | 設定頁提交內容與後端驗證 |
|---|---|
| schemaVersion | 整數版號，第一版接受 1，其餘回 422。 |
| calendar | timezone、closedWeekdays 整數陣列、weeklyOpen 的 weekday 與 shiftIds。固定休息日可空，每週重複營業並依當月特殊休診關閉對應日期。 |
| shifts[] | shiftId、name、startTime、endTime、paidMinutes。ID 唯一、同日且所有引用存在。 |
| roles[] | roleId、name、weeklyOpen。至少設一個，職務開班為營業班別子集。 |
| coverage | countingMode、slots[]、dailyDistinctMinimums[]。INDEPENDENT 的每格以 weekday、shiftId、roleId 定位，填 targetCount、minimumFullTime、maximumCount。SHARED 以 weekday、shiftId 定位，填共同 targetCount、minimumFullTime、maximumCount，roleRequirements 按 roleId 提供 minimumCount、maximumCount。單日不同員工下限列 weekday、roleId、minimumCount。所有人數為非負整數，下限不高於上限，總需求與上限一致性須檢核。目標可有缺額；正職與開班最低人數仍須滿足。 |
| staff[] | staffId、employeeNumber、name、employmentType（FT／PT）、roleIds 及 availableWeekly。常態資格與可用時段限定後續日期指派。 |
| fixedAssignments[] | templateId、weekday、shiftId、roleId、staffId、allowSubstitution。引用合格員工與已開放職務班別；只接受週模板，不接受指定日期的例外固定班。 |
| period | month 及 closedDates[]，保存選定月份與額外特殊休診。 |
| requests[] | 依 staffId 保存 submissionState 與 days[]；每項日期包含 date、FULL_OFF／PARTIAL_OFF 與 offShiftIds。保存原選項，後端推導指定上班；未填與已提交無額外排休有別。 |
| mode | 對外辨識 COMFORT、HOURS_TARGET，第一版保存與執行限 COMFORT。hoursTargetPolicy 欄位與設定位置待該算法定案。 |
| comfortPolicy | applicableWeekdays、acTarget、otherLateTarget、earlyTarget 與 patternMapping。可辨識晚／早／組合／其餘日班型；總晚班只將 AC 加入一次，之後交由算法按可排機會調整。 |
| roleBindings | extraRoleIds 為可回補職務集合，specialPairRoleId 為週六同分配對職務，以該份設定的職務 ID 綁定。 |
| presentation | roleTextColors 與來源色映射，連同此次呈現預設保存。第一版沿用來源預設與診所職務色，不提供自訂色彩編輯。 |
| effectivePolicy | 後端依 policyVersion 與綁定組成 dailyRules（每日班數、工作日及容量）、systemRestPolicy（月休假基準、固定休診與預排休）、extraPolicy（資格、日期、職務、順序）、specialDayPolicy（特殊日需求及最末配對）。週目標由輸入合併，客戶端改寫固定預設回 422。十九順位採已核准順序，是否開放使用者編輯仍待另議。 |

報告交付的 reportDelivery 涵蓋報告版本、網頁、PDF 及本次收件信箱與寄送意圖，在結果頁另行操作。

## D-API-04．從原始設定建立執行輸入

`configuration` 保存填寫內容。以已保存的 configurationId、當月實際未填名單確認執行；acceptMissingRequests 為 true 時比對 confirmedMissingStaffIds，名單已變回 409。執行的 inputSnapshot 固定月份、來源設定、schema／policy／model 版本、有效政策、缺漏確認與求解設定。建立後的設定編輯對這次輸入無影響。

在執行的 normalization／attempt 資料保留展開日曆、哪些日期為補齊、固定班、原始意願、停開與已選預排休。停開記錄要能還原原人、原因與有效開班／需求，全院休診另外表示。求解、驗證及報告共用此次快照；共用模式的職務停開不會降低時段共同總需求。

## D-API-05、D-API-06．SQLite 身分、資料表與查詢

設定版本內的完整 JSON 是當時職務、員工屬性、週模板與排休的依據；內嵌引用在領域層檢核。staff_registry 僅登記穩定身分與員工編號。每一設定可建立多個 run，每個 run 最多一個結果，每個結果按範本版本保存報告，每份報告可對應多個寄送意圖。輸入與報告統計的複本記錄來源、版本與內容雜湊；失敗的同版產物可重試，範本變更另存版本，初版無獨立重產報告操作。

預設位置為 data/scheduling.sqlite3，可透過啟動設定改目錄。下表採 SQLite 欄位名稱。未附型別者為 TEXT，括號標 INTEGER、BLOB 或可為 NULL；其他欄位均為 NOT NULL。

| 資料表 | 欄位 | 識別與約束 |
|---|---|---|
| workspaces | id, kind, created_at | id 主鍵；首版 kind=LOCAL。 |
| staff_registry | staff_id, workspace_id, employee_number (INTEGER), created_at | staff_id 主鍵；同範圍內 staff_id 與正整數 employee_number 各唯一。 |
| configuration_versions | id, workspace_id, month, schema_version (INTEGER), policy_version, content_json, content_hash, created_at | id 主鍵；範圍內 id 唯一，(workspace_id, month, id) 也唯一。 |
| configuration_heads | workspace_id, month, configuration_id | 以工作空間與月份為複合主鍵，指向同範圍同月份的版本。 |
| runs | id, workspace_id, configuration_id, month, mode, input_json, input_hash, seed (INTEGER), budget_ms (INTEGER), job_state, outcome (NULL), progress_json, created_at, started_at (NULL), finished_at (NULL), error_json (NULL) | id 主鍵；引用同範圍同月版本；mode=COMFORT，budget_ms > 0。 |
| run_results | id, workspace_id, run_id, normal_json, final_json (NULL), validation_json, normal_hash, final_hash (NULL), created_at, finalized_at (NULL) | id 主鍵；run_id 唯一；經驗證發布後固定結果。 |
| reports | id, workspace_id, result_id, template_version, data_json, html (NULL), pdf_bytes (BLOB, NULL), data_state, html_state, pdf_state, error_json (NULL), created_at | id 主鍵；(result_id, template_version) 唯一；HTML／PDF 各自有狀態。 |
| deliveries | id, workspace_id, report_id, recipient, state, error_json (NULL), created_at, sent_at (NULL) | id 主鍵；每筆對應一份 report 與一次寄送意圖。 |
| idempotency_requests | workspace_id, operation, request_key, request_hash, response_status (INTEGER), response_json, created_at | 前三欄為複合主鍵，與資源同筆提交。 |
| schema_migrations | version (INTEGER), applied_at | 遷移版號主鍵，記錄執行時間。 |

每個 workspace_id 外鍵指向 workspaces 並限制刪除，資源表具 (workspace_id, id) 唯一性。configuration_heads 與 runs 都以 (workspace_id, month, configuration_id) 連回相符版本；結果、報告與寄送再由 (workspace_id, run_id／result_id／report_id) 串接。JSON 欄位用 json_valid 檢查，可空欄位可用 NULL，領域層另查內嵌引用。工作、結果分類與產物狀態由 CHECK 限制。時間戳採 UTC ISO 8601，日曆日期與月份依設定時區解析。

就查詢建立五組索引：configuration_versions(workspace_id, month, created_at, id)、runs(workspace_id, month, created_at, id)、runs(job_state, created_at)、reports(workspace_id, result_id, created_at)、deliveries(workspace_id, report_id, created_at)。UNIQUE 已建立的索引沿用。連線逐一開啟 foreign_keys=ON，本機方案採 WAL、busy_timeout=5000；啟動時驗證 FK 與 JSON 支援。連線限定於建立它的行程，求解器不持有連線。

## D-DATA-01．保存與發布的交易邊界

1. 設定先在交易外完成完整驗證。BEGIN IMMEDIATE 後限定 workspaceId 與月份，比對 baseConfigurationId（初建為 null）；舊版衝突回 409 CONFIGURATION_CONFLICT，讓使用者保留草稿。員工配號、設定版本、月份頭指標及重試回應一併提交；任一寫入失敗全部回滾。
2. 建立 run 讀取指定版本，比對月份、模式與缺漏確認後，原子保存工作及不可變 inputSnapshot。範圍、操作與冪等鍵識別本次建立意圖。
3. 獨立驗證第一輪後保存 normal_json 檢查點。回補完成或到時後，將已驗證的 final_json 及工作完成狀態同筆發布。報告生成與 SMTP I/O 都在交易外，短交易僅更新結果與狀態。

## D-DATA-02．工作檢視與報告資料

RunView 的身分欄位為 runId、configurationId、month；執行欄位為 jobState、outcome、phase、elapsedMs、attemptNumber、objectiveStage、provenPrefixLength、stopReason、solverInfo。hasNormalCheckpoint 與 hasFinalSolution 分別說明兩種產物；solution 無可用內容時回 null，另以 report 提供交付狀態及連結。中斷時保留的正常檢查點可用於診斷，只有經驗證且已發布的最終結果可當班表。

輸出應能從 identity 追溯請求、輸入、模型與結果；從 solver 查官方求解狀態與證明；從 assignments、systemRestDays 查指派、休量與來源；從 normalSolution／finalSolution 對照兩輪。coverageGaps 依日期、班別、職務提供需求、實排、剩餘兼職缺額；metrics 包含容量、正常／回補／總工時、達成率、單節與週目標；diagnostics 可定位人員、日期、規則、原因與差額。report 沿用選定版本、結構化資料與統計口徑，區分網頁、PDF 及可選寄送。

objectives 逐項提供 name、numerator、denominator、isProvenOptimal；分子分母傳十進位整數字串，分鐘與計數限於前端安全整數。前端以名稱辨識分量，順序由 policyVersion 定義，正式數值來自正常快照。

## D-DATA-03．資料歸屬與隔離案例

後端為本機操作選定唯一 LOCAL workspaceId；應用、儲存、佇列、工作快照及報告一路攜帶，前端不能覆寫。測試以兩個人工範圍保存相同月份、員工數字編號及冪等 key，應可各自完成；跨範圍的查詢、外鍵、背景發布與報告存取均須拒絕。這個隔離案例用於後端，本機畫面只操作一個範圍。

網站階段依 FUT-007 將通過驗證的帳號對應單一診所、訪客對應獨立暫存範圍。資源 ID 單獨不足以授權。註冊者跨次登入沿用設定、月排休、歷史及報告；訪客關頁再開不可還原，刷新語義、清理期限、排隊工作與寄送處置待議。多管理者、分享、資料保留及匯出刪除、備份復原、診所切換／移轉均留待網站討論；首版人數、職務規模、效能承諾與排隊上限也待確認。

## D-API-07、D-API-08．請求、重試與資源定位

下表是接口設計稿。所有寫入請求用 Idempotency-Key。以工作空間、操作、key 原子認領請求及其資源，同一內容重播原狀態與回應，換內容回 409；首版 key 不自動過期。新意圖另取 key，例如確認缺漏名單後建立工作。JSON 成功包在 data；失敗提供 error.code、message、details，明細依適用情形帶 path、staffId、date、shiftId、ruleId 與 message。

| 用途 | 方法及路徑 | 輸入、回應與邊界 |
|---|---|---|
| 開啟設定 | GET /api/configuration?month=YYYY-MM | 200 回 configurationId、configuration、effectivePolicy。月份從未保存時回空草稿、null ID。 |
| 保存所有設定 | PUT /api/configuration | baseConfigurationId 與 configuration；200 回新 ID、正規化後整份設定、正式員工編號及有效預設。 |
| 啟動工作 | POST /api/runs | configurationId、acceptMissingRequests、confirmedMissingStaffIds；202 回 runId、jobState、statusUrl。 |
| 同月歷次工作 | GET /api/runs?month=YYYY-MM&page=1&pageSize=20 | 每頁 1–100 筆，200 回 items、page、pageSize、total。 |
| 工作詳情 | GET /api/runs/{runId} | 200 回 RunView、結果是否可用與報告連結。 |
| 網頁報告 | GET /api/reports/{reportId} | 完成回 200 text/html。 |
| 下載附件 | GET /api/reports/{reportId}/pdf | 完成回 200 application/pdf 與檔名。HTML 與 PDF 各自生成中回 202 JSON，失敗回 409 REPORT_NOT_READY。 |
| 排入寄送 | POST /api/reports/{reportId}/deliveries | 本次 recipient；202 回 deliveryId、state、statusUrl。 |
| 查看寄送 | GET /api/deliveries/{deliveryId} | 200 回 reportId、recipient、state，若有錯誤另帶 error。 |

未知資源回 404；違反輸入條件、未支援的日曆政策回 422。未確認名單回 409 MISSING_REQUESTS_CONFIRMATION_REQUIRED 且不建工作。時數達標型回 422 MODE_NOT_AVAILABLE，設定基底已過期回 409 CONFIGURATION_CONFLICT。SQLite 暫時忙碌回 503 DATABASE_BUSY，保留原 key 重試；非預期錯誤回 500 INTERNAL_ERROR。

## D-API-09．行程中斷與交付狀態

本機方案用一個應用實例加一個求解行程，依建立時間認領工作。以 multiprocessing spawn 傳序列化快照，子行程以佇列回傳進度，由父應用短交易寫入資料庫。jobState 從 QUEUED 到 RUNNING 到 COMPLETED，另有 FAILED、INTERRUPTED。計算結束要再讀 outcome（SOLVED、NO_SOLUTION_FOUND、INFEASIBLE、INVALID_INPUT、MODEL_ERROR、INTERNAL_ERROR），solverInfo 保留各階段官方狀態及證明。NORMAL、EXTRA、VERIFYING、REPORTING 表示階段，十九順位只顯示已證前綴。

重啟時將先前 RUNNING 標為 INTERRUPTED，QUEUED 可重新排入，以條件式狀態更新防止重複認領。父行程存活而 worker 異常則記失敗；保留已寫的正常檢查點，管理者重排會取得新 run。報告 data、html、pdf 各以 PENDING、BUILDING、READY、FAILED 追蹤。重啟可從同版資料重試 HTML／PDF，毋須重新求解。

寄送先保存 QUEUED，呼叫 SMTP 前改為 SENDING；伺服器接受後記 SENT，可確定未送出記 FAILED。SENDING 時中斷或結果無法判斷記 UNKNOWN，等管理者明確再次點選後才以新意圖寄送。外部呼叫在交易之外執行。

## D-API-10、D-API-11．交付配置與驗收

提案以 result_id、正常與最終快照產生 report-1 版報告。同一結果及範本版本只建一份，HTML 與郵件表格共用資料，PDF 以列印 CSS、背景色及本機中文字型渲染，再以同一 reportId 保存 BLOB。收件人每次從頁面提供，可為同份報告建立多次明確寄送紀錄。尚未設定郵件時仍可查閱、下載，寄送回 409 MAIL_NOT_CONFIGURED。

SCHEDULING_DATA_DIR 與 SMTP_HOST、SMTP_PORT、SMTP_USER、SMTP_PASSWORD、SMTP_FROM、SMTP_SECURITY 由程序環境或本機 .env 提供。密碼不得進入設定 JSON、版本快照或日誌。寄送測試使用受控替身。

T01、T01N、T01B 核對鎖版環境；T04、T10、T18、T23 驗版本、缺漏確認、重試及重啟；T20–22 核對網頁、PDF、郵件版本與 UNKNOWN。T02、T04–12、T17–20 核對欄位、日期與兩階段快照，T05、T18、T23 另驗交易回滾、工作空間外鍵及並行版本競爭。

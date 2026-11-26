# 資料契約

> 本文保留首次移交的決策來源。現行需求與驗收情境見[正式規格](../../openspec/specs/schedule-data/spec.md)。

2026-11-18。由原合併文件拆分；需求與模組分工沿用既有核准狀態，具體設計仍為集中審閱稿，尚未實作。既有需求、驗收及設計 ID 保留，不因本次拆分重新編號或改變確認狀態。

## 文件責任

欄位語義、輸入／輸出型別、ID、來源、快照、資料關聯、SQLite 邏輯／物理模型及保存交易以本文件為主要定義。API 路由、請求協調、工作狀態與復原見 [後端技術規格](technical-spec.md)。前端操作、兩種算法與診所填值仍各自獨立。

## 網站資料歸屬與保存邊界

使用者已確認網站未來服務多間診所，並區分訪客一次性使用及註冊使用者保存設定。關閉網頁再開啟時，訪客不可還原原設定及輸出；註冊使用者可沿用先前常態設定，只更新每月排休及特殊休診。註冊者的設定、每月排休、歷次班表及報告均跨次登入保留。初期每個註冊帳號管理一間診所；本機第一版先驗證排班，網站階段才實作註冊／登入與訪客模式。

網站的訪客暫存與帳號持久資料不得合併成無條件永久保存。訪客頁面關閉後的不可還原，是已確認的產品行為；後端暫存的實體清除期限、執行中工作與寄送清理仍待技術設計，不能宣稱瀏覽器關閉瞬間後端已刪除。

下方 D-API-05–06 已依工作空間補齊本機版資料歸屬。第一版本機僅建立一個 LOCAL 工作空間；各資源保留同一資料範圍，避免未來以月份當作全站唯一歸屬。網站帳號、訪客暫存與清除機制另於網站階段落實，詳見 D-DATA-03。

## 輸入窗口與前端對應

| 群組提案 | 語義 | 前端來源 |
|---|---|---|
| calendar | 時區、可為空的固定休息日集合、週一至週日各日開放班別的重複週模板；週界固定週日至週六 | 營業設定 |
| shifts | ID、名稱、同日起訖時間、獨立保存的計薪／統計時數 | 班別時間及可修改計薪欄位 |
| roles | ID、名稱、開班星期及時段 | 職務設定 |
| coverage | 獨立模式的職務需求，或共用模式的同時段總需求及各職務最低人數；最低正職、上限 | 需求設定 |
| staff | ID／編號、姓名、職務資格、正兼職、可用時段 | 員工設定 |
| fixedAssignments | 每週模板的職務、星期、班別、人員及代班政策 | 固定班週模板 |
| period | 月份及特殊休診日期；特殊休診採額外給假政策 | 每月設定 |
| requests | 員工日期班別、原始全天／部分排休、由排休推導的指定上班、提交完整性及缺漏確認紀錄 | 個人意願 |
| dailyRules | 每日最多班數、工作日最低要求、不同人數最低要求及範圍 | 每日最多班數採暫固定預設；每日最低不同人數納入職務需求矩陣 |
| comfortPolicy | 週目標適用星期、每週 AC／其他晚班（不含 AC）／早班數量、班型映射、依休假後可排機會調整目標的規則 | 排班模式設定 |
| hoursTargetPolicy | 時數達標型算法需要的政策參數，欄位待該算法定案 | 政策設定位置待定 |
| systemRestPolicy | 月休假基準、全院固定休診扣除規則、日／半日休假時數、缺額處理、隨機預排休設定 | 暫固定預設，記入本次快照 |
| extraPolicy | 啟用、參與資格、回補日期與職務、候選排序 | 暫固定預設，記入本次快照 |
| specialDayPolicy | 特殊日範圍、人力目標、同日配對的班型及職務範圍；配對僅在完整公平性同分時比較 | 由後端暫固定政策解析，不新增前端開關 |
| mode | 舒適公平性／時數達標性 | 模式選單 |
| presentation | 個人意願、職務、預排休及回補的色彩映射 | 第一版使用來源預設與診所職務色彩，暫不開放自訂色彩編輯 |
| reportDelivery | 網頁查看、PDF 下載、指定版本、email 收件信箱及寄送動作 | 結果頁 |

### API-REQ-001 班別計薪值傳遞（已核准）

當前端提交班別設定時，後端應分別取得起訖時間與使用者選定的計薪時數，時間重疊判斷使用起訖時間，出勤工時計算使用計薪時數。第一版應拒絕跨午夜班別。

驗收 API-AC-001：08:00–12:00 搭配三小時計薪時，重疊檢查使用四小時時段，工時加總使用三小時。

營業設定按週一至週日逐日儲存，並每週重複展開。第一版同一班別使用相同起訖時間，固定休息日集合允許為空。展開後再依當月特殊休診處理實際開放日期。

### API-REQ-002 需求模式資料（已核准）

當前端提交星期 × 班別需求時，後端應取得需求模式及對應欄位。獨立模式保留各職務總需求、最低正職與上限；共用模式保留共同總需求及各職務最低人數、上限，依已核准計數規則計算。

驗收 API-AC-002：共同三人且兒童最低一人的設定，不得轉成骨科三人另加兒童一人。

政策以受驗證的具名設定與參數提供。順位目前採對話核准值，是否開放使用者編輯另定。

目前每日最多班數、一日／半日休假時數及預排休／回補相關政策採既定預設，前端不開放修改。後端取得其有效預設並納入版本快照，保留算法使用參數的結構。模式的週目標仍接收使用者設定。

固定指派輸入採每週模板，依實際營業日期展開指派。第一版不接受單次日期的例外固定指派；個人當月排休仍為獨立資料，依已核准代班／停開規則處理。

週界固定為週日至週六。週目標適用星期另由模式設定選擇，決定哪些日子計入目標。

週六若未納入適用星期，早晚班與 AC 目標均排除週六。週六總需求依公平性順位安排，缺額照常回傳；同日 AB 配對值與其職務範圍須可供驗證，其比較位於已核准的 19 項分量全部同分之後。

計算期間需能涵蓋月初月底補齊的完整週，並能辨識實際排班月份與月外補齊日期。補齊日期由每週營業、職務開班、員工常態可用時段與固定班模板展開，視為沒有額外個人排休。

保存完整週的班型計算依據，最終當月班表移除補齊日期；補齊日期不計入當月實際工時、休假額度、月單節及每週單節集中指標。週班型指標使用完整週並依模式適用星期篩選。第一版不讀取相鄰月份既有班表，第二版跨月銜接方向見 [未來開發方向](../future-development.md)。

已確認輸入晚班數量不含 AC。後端以「AC 目標＋其他晚班目標」取得含 AC 的總晚班目標，再交由算法依個人可排機會調整。例：AC=1、其他晚班=2、早班=2，換算為總晚班=3、AC=1、早班=2。換算後總晚班不得再次加上 AC。

## 回傳資料

| 群組提案 | 語義 |
|---|---|
| identity | 請求、設定、輸入快照、模型與結果版本對應 |
| solver | 可行、證明最優、證明無解、限時未知、輸入／模型錯誤及停止原因 |
| assignments | 人員、日期、班別、職務、正常／回補及來源 |
| systemRestDays | 預排休人員、日期、額度及來源 |
| normalSolution／finalSolution | 正常快照與回補後結果的對應 |
| coverageGaps | 日期班別職務、需求、已排及待兼職補足名額 |
| metrics | 個人容量、正常／回補／總工時、達成率、單節、週目標及實際 |
| objectives | 各順位分數、缺口及最優證明狀態 |
| diagnostics | 人員、日期、規則、原因與軟目標差額 |
| report | 結構化資料、網頁報告、PDF 下載、報告狀態、統計口徑及可選 email 寄送結果 |

保存本人指定、職務固定、代班、系統正常班、預排休及回補來源。自願單節依原始意願與實際結果另行判定。

正常快照保存第一輪指派、正常容量、工時及 19 項公平性分數。回補後保留此快照與原指派，最終結果另加回補指派。正常達成率使用第一輪正常工時與容量，報告分列正常、回補及總工時。正式公平性與週班型等正常班統計使用第一輪快照，最終實際出勤另按最終班表呈現並標明口徑。

回補排序使用目前「正常工時＋已回補工時」，較少者優先，每次回補後重新比較。此排序值與正式正常達成率分別表示，更新排序不覆寫第一輪正式指標。回補參與資格仍受系統預排休時段與合法性限制。

保留未回補及部分回補的系統預排休記錄，最終可保留這些日期的全天 OFF。第一輪對有合法可排工作班型、非個人全天休、非系統預排休的營業日，驗證至少一節工作，不得任意產生全天 OFF。

休假計算需可追溯月休假基準、固定休診扣除量、個人自由排休額度、個人已排休及系統預排休量。個人高於額度的排休可接受，系統不審核個人假別或餘額。回補記錄引用對應的系統預排休日期／時段，保存第一輪結果與最終結果。

系統預排休量按設定的一日休假時數向下取整。資料需區分不足額度、實際預排休時數及不足一日的未處理餘額，正常容量只扣除實際預排休時數。

資料需分辨每週固定休診與額外特殊休診。特殊休診關閉當日營業，不扣除自由排休額度，也不計入個人已排休；兩種休診不得在額度計算時合併扣除。

報告沿用移交 reporting-requirements.md 可適用的月工時、單節、週及週六統計語義，目標與公平性公式需同步核准的新規格。

已核對舊 [scheduling_report.js](../cp-sat-handoff/reference/GAS/scheduling_report.js) 的 build／render：月工時、單節、週班型使用正常快照，回補工時另列，週六最終分配使用最終班表。新報告參考其「正常 + 回補」寫法，資料仍分別保存正常、回補與總工時三個數值。

取得合法班表後，即使軟目標未達也交付班表，並在報告中列出人員、週次、目標、實際及差額。個人工時達成率列入報告。報告及畫面所用資料需對應同次輸入與結果。

使用者在結果頁指定報告版本與收件信箱並點選寄送。郵件內文採舊報告表格形式，附同版本 PDF。求解、報告產生、PDF 產生與 email 寄送的狀態分別記錄，使交付失敗可辨識。

## Requirements 儲存、來源與快照

### API-REQ-003 本機儲存（已核准）

在目前開發及第一版執行期間，後端應使用本機 SQLite 儲存資料。

驗收 API-AC-003：資料寫入本機 SQLite，應用程式重新啟動後仍可讀取已保存的排班版本。資料庫檔案位置與 Schema 見 D-API-06 的集中審閱設計。第一版完成後的後續儲存方案見 [未來開發方向](../future-development.md)。

### API-REQ-006 完整設定儲存（已核准）

當使用者完成全部設定並送出儲存時，後端應一次驗證完整設定並保存至本機 SQLite，回傳成功或需修正的內容。驗證未通過時保留先前有效設定，避免只寫入部分新設定。

驗收 API-AC-006：一次提交可讀回完整設定，包含使用者可編輯值與當次有效預設；驗證失敗不造成新舊設定部分混合。執行排班時依已保存設定建立該次輸入快照。

### API-REQ-004 排班版本保存（已核准）

當使用者在有效使用範圍內重新排班時，後端應建立新版本，保留各次輸入、班表與報告的對應，使使用者可比較及回看。訪客限當次使用且關閉後不還原；註冊使用者可跨次登入查閱上述歷史資料。

驗收 API-AC-004：同月兩次排班各有可辨識的版本與快照，產生新版後仍可讀取舊版；查閱、下載與寄信使用指定版本。

### API-REQ-008 原始意願與推導來源（已確認範圍）

當接收部分排休時，後端應保存原始選擇，依舒適版 CPF-REQ-011 推導本人指定班並維持職務固定的來源區分。

驗收 API-AC-008：可從結果追溯原始排休及推導班，指定班與常態衝突可定位。

### API-REQ-010 結果來源與期間（已確認範圍）

當回傳指派時，後端應提供人員、日期、班別、職務、正常或回補及來源引用，區分實際月份與月外補齊日期。

驗收 API-AC-010：最終月班表排除月外日期，週班型仍可依完整週資料重算。

### API-REQ-011 正常與最終快照（已確認範圍）

當第一輪完成及回補完成時，後端應保存正常與最終結果的關聯、容量、工時與十九分量，維持第一輪正式指標。

驗收 API-AC-011：回補後正常值一致，最終總工時等於正常加回補。

### API-REQ-013 預設與可編輯政策（已確認範圍）

當保存與執行第一版設定時，後端應將可修改週目標與有效的暫固定運算預設納入快照，固定班應依每週模板展開。

驗收 API-AC-013：重讀設定可還原所用預設與週目標，不接受單次固定班例外。

## Design 資料結構與儲存（集中審閱稿）

### D-API-02 通用資料規約

- 對外 JSON 欄位採 camelCase，狀態採 UPPER_SNAKE，Python 內部採 snake_case。schemaVersion 初版為 1，policyVersion 與模型／報告範本版本分別記錄。
- ID 使用 UUID 字串。員工數字編號由後端在一鍵儲存交易中配發且不重用，staffId 是跨版本引用依據；草稿新員工可先用暫定顯示名稱，儲存回應帶正式編號。
- 日期為 YYYY-MM-DD，月份為 YYYY-MM，時間為 HH:MM。星期固定以 0 表週日、6 表週六，前端標籤與內部語言星期值明確轉換。
- 起訖同日且結束晚於開始；時段使用半開區間，前一班結束等於後一班開始不算重疊。
- 工時傳輸及計算使用整數分鐘。畫面可填小時，僅接受能精確轉為整分鐘的值，拒絕無提示四捨五入。計薪分鐘為非負值且獨立於時段長度。
- 原始休假來源、職務固定、代班、系統正常班、系統預排休及回補保留可區分的標記。N/A 使用 null 並附原因，不能以零代替未知或不適用。
- 正常達成率以分子／分母保存，顯示百分比與公平性用精確值分別處理。

### D-API-03 完整設定契約

下表定義一鍵提交的 configuration 物件。欄位名稱是本次完成的設計，實作時以 Pydantic／OpenAPI 與前端型別一致驗證。

| 路徑 | 型別與必要資料 | 驗證／語義 |
|---|---|---|
| schemaVersion | integer，初版 1 | 不支援版本回 422 |
| calendar | timezone、closedWeekdays integer[]、weeklyOpen 的 weekday／shiftIds | 休息日可為空；每週模板；週界固定週日至週六 |
| shifts[] | shiftId、name、startTime、endTime、paidMinutes | ID 唯一，引用存在，同日，分鐘值獨立保存 |
| roles[] | roleId、name、weeklyOpen | 至少一職務，開班為營業範圍子集 |
| coverage | countingMode、slots[]、dailyDistinctMinimums[] | 依下面的模式定義 |
| staff[] | staffId、employeeNumber（新員工 null）、name、employmentType、roleIds、availableWeekly | FT／PT；常態不可排不被日期例外覆寫 |
| fixedAssignments[] | templateId、weekday、shiftId、roleId、staffId、allowSubstitution | 僅週模板，指定人需具資格；無日期例外固定班 |
| period | month、closedDates[] | 特殊休診屬額外給假 |
| requests[] | staffId、submissionState、days[] | days 含 date、FULL_OFF／PARTIAL_OFF、offShiftIds；本人指定班由後端推導 |
| mode | COMFORT 或 HOURS_TARGET | 可保存的第一版執行模式只接受 COMFORT；HOURS_TARGET 顯示未開放 |
| comfortPolicy | applicableWeekdays、acTarget、otherLateTarget、earlyTarget、patternMapping | 其他晚班不含 AC，總晚班為兩者相加 |
| presentation | roleTextColors 及來源色彩映射 | 實際可編輯範圍依前端規格，預設一起存快照 |

coverage.countingMode 是 INDEPENDENT 或 SHARED。獨立 slots 含 weekday、shiftId、roleId、targetCount、minimumFullTime、maximumCount。共用 slots 含 weekday、shiftId、targetCount、minimumFullTime、maximumCount 及 roleRequirements（roleId、minimumCount、maximumCount）。每日不同人數條件明列 weekday、roleId 與 minimumCount。

在本系統未安排兼職時，職務開班最低人數及最低正職仍須由可自動安排的正職滿足；targetCount 為總需求目標，不能自動提升為硬等式。人數欄位皆為非負整數，下限不得超過相應上限，總需求與上限保持一致。

roleBindings 保存設定頁所選的回補職務 ID 清單（extraRoleIds）與週六同分配對職務 ID（specialPairRoleId）。兩者只可引用本設定職務。後端依綁定與版本政策解析有效規則。

暫固定的 dailyRules、systemRestPolicy、extraPolicy 與 specialDayPolicy 由後端政策版本解析，與可編輯設定一併組成 effectivePolicy。客戶端提交修改暫固定政策時回 422，不默默採用。政策中職務與班型使用 ID，診所預設對應明列於 clinic-profile.md，禁止依中文名稱猜測資格或需求範圍。

### D-API-04 原始輸入、有效輸入與來源

configuration 保存使用者原始設定。每次 run 保存不可變 inputSnapshot，含 configurationId、schema／policy／model 版本、月份、有效政策、缺漏確認及求解設定。展開的日曆、補齊日期、固定班推導、停開、原始意願與已選預排休記錄於該次結果的 normalization／attempt 資訊。

不代班而職務停開需保留原需求、停開原因與有效需求，不能改寫歷史設定。共用總需求保持原值；真正全院休診則關閉全部職務。同一個結果的求解、驗證及報告均使用同次有效輸入。

缺漏確認先依 configurationId 與未填名單計算。建立 run 時傳 acceptMissingRequests=true 及 confirmedMissingStaffIds，後端重比該版本名單；名單不一致回 409。確認不變成員工已提交，也不在報告額外註明。

### D-API-05 SQLite 邏輯模型與所有權

概念模型來源為 API-REQ-003／004／005／006／010／011／012／013。經使用者授權，本輪將概念模型暫定為以下邏輯與物理設計，供一次審閱。

| 邏輯資料 | 身分與關係 | 權威資料與生命週期 |
|---|---|---|
| 工作空間 | workspaceId；本機一個 LOCAL 範圍 | 診所資料歸屬單位，與登入帳號分離 |
| 員工編號登記 | 工作空間內 staffId 一對一 employeeNumber | 身分一經配置保持穩定，員工屬性在設定快照 |
| 設定版本 | configurationId；一月份零至多版本 | 一鍵保存後不可變；保存完整已驗證 JSON |
| 月份目前設定 | workspaceId＋month 一對一目前 configurationId | 可更新指標，必須指向相同月份版本 |
| 排班執行 | runId；設定版本一對多 runs | 固定輸入、月份、種子；工作狀態可更新 |
| 排班結果 | 每 run 零或一筆結果 | 正常快照先保存，最終快照驗證後發布；發布後不可變 |
| 報告 | result 一對多 report，初版每範本版本一份 | 報告資料不可變，HTML／PDF 產物與生成狀態分別保存 |
| 寄送紀錄 | report 一對多 deliveries | 每次使用者寄送意圖一筆，狀態可更新 |
| 請求識別 | workspaceId、operation 與 idempotencyKey 唯一 | 原子地對應建立資源與重試回應 |

完整設定 JSON 是本機第一版的保存單位，內嵌職務、人員、週模板與月排休的引用由領域驗證器檢核。沒有另外建立一套可變的職務／員工屬性表作為競爭來源。員工編號登記只持有穩定身分，不能覆寫歷史姓名與資格。

run 複製完整執行輸入的原因是凍結當次有效政策，報告資料複製結果統計的原因是凍結範本輸入；兩者均有來源 ID、版本與內容雜湊，不能反向更新來源。初版不提供報告重產的獨立操作，失敗的同版產物可重試建立；更換範本版本時另存報告，舊報告保留。

### D-API-06 SQLite 物理模型

資料位置預設 data/scheduling.sqlite3，可由本機啟動設定覆寫。SQL 以版本化 migration 建立，版本記錄於 schema_migrations。這裡是 Schema 設計表，尚未建立資料庫。

| 資料表 | 欄位與型別（除標示 NULL 外均 NOT NULL） | 約束與關係 |
|---|---|---|
| workspaces | id TEXT、kind TEXT、created_at TEXT | id PK；本機 kind=LOCAL |
| staff_registry | staff_id TEXT、workspace_id TEXT、employee_number INTEGER、created_at TEXT | staff_id PK；UNIQUE(workspace_id,staff_id)；UNIQUE(workspace_id,employee_number) 且編號 >0 |
| configuration_versions | id TEXT、workspace_id TEXT、month TEXT、schema_version INTEGER、policy_version TEXT、content_json TEXT、content_hash TEXT、created_at TEXT | id PK；UNIQUE(workspace_id,id)；UNIQUE(workspace_id,month,id)；json_valid(content_json) |
| configuration_heads | workspace_id TEXT、month TEXT、configuration_id TEXT | PK(workspace_id,month)；複合 FK(workspace_id,month,configuration_id) → configuration_versions(workspace_id,month,id)，RESTRICT |
| runs | id TEXT、workspace_id TEXT、configuration_id TEXT、month TEXT、mode TEXT、input_json TEXT、input_hash TEXT、seed INTEGER、budget_ms INTEGER、job_state TEXT、outcome TEXT NULL、progress_json TEXT、created_at TEXT、started_at TEXT NULL、finished_at TEXT NULL、error_json TEXT NULL | id PK；設定版本 FK RESTRICT，月份與設定版本一致；mode=COMFORT；budget_ms>0；JSON CHECK |
| run_results | id TEXT、workspace_id TEXT、run_id TEXT、normal_json TEXT、final_json TEXT NULL、validation_json TEXT、normal_hash TEXT、final_hash TEXT NULL、created_at TEXT、finalized_at TEXT NULL | id PK；run_id UNIQUE FK runs；JSON CHECK；最終驗證後才填 final_json／final_hash |
| reports | id TEXT、workspace_id TEXT、result_id TEXT、template_version TEXT、data_json TEXT、html TEXT NULL、pdf_bytes BLOB NULL、data_state TEXT、html_state TEXT、pdf_state TEXT、error_json TEXT NULL、created_at TEXT | id PK；result FK RESTRICT；UNIQUE(result_id,template_version)；JSON CHECK |
| deliveries | id TEXT、workspace_id TEXT、report_id TEXT、recipient TEXT、state TEXT、error_json TEXT NULL、created_at TEXT、sent_at TEXT NULL | id PK；report FK RESTRICT；state CHECK |
| idempotency_requests | workspace_id TEXT、operation TEXT、request_key TEXT、request_hash TEXT、response_status INTEGER、response_json TEXT、created_at TEXT | 複合 PK(workspace_id,operation,request_key)；JSON CHECK；同次資源建立在同交易提交 |
| schema_migrations | version INTEGER、applied_at TEXT | version PK；僅記錄遷移狀態 |

未標 NULL 的欄位均 NOT NULL；可空 JSON 採 NULL 或 json_valid(value) 的 CHECK。每個歸屬表的 workspace_id FK 指向 workspaces.id，RESTRICT；id 型資源表均加 UNIQUE(workspace_id,id)。run 以 (workspace_id,month,configuration_id) 複合外鍵指向設定版本；結果以 (workspace_id,run_id) 指向 runs；報告以 (workspace_id,result_id) 指向 run_results；寄送以 (workspace_id,report_id) 指向 reports。不得僅靠全域資源 UUID 遺漏歸屬檢查。job_state、outcome、各產物狀態依 [後端狀態定義](technical-spec.md#d-api-09-執行狀態與復原) 做 CHECK。時間以 UTC ISO 8601 存放，日期／月份依設定時區解讀。JSON 格式檢查與業務 Schema 驗證各自執行，內嵌 JSON 不是 SQL 外鍵。

索引只對應目前查詢：configuration_versions(workspace_id,month,created_at,id)、runs(workspace_id,month,created_at,id)、runs(job_state,created_at)、reports(workspace_id,result_id,created_at)、deliveries(workspace_id,report_id,created_at)。唯一約束已有的索引不重複建立。

每個連線執行 foreign_keys=ON；連線不跨工作行程共用。初始使用 WAL 與 busy_timeout=5000，啟動時驗證 SQLite JSON 功能與 FK 開啟狀態。資料庫寫入由應用流程短交易處理，solver 不持有連線。SQLite 的 FK 與 JSON 支援方式依官方說明。[外鍵](https://www.sqlite.org/foreignkeys.html)、[JSON](https://www.sqlite.org/json1.html)

### D-DATA-01 保存交易與版本競爭

1. 完整設定先在交易外驗證。BEGIN IMMEDIATE 後檢查 baseConfigurationId，配置新員工數字編號，新增完整設定版本並切換月份指標，最後一起提交；任何失敗回復全部寫入。
2. 建立 run 時讀取指定已保存版本，檢核模式、月份與缺漏確認，原子保存執行與輸入快照後回傳。後續修改設定不影響 run。
3. 第一輪驗證成功後保存 normal_json 檢查點。回補完成或時限停止後，以已驗證可用結果發布 final_json；結果發布與 runs 完成狀態在同一短交易提交。

所有交易先固定 workspaceId；員工編號僅在該範圍內配發，快照內的員工引用亦驗證同一範圍。設定競爭使用 baseConfigurationId：初次為 null，更新需帶所編輯工作空間及月份的目前版本。若另一個操作已更新，回 409 CONFIGURATION_CONFLICT 並保留草稿，避免覆蓋。

報告／SMTP 在交易外執行；冪等請求與資源建立在同一短交易提交，唯一鍵依 D-API-06。重試與寄送協調見 [後端技術規格 D-API-07](technical-spec.md#d-api-07-重試與寄送協調)。

### D-DATA-02 執行結果資料

RunView 必含 runId、configurationId、month、jobState、outcome、phase、elapsedMs、attemptNumber、objectiveStage、provenPrefixLength、stopReason、hasNormalCheckpoint、hasFinalSolution、solverInfo、solution（不可用為 null）、report。solution 含正常／最終指派、預排休與停開、月工時、單節、週目標及 coverageGaps。

每個 objective 值回傳 name、numerator、denominator 及 isProvenOptimal；分子分母使用十進位整數字串，避免 JavaScript 整數精度損失。其餘分鐘與計數限於安全整數範圍。使用名稱識別，避免前端用陣列位置猜測。十九項名稱與順序由 policyVersion 指定，API-REQ-011 的正式數值保持正常快照。現有班表只有經驗證且已發布 finalSolution 才作為可使用結果；中斷時的正常檢查點可保留供診斷。

### D-DATA-03 工作空間與階段邊界

以下為依已確認使用方式補齊的技術設計提案，尚未實作。

| 階段／模式 | 資料範圍 | 保存行為 |
|---|---|---|
| 本機第一版 | 後端建立的一個 LOCAL workspaceId | SQLite 保存設定、月資料、班表與報告，支援重啟讀取；沒有網站註冊或訪客入口 |
| 網站註冊使用者 | 已驗證帳號對應唯一診所工作空間 | 設定、每月排休、歷次班表與報告跨次登入保留；不因登出或關頁清除 |
| 網站訪客 | 每次獨立暫存範圍 | 當次可用，關閉再開不還原；後端暫存清除時限與重新整理語義於網站階段定義 |

本機先實作 workspaceId 的一致傳遞、複合鍵與跨範圍拒絕測試；不實作帳號表或訪客憑證。網站階段再建立 account 與診所工作空間的唯一對應；初期每帳號恰一診所，不默認提供多診所切換、共管或轉移功能，這些操作須另定規格。

快照、工作訊息與查詢介面攜帶 workspaceId，但 HTTP 的客戶端輸入不得覆寫後端解析範圍。嵌入 JSON 的 staffId／角色／固定模板引用由驗證器檢核同一範圍。冪等鍵唯一範圍亦包含 workspaceId；不同工作空間相同月份或相同 key 不互相衝突。

新增隔離驗收：兩個人工 LOCAL 工作空間可分別保存同月份、同員工數字編號與同冪等 key；跨範圍讀取、外鍵關聯、背景工作發布及報告取得均拒絕。此為後端測試資料，不表示第一版提供多診所操作畫面。

## 資料驗收與追溯

| 設計 | 需求 | 任務 |
|---|---|---|
| D-API-02–04、D-DATA-02 | API-REQ-001、002、008、010、011、013 | T02、04、06–12、17–20 |
| D-API-05–06、D-DATA-01、03 | API-REQ-003、004、006 | T05、18、23 |

核對時段與計薪分鐘分離、原始意願與推導來源、月外日期、正常快照不變、FK、交易回復及版本競爭。流程驗收見 [後端技術規格](technical-spec.md#資料流程驗收案例)，任務證據見 [todo.md](../../tasks/todo.md)。

# 第一版實作任務與 TDD 驗收

2026-11-18。依使用者指示開始本機第一版實作。以下狀態依正式專案測試更新。

本機第一版以單一 LOCAL 工作空間驗證排班；所有保存與查詢明確帶入資料歸屬。網站註冊／登入與訪客模式依 FUT-007 後續實作，不列入本機任務。

技術與版本依 [實作計畫](plan.md)。Requirements 是行為依據，Tasks 以此文件為唯一執行狀態來源。每項先做行為 RED、再 GREEN、再 REFACTOR；環境缺漏不當作有效 RED。

開發前證據：Python 3.12.14 基礎相容性及 32 項實驗測試通過；五人分鐘級工時、部分八人容量仍有精確整數界限，T03／T16 需先處理；前端及真實診所驗收未執行。

## T01 建立可驗證的開發骨架

- [x] 完成

對應需求：已核准模組分工、D-API-01

相依：無

描述：以 uv 建立專案 .venv，實測 Python、OR-Tools、API 與測試依賴相容性後鎖版；本項是環境工作，不以缺少套件作行為 RED。

驗收條件：

- [x] Python 版本記錄於 .python-version，requires-python 相容；uv sync --locked 可重建，記錄實測版本並保留主機 Python。
- [x] 環境檢查可載入必要工具，SQLite FK／JSON 功能可用。

RED 預期：環境建立本身不算行為 RED；T02 起依具體需求寫失敗測試。

GREEN／REFACTOR：完成可重建環境，清除不必要依賴。

驗證：

- [x] `uv run --locked python -m pytest tests/test_environment.py -q`，保存環境證據。
- [x] `uv sync --locked` 成功且鎖檔不變；uv.lock 先由初建流程產生，不以環境缺漏作有效 RED。

預計變更檔案：`.python-version`、`pyproject.toml`、`uv.lock`、`.gitignore`、`tests/test_environment.py`

範圍：5 個檔案。

實測：Python 3.12.14、OR-Tools 9.15.6755、FastAPI 0.163.2、Pydantic 2.14.3。根目錄 uv lock 初建後，uv sync --locked 前後 SHA-1 相同（c1da86c20646cc9f085658ded407cc2a59072132）。4 個環境測試通過，HTTP 測試使用 httpx ASGITransport。

## T01N 建立前端版本與套件環境

- [x] 完成

對應需求：D-API-01 環境管理方案

相依：01

描述：使用 nvm 管理專案 Node.js，使用 npm 建立 React／Vite／TypeScript 套件與鎖檔。此為環境設定，尚不建立頁面。

驗收條件：

- [x] 驗證前端相容的 Node.js 版本後記錄 .nvmrc；nvm use 選到該版本。
- [x] 初建 package-lock.json 後，npm ci 可重建前端依賴且鎖檔不變；node_modules 不納入 Git。

RED 預期：環境缺漏不算行為 RED，保留安裝與版本驗證證據；頁面行為由 T01B 驗證。

GREEN／REFACTOR：建立可重建依賴與單一 npm 鎖檔，清除不必要依賴。

驗證：

- [x] 根目錄執行 `nvm use`，核對 node 與 npm 版本。
- [x] `npm --prefix web ci` 成功，package-lock.json 無非預期變動。

預計變更檔案：`.nvmrc`、`web/package.json`、`web/package-lock.json`、`.gitignore`

範圍：4 個檔案。

實測：nvm use 選取 Node 24.22.1、npm 11.19.1。npm ci 前後鎖檔 SHA-1 均為 edff12de6b0700b3ea1c0c62290ccc719413297c，npm 提示 esbuild、fsevents 的安裝腳本政策。

## T01B 建立可建置的網頁入口

- [x] 完成

對應需求：已核准 frontend 模組、D-UI-01

相依：01N

描述：建立最小 React 頁面、TypeScript 建置及真實瀏覽器入口，後續設定切片在此擴充。

驗收條件：

- [x] 網頁可建置，啟動後顯示可辨識的設定入口。
- [x] 瀏覽器 smoke 案例證明載入的是實際頁面而非空白 DOM。

RED 預期：頁面載入成功但設定入口缺失時斷言失敗，不以伺服器未啟動當有效 RED。

GREEN／REFACTOR：建立最小頁面通過 smoke 案例，再整理入口。

驗證：

- [x] `npm --prefix web run build`。
- [x] `uv run --locked python -m pytest tests/browser/test_smoke.py -q`，保存有效失敗與通過證據。

預計變更檔案：`web/index.html`、`web/src/App.tsx`、`web/tsconfig.json`、`tests/browser/conftest.py`、`tests/browser/test_smoke.py`

範圍：5 個檔案。

瀏覽器 RED：本機 HTTP 200，但 Chrome 頁面只有文字，找不到排班標題及設定入口。GREEN：點入營業設定可見對應標題，TypeScript 與 Vite 7.3.8 建置通過。

## T02 十九分量的獨立比較器

- [x] 完成

對應需求：CPF-REQ-012、018、020、API-REQ-011

相依：01

描述：交付「十九分量的獨立比較器」的可驗證功能，依需求與核准設計實作。

驗收條件：

- [x] 逐項構造兩份候選，驗證高順位永不被低順位抵銷。

- [x] 驗證比例、離散程度、缺口平方和與零容量。

RED 預期：以高順位較差但低順位改善很大的候選，暴露錯誤加權或比較順序。

GREEN／REFACTOR：以必要實作通過上述行為，再整理程式並重跑受影響測試。

驗證：

- [x] 規劃集中命令：uv run --locked python -m pytest tests/test_scoring.py -q

- [x] 記錄首次有效失敗、通過及受影響回歸證據。

預計變更檔案：`src/scheduling/domain.py`、`src/scheduling/scoring.py`、`tests/test_scoring.py`

範圍：3 個檔案。

RED：零向量實作與手算第一分量 2 不符，比例測試亦失敗。GREEN：21 個比較器測試通過。

## T03 小型模型驗證精確順位

- [x] 完成

對應需求：CPF-REQ-003、018、029

相依：02

描述：交付「小型模型驗證精確順位」的可驗證功能，依需求與核准設計實作。

驗收條件：

- [x] 對可窮舉的小輸入，比對最佳向量與獨立比較器。

- [x] 檢查比例整數化及平方項界限；不得使用會改變順位的近似；超界以 MODEL_NUMERIC_LIMIT 明確停止。

RED 預期：模型最佳候選與窮舉最佳向量不符時測試必須失敗。

GREEN／REFACTOR：以必要實作通過上述行為，再整理程式並重跑受影響測試。

驗證：

- [x] 規劃集中命令：uv run --locked python -m pytest tests/test_solver_oracle.py -q

- [x] 記錄首次有效失敗、通過及受影響回歸證據。

預計變更檔案：`src/scheduling/solver.py`、`tests/test_solver_oracle.py`、`tests/fixtures/tiny_cases.json`

範圍：3 個檔案。

RED：舊編碼對同組 oracle 測試 4 failed、23 passed。兩組原反例及兩組第 3 分量同分的衍生案例均因數值超界失敗。GREEN：分位精確編碼 27 passed，含 81 種組合中 36 份合法小班表與 19 個順位對照。

### 檢查點 CP01（T01、T01N、T01B、T02–T03）

- [x] 此組集中測試及相關整合檢查通過。

- [x] 規格、設計、程式及證據一致，待定事項未被偷偷實作。

- [x] 檢視已完成切片後再展開下一組。

整組回歸：uv run --locked python -m pytest -q，53 passed（含真實 Chrome）。

## T04 建立完整設定資料邊界

- [x] 完成

對應需求：API-REQ-001、002、007、013、CPF-REQ-003；設計 D-DATA-03

相依：01、01B

描述：交付「建立完整設定資料邊界」的可驗證功能，依需求與核准設計實作。

驗收條件：

- [x] 表示營業、職務、員工、週模板、排休、模式及有效預設。

- [x] 拒絕錯誤或跨工作空間引用、跨午夜、無效需求及不支援的單次固定班；客戶端不可覆寫後端解析的 workspaceId。

RED 預期：以不一致引用及共用三人被誤解為四人的輸入暴露語義錯誤。

GREEN／REFACTOR：以必要實作通過上述行為，再整理程式並重跑受影響測試。

驗證：

- [x] 規劃集中命令：uv run --locked python -m pytest tests/test_contracts.py -q

- [x] 記錄首次有效失敗、通過及受影響回歸證據。

預計變更檔案：`src/scheduling/domain.py`、`src/scheduling/contracts.py`、`tests/test_contracts.py`

範圍：3 個檔案。

實測：T04 首輪 10 failed，寬鬆輸入接受未知 ID、跨午夜及政策覆寫。契約改為具型別並檢查引用，加驗休診範圍；跨範圍既有員工由 T05 交易拒絕。

## T05 一鍵保存設定的功能切片

- [x] 完成

對應需求：UI-REQ-008、API-REQ-003、006；設計 D-DATA-03

相依：04

描述：交付「一鍵保存設定的功能切片」的可驗證功能，依需求與核准設計實作。

驗收條件：

- [x] 網頁完整設定一次送出後可由本機 SQLite 讀回。

- [x] 驗證失敗或交易中斷不出現半份新設定。

- [x] 兩個人工工作空間可保存同月份、同員工數字編號及同冪等 key；跨範圍查詢／外鍵關聯被拒絕。

RED 預期：寫入失敗後讀到新舊混合設定、FK 未生效、同 key 重複產生版本，或舊 baseConfigurationId 覆寫新版時失敗。

GREEN／REFACTOR：以必要實作通過上述行為，再整理程式並重跑受影響測試。

驗證：

- [x] 規劃集中命令：uv run --locked python -m pytest tests/test_configuration.py -q

- [x] 規劃前端命令：npm --prefix web run build；瀏覽器案例使用測試啟動的本機服務。

- [x] 記錄首次有效失敗、通過及受影響回歸證據。

預計變更檔案：`src/scheduling/repository.py`、`src/scheduling/schema.sql`、`src/scheduling/api.py`、`web/src/App.tsx`、`tests/test_configuration.py`

範圍：5 個檔案。

實測：儲存介面起初缺 configuration；HTTP 未回傳 data；瀏覽器缺月份控制。修正後通過重啟、版本競爭、同 key 重試及衝突、注入交易中斷、跨工作空間與複合 FK 案例。Chrome 實際重讀儲存版本。

## T06 營業設定操作

- [x] 完成

對應需求：UI-REQ-001、011、012、API-REQ-001

相依：05

描述：交付「營業設定操作」的可驗證功能，依需求與核准設計實作。

驗收條件：

- [x] 支援空休息日集合、啟用班別、逐日週模板與可修改計薪時數。

- [x] 保存讀回後每週模板及班別時間正確。

RED 預期：以週一 ABC、週六 AB 與獨立計薪值，暴露儲存或畫面轉換錯誤。

GREEN／REFACTOR：以必要實作通過上述行為，再整理程式並重跑受影響測試。

驗證：

- [x] 規劃集中命令：uv run --locked python -m pytest tests/browser/test_business.py -q

- [x] 規劃前端命令：npm --prefix web run build；瀏覽器案例使用測試啟動的本機服務。

- [x] 記錄首次有效失敗、通過及受影響回歸證據。

預計變更檔案：`web/src/BusinessSettings.tsx`、`web/src/configuration.ts`、`tests/browser/test_business.py`

範圍：3 個檔案。

實測：瀏覽器初次找不到新增班別輸入。完成後從 13:00–17:00 自動取得 4 小時，手動改為 3 小時並儲存週六模板，重開保留；跨午夜顯示錯誤。

### 檢查點 CP02（T04–T06）

- [x] 此組集中測試及相關整合檢查通過。

- [x] 規格、設計、程式及證據一致，待定事項未被偷偷實作。

- [x] 檢視已完成切片後再展開下一組。

## T07 職務與需求設定操作

- [x] 完成

對應需求：UI-REQ-002、012、API-REQ-002、CPF-REQ-007

相依：06

描述：交付「職務與需求設定操作」的可驗證功能，依需求與核准設計實作。

驗收條件：

- [x] 至少一職務，開班不超出營業範圍。

- [x] 獨立及共用需求經儲存讀回仍維持正確含義。

RED 預期：共用總數被逐職務重複加總，或職務開在休診班時失敗。

GREEN／REFACTOR：以必要實作通過上述行為，再整理程式並重跑受影響測試。

驗證：

- [x] 規劃集中命令：uv run --locked python -m pytest tests/browser/test_coverage.py -q

- [x] 規劃前端命令：npm --prefix web run build；瀏覽器案例使用測試啟動的本機服務。

- [x] 記錄首次有效失敗、通過及受影響回歸證據。

預計變更檔案：`web/src/RoleSettings.tsx`、`web/src/configuration.ts`、`tests/browser/test_coverage.py`

範圍：3 個檔案。

實測：空白月份初次找不到新增職務控制。完成後，共用三人含一名指定職務及獨立兩職務不同需求均經瀏覽器儲存重開。連同四／五人、每節三人的獨立窮舉，整體回歸 73 passed。

## T08 員工設定操作

- [x] 完成

對應需求：UI-REQ-013、API-REQ-007

相依：07

描述：交付「員工設定操作」的可驗證功能，依需求與核准設計實作。

驗收條件：

- [x] 配發穩定編號，保存姓名、正兼職與多職務資格。

- [x] 可選全部或指定常態時段；當月排休只能縮小可用範圍，不能以日期例外覆寫常態不可排。

RED 預期：新增人員重複編號、資格遺失或讀回時段改變時失敗。

GREEN／REFACTOR：以必要實作通過上述行為，再整理程式並重跑受影響測試。

驗證：

- [x] 規劃集中命令：uv run --locked python -m pytest tests/browser/test_staff.py -q

- [x] 規劃前端命令：npm --prefix web run build；瀏覽器案例使用測試啟動的本機服務。

- [x] 記錄首次有效失敗、通過及受影響回歸證據。

預計變更檔案：`web/src/StaffSettings.tsx`、`src/scheduling/contracts.py`、`tests/browser/test_staff.py`

範圍：3 個檔案。

實測：首次瀏覽器缺新增員工輸入，完成後儲存兩項職務、兼職身分及週時段，重開保留正式編號。

## T09 每週固定班操作

- [x] 完成

對應需求：UI-REQ-007、CPF-REQ-008、009、010、API-REQ-013

相依：08

描述：交付「每週固定班操作」的可驗證功能，依需求與核准設計實作。

驗收條件：

- [x] 按職務、星期、班別指定合格人員，保存是否允許代班。

- [x] 只提供週模板，無單次日期例外固定班。

RED 預期：儲存模板後缺少職務或代班政策，或誤產生單次例外時失敗。

GREEN／REFACTOR：以必要實作通過上述行為，再整理程式並重跑受影響測試。

驗證：

- [x] 規劃集中命令：uv run --locked python -m pytest tests/browser/test_fixed.py -q

- [x] 規劃前端命令：npm --prefix web run build；瀏覽器案例使用測試啟動的本機服務。

- [x] 記錄首次有效失敗、通過及受影響回歸證據。

預計變更檔案：`web/src/FixedAssignments.tsx`、`src/scheduling/contracts.py`、`tests/browser/test_fixed.py`

範圍：3 個檔案。

實測：首次缺固定時段表單。完成後 Chrome 建立合格人員週模板，重開可見職務、星期、班別、人員與代班政策；T04 同時拒絕單次日期固定班。

### 檢查點 CP03（T07–T09）

- [x] 此組集中測試及相關整合檢查通過。

- [x] 規格、設計、程式及證據一致，待定事項未被偷偷實作。

- [x] 檢視已完成切片後再展開下一組。

Phase 1＋Phase 2 規格補強（2026-11-20）：
- R01：新增 `tests/fixtures/tiny_cases.json` 解耦 `validation/`，補上 `exact_ratio.py` 線性和界限檢查與 `MODEL_NUMERIC_LIMIT` 觸發測試；`tests/browser/conftest.py` 加入 `web/dist` 過期防呆。
- R02：將 `effective_policy()` 與預設來源色碼抽離至 `src/scheduling/policy.py`；補齊 `schema.sql` `ON DELETE RESTRICT` 與依 `schema_migrations` 檢查遷移。
- R03：強化 `src/scheduling/contracts.py` 固定班（常態可用／不重複／不重疊／上限）、coverage 完整性／共用上限總和、特殊休診日排休、班型映射互斥檢核，並以結構化 `PydanticCustomError` 輸出可定位 422 錯誤；補上 `MODE_NOT_AVAILABLE` HTTP 422 測試。
- R04–R07：建立 `web/src/configuration.ts` 處理營業設定關閉時段聯動清理、班別／職務／員工刪除引用防呆，並依 `UI-REQ-012` 新增「早（A）／午（B）／晚（C）」快速啟用與自動產生／微調 `patternMapping`（以 `shiftId` 儲存）；`RoleSettings.tsx` 改為星期 × 班別表格並補上 `dailyDistinctMinimums`；`Settings.tsx` 改標題為「排班設定」、加入段落導覽、頁首錯誤摘要跳轉與唯讀暫固定預設；擴充 T05–T09 瀏覽器正負面案例。

備註（進度對齊）：倉庫中已包含 T10–T15 的初步草稿程式與測試（`MonthlyRequests.tsx`、`ModeSettings.tsx`、`calendar.py`、`rest.py`、`normal.py`、`validation.py` 等），但尚未完成規格邊界修補與完整驗收，維持 `[ ]` 待 Phase 3 逐項收尾後才勾選。

## T10 月排休及缺漏確認操作

- [ ] 完成

對應需求：UI-REQ-003、014、015、API-REQ-008、009、CPF-REQ-002、011、028

相依：09

描述：交付「月排休及缺漏確認操作」的可驗證功能，依需求與核准設計實作。

驗收條件：

- [ ] 支援全天與部分排休，顯示推導指定班及常態衝突。

- [ ] 未填名單先確認，確認後按無額外休假提供輸入。

RED 預期：休 AB 未推導 C、清除仍有指定班，或取消確認仍送出求解時失敗。

GREEN／REFACTOR：以必要實作通過上述行為，再整理程式並重跑受影響測試。

驗證：

- [ ] 規劃集中命令：uv run --locked python -m pytest tests/browser/test_requests.py -q

- [ ] 規劃前端命令：npm --prefix web run build；瀏覽器案例使用測試啟動的本機服務。

- [ ] 記錄首次有效失敗、通過及受影響回歸證據。

預計變更檔案：`web/src/MonthlyRequests.tsx`、`src/scheduling/api.py`、`src/scheduling/contracts.py`、`tests/browser/test_requests.py`

範圍：4 個檔案。

## T11 模式與預設設定操作

- [ ] 完成

對應需求：UI-REQ-009、016、019、API-REQ-013、CPF-REQ-013

相依：10

描述：交付「模式與預設設定操作」的可驗證功能，依需求與核准設計實作。

驗收條件：

- [ ] 可設定適用星期、AC、其他晚班、早班，AC 不重複計數。

- [ ] 暫固定參數無修改入口；時數達標型顯示未開放且不可選，繞過畫面亦被後端拒絕。

RED 預期：AC 一加其他晚班二被換算為四，或預設被畫面修改時失敗。

GREEN／REFACTOR：以必要實作通過上述行為，再整理程式並重跑受影響測試。

驗證：

- [ ] 規劃集中命令：uv run --locked python -m pytest tests/browser/test_mode.py -q

- [ ] 規劃前端命令：npm --prefix web run build；瀏覽器案例使用測試啟動的本機服務。

- [ ] 記錄首次有效失敗、通過及受影響回歸證據。

預計變更檔案：`web/src/ModeSettings.tsx`、`src/scheduling/contracts.py`、`tests/browser/test_mode.py`

範圍：3 個檔案。

## T12 日曆與原始意願展開

- [ ] 完成

對應需求：CPF-REQ-005、011、013、016、017、API-REQ-010

相依：04、10、11

描述：交付「日曆與原始意願展開」的可驗證功能，依需求與核准設計實作。

驗收條件：

- [ ] 逐日套用固定週模板、特殊休診與原始排休。

- [ ] 月外補齊遵從常態資料，保留實際月份識別。

RED 預期：截短月份使目標錯算或月外指派誤計月工時時失敗。

GREEN／REFACTOR：以必要實作通過上述行為，再整理程式並重跑受影響測試。

驗證：

- [ ] 規劃集中命令：uv run --locked python -m pytest tests/test_calendar.py tests/test_requests.py -q

- [ ] 記錄首次有效失敗、通過及受影響回歸證據。

預計變更檔案：`src/scheduling/calendar.py`、`src/scheduling/normalization.py`、`tests/test_calendar.py`、`tests/test_requests.py`

範圍：4 個檔案。

### 檢查點 CP04（T10–T12）

- [ ] 此組集中測試及相關整合檢查通過。

- [ ] 規格、設計、程式及證據一致，待定事項未被偷偷實作。

- [ ] 檢視已完成切片後再展開下一組。

## T13 容量與整日預排休計算

- [ ] 完成

對應需求：CPF-REQ-001、012、021、022、023、028

相依：12

描述：交付「容量與整日預排休計算」的可驗證功能，依需求與核准設計實作。

驗收條件：

- [ ] 按確認的容量與休假政策計算，餘額不當作已休。

- [ ] 隨機候選排除原意願及固定占用，失敗可重選。

RED 預期：十二小時缺額被補兩日，選到本人指定班日，或每節三小時時錯把全天／半日扣除改成六／三小時時失敗。

GREEN／REFACTOR：以必要實作通過上述行為，再整理程式並重跑受影響測試。

驗證：

- [ ] 規劃集中命令：uv run --locked python -m pytest tests/test_capacity.py tests/test_system_rest.py -q

- [ ] 記錄首次有效失敗、通過及受影響回歸證據。

預計變更檔案：`src/scheduling/capacity.py`、`src/scheduling/system_rest.py`、`tests/test_capacity.py`、`tests/test_system_rest.py`

範圍：4 個檔案。

## T14 合法正常班模型與獨立驗證

- [ ] 完成

對應需求：CPF-REQ-004、005、006、007、019、029

相依：03、12、13

描述：交付「合法正常班模型與獨立驗證」的可驗證功能，依需求與核准設計實作。

驗收條件：

- [ ] 滿足最低人力、上限、資格、時段、每日限制與可排日工作。

- [ ] 驗證器能抓出刻意篡改的非法班表。

RED 預期：任意全天 OFF 被接受或跨科同時出勤未被拒絕時失敗。

GREEN／REFACTOR：以必要實作通過上述行為，再整理程式並重跑受影響測試。

驗證：

- [ ] 規劃集中命令：uv run --locked python -m pytest tests/test_hard_constraints.py tests/test_validation.py -q

- [ ] 記錄首次有效失敗、通過及受影響回歸證據。

預計變更檔案：`src/scheduling/solver.py`、`src/scheduling/validation.py`、`tests/test_hard_constraints.py`、`tests/test_validation.py`

範圍：4 個檔案。

## T15 固定代班與停開整合

- [ ] 完成

對應需求：CPF-REQ-008、009、010

相依：14

描述：交付「固定代班與停開整合」的可驗證功能，依需求與核准設計實作。

驗收條件：

- [ ] 原人可出勤時固定，多候選代班留給完整公平性選擇。

- [ ] 不代班則職務停開，共用總需求保持；必要代班無人時無合法方案。

RED 預期：兒童停開誤扣共用總需求或移動可出勤固定人員時失敗。

GREEN／REFACTOR：以必要實作通過上述行為，再整理程式並重跑受影響測試。

驗證：

- [ ] 規劃集中命令：uv run --locked python -m pytest tests/test_substitution.py -q

- [ ] 記錄首次有效失敗、通過及受影響回歸證據。

預計變更檔案：`src/scheduling/normalization.py`、`src/scheduling/solver.py`、`src/scheduling/validation.py`、`tests/test_substitution.py`

範圍：4 個檔案。

### 檢查點 CP05（T13–T15）

- [ ] 此組集中測試及相關整合檢查通過。

- [ ] 規格、設計、程式及證據一致，待定事項未被偷偷實作。

- [ ] 檢視已完成切片後再展開下一組。

## T16 完整十九分量最佳化

- [ ] 完成

對應需求：CPF-REQ-013、014、015、017、018、020、027、029

相依：02、03、15

描述：交付「完整十九分量最佳化」的可驗證功能，依需求與核准設計實作。

驗收條件：

- [ ] 依完整分量逐層求解並與獨立評分比對。

- [ ] 共用時間預算、保留合法可行解，證明範圍不超出已固定預排休。

- [ ] 全部同分後才比較週六配對。

RED 預期：低順位抵銷高順位、每層重設時限或把局部最優標為整體最優時失敗。

GREEN／REFACTOR：以必要實作通過上述行為，再整理程式並重跑受影響測試。

驗證：

- [ ] 規劃集中命令：uv run --locked python -m pytest tests/test_lexicographic.py tests/test_solver_status.py -q

- [ ] 記錄首次有效失敗、通過及受影響回歸證據。

預計變更檔案：`src/scheduling/solver.py`、`src/scheduling/scoring.py`、`tests/test_lexicographic.py`、`tests/test_solver_status.py`

範圍：4 個檔案。

## T17 回補規則整合

- [ ] 完成

對應需求：CPF-REQ-024、025、026、API-REQ-011

相依：16

描述：交付「回補規則整合」的可驗證功能，依需求與核准設計實作。

驗收條件：

- [ ] 凍結正常快照，只補系統預排休日的允許職務。

- [ ] 雙節優先，每次補完依最新總工時重排；無法補滿保留休假。

RED 預期：持續只比較第一輪工時，或回補改寫正常分數時失敗。

GREEN／REFACTOR：以必要實作通過上述行為，再整理程式並重跑受影響測試。

驗證：

- [ ] 規劃集中命令：uv run --locked python -m pytest tests/test_extra_shifts.py -q

- [ ] 記錄首次有效失敗、通過及受影響回歸證據。

預計變更檔案：`src/scheduling/extra_shifts.py`、`src/scheduling/validation.py`、`tests/test_extra_shifts.py`

範圍：3 個檔案。

## T18 非同步執行與版本保存

- [ ] 完成

對應需求：API-REQ-003、004、010、011、012、UI-REQ-005

相依：05、17

描述：交付「非同步執行與版本保存」的可驗證功能，依需求與核准設計實作。

驗收條件：

- [ ] 取得 runId 後可查詢進度，保存固定輸入與正常／最終結果。

- [ ] 重排不改舊版；中斷、未取得解與證明無解可辨識。

- [ ] 排隊訊息、正常／最終快照、報告均沿用原 workspaceId；跨範圍發布或存取被拒絕。

RED 預期：修改設定污染執行快照、重複認領同一工作，或重啟將中斷工作標成功時失敗。

GREEN／REFACTOR：以必要實作通過上述行為，再整理程式並重跑受影響測試。

驗證：

- [ ] 規劃集中命令：uv run --locked python -m pytest tests/test_runs.py -q

- [ ] 記錄首次有效失敗、通過及受影響回歸證據。

預計變更檔案：`src/scheduling/application.py`、`src/scheduling/jobs.py`、`src/scheduling/repository.py`、`src/scheduling/api.py`、`tests/test_runs.py`

範圍：5 個檔案。

### 檢查點 CP06（T16–T18）

- [ ] 此組集中測試及相關整合檢查通過。

- [ ] 規格、設計、程式及證據一致，待定事項未被偷偷實作。

- [ ] 檢視已完成切片後再展開下一組。

## T19 月份班表功能切片

- [ ] 完成

對應需求：UI-REQ-004、010、017、020、API-REQ-010

相依：18

描述：交付「月份班表功能切片」的可驗證功能，依需求與核准設計實作。

驗收條件：

- [ ] 日期為列、員工為欄，正兼職分組且表頭固定。

- [ ] 同格職務分色，來源底色、職務停開列的 OFF／單節符號符合設計；兼職欄空白唯讀。

RED 預期：表格轉置、捲動失去日期或整格文字誤著紅時失敗。

GREEN／REFACTOR：以必要實作通過上述行為，再整理程式並重跑受影響測試。

驗證：

- [ ] 規劃集中命令：uv run --locked python -m pytest tests/browser/test_schedule.py -q

- [ ] 規劃前端命令：npm --prefix web run build；瀏覽器案例使用測試啟動的本機服務。

- [ ] 記錄首次有效失敗、通過及受影響回歸證據。

預計變更檔案：`web/src/ScheduleGrid.tsx`、`web/src/ResultsPage.tsx`、`tests/browser/test_schedule.py`

範圍：3 個檔案。

## T20 正常與最終報告資料

- [ ] 完成

對應需求：UI-REQ-018、API-REQ-011、012

相依：18

描述：交付「正常與最終報告資料」的可驗證功能，依需求與核准設計實作。

驗收條件：

- [ ] 報告引用同版快照，正常／回補／總工時及正式達成率正確。

- [ ] 週目標差額、單節明細及缺額可重算一致。

RED 預期：回補灌入正式正常達成率或月外日期灌入月工時時失敗。

GREEN／REFACTOR：以必要實作通過上述行為，再整理程式並重跑受影響測試。

驗證：

- [ ] 規劃集中命令：uv run --locked python -m pytest tests/test_reporting.py -q

- [ ] 規劃前端命令：npm --prefix web run build；瀏覽器案例使用測試啟動的本機服務。

- [ ] 記錄首次有效失敗、通過及受影響回歸證據。

預計變更檔案：`src/scheduling/reporting.py`、`src/scheduling/templates/report.html`、`web/src/ReportPage.tsx`、`tests/test_reporting.py`

範圍：4 個檔案。

## T21 PDF 報告交付

- [ ] 完成

對應需求：UI-REQ-018、API-REQ-012

相依：20

描述：交付「PDF 報告交付」的可驗證功能，依需求與核准設計實作。

驗收條件：

- [ ] 網頁可下載所選同版 PDF，保留中文及表格內容。

- [ ] 渲染逐頁檢查分頁、文字及底色，不只驗證檔案存在。

RED 預期：下載到其他版本或 PDF 缺中文／表格內容時失敗。

GREEN／REFACTOR：以必要實作通過上述行為，再整理程式並重跑受影響測試。

驗證：

- [ ] 規劃集中命令：uv run --locked python -m pytest tests/test_pdf.py tests/browser/test_report_download.py -q

- [ ] 記錄首次有效失敗、通過及受影響回歸證據。

預計變更檔案：`src/scheduling/pdf.py`、`src/scheduling/api.py`、`tests/test_pdf.py`、`tests/browser/test_report_download.py`

範圍：4 個檔案。

### 檢查點 CP07（T19–T21）

- [ ] 此組集中測試及相關整合檢查通過。

- [ ] 規格、設計、程式及證據一致，待定事項未被偷偷實作。

- [ ] 檢視已完成切片後再展開下一組。

## T22 選擇寄送報告

- [ ] 完成

對應需求：UI-REQ-006、API-REQ-005、012

相依：21

描述：交付「選擇寄送報告」的可驗證功能，依需求與核准設計實作。

驗收條件：

- [ ] 點選後寄送指定版本表格內文與 PDF，狀態分別記錄。

- [ ] 以受控郵件替身驗證收件人、版本、附件及重複請求行為。

RED 預期：內文與附件版本不同、重複請求寄送兩次，或 SMTP 不確定結果被自動重寄時失敗。

GREEN／REFACTOR：以必要實作通過上述行為，再整理程式並重跑受影響測試。

驗證：

- [ ] 規劃集中命令：uv run --locked python -m pytest tests/test_mail.py tests/browser/test_report_email.py -q

- [ ] 規劃前端命令：npm --prefix web run build；瀏覽器案例使用測試啟動的本機服務。

- [ ] 記錄首次有效失敗、通過及受影響回歸證據。

預計變更檔案：`src/scheduling/mail.py`、`src/scheduling/api.py`、`web/src/ReportPage.tsx`、`tests/test_mail.py`、`tests/browser/test_report_email.py`

範圍：5 個檔案。

## T23 歷次版本查閱

- [ ] 完成

對應需求：UI-REQ-005、API-REQ-004

相依：19、20

描述：交付「歷次版本查閱」的可驗證功能，依需求與核准設計實作。

驗收條件：

- [ ] 可回看目前工作空間同月各次輸入、班表及報告，無法用其他範圍的資源 ID 取得資料。

- [ ] 新設定保存、重排及重啟後舊版仍可查，下載寄送均跟隨選定版本。

RED 預期：選舊版卻顯示新版或重啟遺失歷史時失敗。

GREEN／REFACTOR：以必要實作通過上述行為，再整理程式並重跑受影響測試。

驗證：

- [ ] 規劃集中命令：uv run --locked python -m pytest tests/browser/test_history.py -q

- [ ] 規劃前端命令：npm --prefix web run build；瀏覽器案例使用測試啟動的本機服務。

- [ ] 記錄首次有效失敗、通過及受影響回歸證據。

預計變更檔案：`web/src/RunHistory.tsx`、`web/src/ResultsPage.tsx`、`src/scheduling/api.py`、`tests/browser/test_history.py`

範圍：4 個檔案。

## T24 診所參數端到端驗收

- [ ] 完成

對應需求：全部 CPF／UI／API 需求

相依：06–23；診所實際資料補齊

描述：交付「診所參數端到端驗收」的可驗證功能，依需求與核准設計實作。

驗收條件：

- [ ] 以核准實際參數完成設定、儲存、排班、驗證、班表與 PDF／受控寄信流程。

- [ ] 逐需求記錄證據，所有必要硬條件通過，未達軟目標可解釋。

- [ ] 執行完整回歸及前端建置，未核准參數不得當作實際資料。

RED 預期：需求與結果矛盾須由獨立檢核抓出，不能只要求求解器回傳成功。

GREEN／REFACTOR：以必要實作通過上述行為，再整理程式並重跑受影響測試。

驗證：

- [ ] 規劃集中命令：uv run --locked python -m pytest tests/test_clinic_acceptance.py tests/browser/test_clinic_flow.py -q

- [ ] 記錄首次有效失敗、通過及受影響回歸證據。

預計變更檔案：`tests/fixtures/clinic_profile.json`、`tests/test_clinic_acceptance.py`、`tests/browser/test_clinic_flow.py`、`docs/specs/clinic-profile.md`

範圍：4 個檔案。

### 檢查點 CP08（T22–T24）

- [ ] 此組集中測試及相關整合檢查通過。

- [ ] 規格、設計、程式及證據一致，待定事項未被偷偷實作。

- [ ] 檢視已完成切片後再展開下一組。

## 本機整合進度（2026-11-18）

| 任務 | 實際執行證據與剩餘範圍 |
|---|---|
| T10 | Chrome 初次缺個人月排休控制。已可輸入特殊休診、全天及部分排休、提交狀態；人工休 AB 顯示指定 C 及常態衝突，清除後回到系統安排。後端拒絕衝突並提供 staffId、date、shiftId。缺漏確認與實際 run 仍待整合。 |
| T11 | Chrome 初次缺禁用選項。現可設定適用星期及三種週目標，AC 1 加其他晚班 2 顯示總晚班 3，時數達標型禁用。需以正式月模型驗證設定班型映射。 |
| T12 | 初次展開未產生日期、未拒絕衝突。已驗證 2027-03 補至 02-28 和 04-03、額外休診、原始休假與指定班。月外統計的排除留月模型交叉驗證。 |
| T13 | 首次無個人容量。人工案例驗證營業但本人整天常態不可排計零、本人週二不可排不影響他人、12 小時缺額只安排 1 日且保留 4 小時、可重現種子及排除占用日。跨嘗試重選與時間預算尚待串接。 |
| T14–15 | 可行性入口與獨立檢查已通過共用三人、正兼職、任意 OFF、重複指派、停開及代班案例。測試位於 tests/test_hard_constraints.py。月模型尚未整合週目標與完整十九順位。 |
| T16–24 | 待正式月求解、回補、不可變結果、歷史、報告、PDF、受控郵件與診所實際資料驗收。 |

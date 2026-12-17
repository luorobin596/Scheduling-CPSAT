# Proposal

## Why

現行系統僅支援本機單一 `LOCAL` 工作空間，且將整個月份的營業設定、員工與排休合併成單一 `configuration_versions` 版本，導致換月重排時常態診所參數難以直接沿用、多人或多診所無法隔離資料，也無法提供「免登入即時試排、關頁即清除」的公開網站體驗。導入 Google OAuth 2.0 登入與「診所設定／當月排休／排班版本」三層分離儲存，能讓已登入管理者在跨月排班時自動套用常態設定並專注填寫當月排休，同時讓未登入訪客在不留存任何資料庫紀錄的前提下完整檢視班表與報告。

## What Changes

- **Google OAuth 2.0 登入與登出入口（右上角主導覽列）**：
  - 頁面右上方提供「使用 Google 帳號登入」按鈕；登入完成後該按鈕轉為「登出」（並顯示目前登入帳號識別）。
  - 採用 OAuth 2.0 Authorization Code + PKCE + `state` 防偽流程，伺服器端建立簽章與 `HttpOnly` Session Cookie；每個 Google 帳號對應唯一一個診所工作空間（`ACCOUNT`），資料嚴格隔離。
- **BREAKING — 登入狀態三層分離資料庫儲存（取代單一月份整包設定覆蓋）**：
  - **診所設定參數（排除當月排休與特殊休診外之常態設定）**：每個工作空間只保存 **1 份**；每次儲存直接覆寫（`UPSERT`）。
  - **當月排休（含當月特殊全院休診 `closedDates` 與員工 `requests`）**：每個工作空間每月保存 **1 份**；每次儲存直接覆寫（`UPSERT`）。
  - **當月排班版本（`runs`、`run_results`、`reports`）**：每個工作空間每月可保存 **多份**；每次產生新班表即新增一筆版本，並凍結該次合成之完整輸入快照，確保後續覆寫診所設定或排休不影響既有歷史班表與報告。
- **登入狀態排班設定頁操作流程（凍結保護與自動跳轉）**：
  - 登入後進入排班設定頁自動載入已保存的診所設定參數並預設凍結（唯讀／鎖定）所有診所設定輸入控制項，同時自動捲動／跳轉至「當月排休」區塊。
  - 若該診所設定尚未首次保存（新註冊帳號），預設進入可編輯狀態以便建立初始設定。
  - 提供「編輯設定」按鈕解鎖所有凍結的診所設定輸入框，點擊後按鈕改為「完成編輯」；點擊「完成編輯」即驗證並直接覆寫資料庫中的診所設定參數並重新鎖定。
  - 當月排休欄位在登入狀態下預設可編輯：若當月尚未有已保存排休／排班紀錄，則預設空白；若當月已有紀錄，則載入已保存的當月排休。
  - 點擊「開始排班」時依序執行：若使用者尚未點擊「完成編輯」（仍處於編輯設定狀態），先驗證並覆寫儲存診所設定參數 → 再覆寫儲存當月排休設定（若有變更或尚未建立）→ 套用當月排休進入排班（仍保留未填意願確認流程）。
- **BREAKING — 未登入訪客零持久化暫存模式**：
  - 未登入狀態下不讀取亦不寫入資料庫中的任何診所設定、當月排休、排班版本或報告。
  - 訪客可直接編輯所有欄位並按下「開始排班」，系統透過伺服器端記憶體暫存（綁定單一瀏覽器分頁之 `sessionStorage` 暫存工作階段識別）執行求解與報告產生，完成後可檢視完整月班表與網頁報告（含瀏覽器列印／另存 PDF）。
  - 關閉該分頁／網頁後，前端 `sessionStorage` 自動清除並通知後端釋放記憶體暫存資料（另設閒置逾時回收），重新開啟網頁不會還原先前設定、排休、班表或報告。

### 與現行規格之衝突與明確假設（供審閱確認）

1. **與既有 `API-REQ-006`／`UI-REQ-008`（整包月份版本化）之變更**：現行本機版每次保存建立不可變 `configuration_versions`；本變更將持久化模式調整為「1 份覆寫式診所設定 + 每月 1 份覆寫式當月排休 + 每次排班凍結快照新增 1 份排班版本」。既有歷史班表仍保留完整凍結輸入快照以維持 `API-REQ-004` 與 `UI-REQ-005` 可追溯性。
2. **特殊全院休診（`period.closedDates`）歸屬**：因特殊休診具明確月份日期，歸類於「當月排休／月份參數」表，使診所設定參數保持跨月通用。
3. **登入進入 `/settings` 之預設月份**：未帶 `?month=` 參數時預設為下個月（`n+1`，以 `Asia/Taipei` 計算之 `YYYY-MM`），使自動載入該月排休並跳轉至「當月排休」得以立即生效。
4. **未登入訪客與郵件寄送（`UI-REQ-006`）**：因訪客不寫入資料庫且無持久寄送稽核紀錄，未登入訪客僅開放檢視班表、網頁報告與瀏覽器列印／另存 PDF，不開放資料庫持久化寄送，並提示登入後使用。
5. **既有本機單人模式與測試相容性**：未配置 Google OAuth 憑證時仍可啟動伺服器供訪客使用，並透過可注入之測試 OAuth Provider 支援離線自動化測試；原 `LOCAL` 相關 API 與測試將一併評估移轉或保留相容層（詳見 `design.md`）。

### 明確排除範圍（Out of Scope）

- 同診所多管理者共用帳號、權限角色分級或跨帳號班表分享（仍維持 1 帳號 = 1 診所）。
- 員工自行登入填寫排休（`FUT-006`）。
- Google 以外之第三方 OAuth 提供者或自建密碼登入。
- 正式雲端主機、網域與 HTTPS 反向代理部署上線驗收（`FUT-005`、`FUT-008` 另案驗收）。

## Capabilities

### New Capabilities

- `user-auth`: Google OAuth 2.0 帳號登入與登出、伺服器端 Session 驗證、帳號與診所工作空間 1:1 隔離，以及未登入訪客之分頁級記憶體暫存工作階段與關頁清除機制。

### Modified Capabilities

- `configuration-ui`: 新增右上角 Google 登入／登出按鈕；調整設定頁流程為登入自動載入凍結診所設定、「編輯設定／完成編輯」切換、自動跳轉當月排休、當月排休預設空白或載入已存值、「開始排班」依序自動覆寫儲存，以及未登入訪客零持久化操作（更新 `UI-REQ-008`、`UI-REQ-014` 並新增對應需求）。
- `schedule-data`: 新增三層分離資料庫模型（`clinic_settings` 單筆覆寫、`monthly_leaves` 按月單筆覆寫、`runs` 新增版本並凍結合成快照），調整工作空間型別支援 `ACCOUNT` 與 `LOCAL`，更新 `API-REQ-003`、`API-REQ-004`、`API-REQ-006`。
- `scheduling-service`: 支援登入工作空間持久化執行與未登入訪客記憶體暫存執行（零 SQLite 寫入、關頁／逾時清除）、所有 API 依登入 Session 或訪客暫存工作階段隔離存取，更新 `API-REQ-009`、`API-REQ-005` 並新增工作階段執行需求。
- `schedule-view`: 區分登入檢視本帳號歷次版本與未登入僅檢視當次分頁暫存版本；未登入時維持完整班表與報告檢視／列印 PDF，並停用持久化寄送，更新 `UI-REQ-005`、`UI-REQ-006`。
- `release-scope`: 更新 `FUT-007 註冊診所與一次性訪客` 之落地狀態與未定項目邊界。

## Impact

- **資料庫與後端儲存**：新增 `src/scheduling/schema_v4.sql`（`users`、`auth_sessions`、`clinic_settings`、`monthly_leaves` 及調整 `workspaces`/`runs` 結構）、擴充 `src/scheduling/repository.py`、新增 `src/scheduling/auth.py` 與 `src/scheduling/ephemeral.py`（訪客記憶體暫存執行與報告儲存）。
- **後端 API 與執行器**：更新 `src/scheduling/api.py`（新增 `/api/auth/*`、`/api/clinic-settings`、`/api/monthly-leaves`、`/api/guest/*` 並套用工作空間存取控制）、`src/scheduling/runner.py`、`src/scheduling/report_service.py`（支援可插拔儲存層或訪客暫存執行協調）。
- **依賴與環境變數**：後端需新增 HTTP OAuth Token 交換呼叫（沿用 `httpx` 或標準庫 `urllib`，不需龐大框架）；新增環境變數 `GOOGLE_CLIENT_ID`、`GOOGLE_CLIENT_SECRET`、`GOOGLE_REDIRECT_URI`（或公開基底網址）、`SESSION_SECRET`、`COOKIE_SECURE`。
- **前端介面**：更新 `web/src/App.tsx`（登入狀態 Context、右上角 Google 登入／登出按鈕與訪客工作階段管理）、`web/src/Settings.tsx`（凍結狀態、「編輯設定／完成編輯」、自動跳轉當月排休、分離載入與「開始排班」依序儲存／訪客直排）、`web/src/RunStatus.tsx`、`web/src/ScheduleView.tsx`、`web/src/ReportDeliveryPanel.tsx` 與各設定子元件之唯讀／鎖定支援。
- **自動化測試與文件**：新增 OAuth／隔離／分離儲存／訪客零持久化之 pytest 與 Playwright E2E 測試；同步調整既有 API／E2E 測試並更新 `ARCHITECTURE.md`、`DESIGN.md`、`PLAN.md`。

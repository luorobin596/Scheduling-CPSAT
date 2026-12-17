# Tasks

## 1. 資料庫遷移與分離儲存契約

- [x] 1.1 新增 `src/scheduling/schema_v4.sql` 並於 `src/scheduling/repository.py` 註冊版本 4 遷移（擴充 `workspaces.kind IN ('LOCAL','ACCOUNT')`、建立 `users`、`auth_sessions`、`clinic_settings`、`monthly_leaves`，並將 `runs.configuration_id` 調整為可空），新增單元測試驗證從 `v1–v3` 含既有資料之 SQLite 檔升級至 `v4` 後通過 `PRAGMA foreign_key_check` 且舊資料完整可讀（`uv run pytest tests/test_split_storage.py -k schema_v4`）。
- [x] 1.2 於 `src/scheduling/contracts.py` 拆分 `ClinicSettingsPayload`（排除 `period` 與 `requests` 之常態診所設定）與 `MonthlyLeavePayload`（`month`、`closedDates`、`requests`）及合成 `Configuration` 工具，新增契約單元測試確認跨段驗證與 `REQUEST_AVAILABILITY_CONFLICT` 推導衝突檢核維持原語義（`uv run pytest tests/test_split_storage.py -k contract`）。
- [x] 1.3 於 `src/scheduling/repository.py` 實作 `get_clinic_settings`、`upsert_clinic_settings`（單筆直接覆寫並延續 `staff_registry` 編號配發）、`get_monthly_leave`、`upsert_monthly_leave`（按 `(workspace_id, month)` 單筆直接覆寫）及 `create_run_from_split_storage`（合成凍結 `input_json` 新增排班版本），並新增單元測試驗證診所設定僅保留 1 份、當月排休每月僅保留 1 份、同月多次排班新增多份版本且歷史快照不受後續覆寫影響（`uv run pytest tests/test_split_storage.py`）。

## 2. Google OAuth 2.0 認證、Session 與帳號隔離

- [x] 2.1 新增 `src/scheduling/auth.py`，實作 Google OAuth 2.0 Authorization Code + PKCE (`S256`) + 單次消耗 `state` 防偽、`GoogleOAuthClient` 抽象介面（含正式環境環境變數讀取與 `FakeGoogleOAuthClient` 測試替身）、`users` ↔ `workspaces(kind='ACCOUNT')` 1:1 建立與查詢，以及 SHA-256 雜湊儲存之 `auth_sessions` 簽發／驗證／撤銷，並以單元測試驗證 `state` 偽造拒絕、PKCE 驗證與登出即時撤銷（`uv run pytest tests/test_auth.py -k unit`）。
- [x] 2.2 於 `src/scheduling/api.py` 新增 `GET /api/auth/google/login`、`GET /api/auth/google/callback`、`GET /api/auth/me` 與 `POST /api/auth/logout`（設定 `HttpOnly; SameSite=Lax` 與條件式 `Secure` Cookie），並加入請求工作空間解析依賴；新增 API 測試覆蓋完整登入導向回呼、查詢 `/api/auth/me`、登出清除 Cookie，以及帳號甲／帳號乙跨工作空間存取 `runId`/`reportId`/`deliveryId` 回傳 404 隔離（`uv run pytest tests/test_auth.py`）。

## 3. 分離儲存 API 與未登入訪客記憶體暫存執行

- [x] 3.1 新增 `src/scheduling/ephemeral.py` 實作執行緒安全之 `EphemeralGuestStore`（依分頁 `X-Guest-Session-Id` 隔離、零 SQLite 寫入、支援排班工作佇列／進度／檢查點／驗證發布／網頁報告與閒置 TTL 及最大工作階段數回收），並新增單元測試驗證關頁清除、逾時淘汰與跨訪客分頁隔離（`uv run pytest tests/test_guest_ephemeral.py -k store`）。
- [x] 3.2 調整 `src/scheduling/runner.py` 與 `src/scheduling/report_service.py` 支援依工作來源操作 SQLite `Repository` 或 `EphemeralGuestStore`，確保訪客與已登入工作共用相同 `spawn` 求解子行程、獨立驗證器與凍結 HTML 報告渲染，並於清除進行中訪客工作階段時中止其求解子行程；以單元測試驗證訪客完整求解發布後 SQLite 資料表零新增列（`uv run pytest tests/test_guest_ephemeral.py -k runner`）。
- [x] 3.3 於 `src/scheduling/api.py` 實作已登入專用 `/api/clinic-settings`（GET/PUT）、`/api/monthly-leaves`（GET/PUT）、分離儲存 `POST /api/runs`，以及未登入訪客專用 `POST /api/guest/runs`、`POST /api/guest/session/clear`；將 `GET /api/runs*`、`POST /api/runs/{id}/report`、`GET /api/reports/{id}` 依 Session 或 `X-Guest-Session-Id` 分流，並對未登入呼叫 `/api/reports/{id}/deliveries` 回傳 401；同步更新既有 API 測試輔助登入並驗證全數 API 測試通過（`uv run pytest tests/test_auth.py tests/test_split_storage.py tests/test_guest_ephemeral.py tests/test_api.py tests/test_runs_api.py tests/test_reports_api.py tests/test_deliveries_api.py`）。

## 4. 前端頁首登入／登出與設定頁凍結／跳轉／訪客流程

- [x] 4.1 新增 `web/src/auth.tsx`（`AuthProvider`、`/api/auth/me` 載入、分頁級 `sessionStorage` 產生 `guestSessionId` 與 `pagehide` 自動呼叫 `sendBeacon("/api/guest/session/clear")`）並更新 `web/src/App.tsx`，於頂部導覽列右上方呈現「使用 Google 帳號登入」／登入後轉為「登出」按鈕與帳號識別；執行 `npm --prefix web run build` 確認 TypeScript 型別與建置零錯誤。
- [x] 4.2 更新 `web/src/Settings.tsx` 與相關設定元件支援診所設定凍結／解鎖狀態：已登入自動載入診所設定並預設凍結（首次無設定時維持可編輯）、提供「編輯設定」↔「完成編輯」覆寫儲存、進入設定頁自動捲動聚焦至 `#section-requests`（「當月排休」）、未排班月份排休預設空白／已有紀錄月份載入可編輯排休、點擊「開始排班」依序儲存未完成編輯之診所設定 → 覆寫當月排休（若有變更）→ 啟動排班（含未填意願確認）；未登入訪客改採同分頁 `sessionStorage` 草稿直接呼叫 `POST /api/guest/runs`；新增 Playwright E2E 測試驗證上述登入與訪客全部互動路徑（`npm --prefix web run build && uv run pytest tests/test_browser_auth_and_split_storage.py`）。

## 5. 班表版本頁、訪客報告檢視、文件同步與全套回歸

- [x] 5.1 更新 `web/src/RunStatus.tsx`、`web/src/ScheduleView.tsx` 與 `web/src/ReportDeliveryPanel.tsx`：於請求附帶 `X-Guest-Session-Id`（訪客模式）、訪客透過 `fetch` + `Blob` URL 開啟網頁報告與瀏覽器列印／另存 PDF 並隱藏／停用資料庫郵件寄送且提示登入；已登入模式維持跨次登入查閱歷次版本與寄送功能；以 Playwright E2E 驗證訪客關頁重開清空班表與報告、已登入登出重登保留歷史版本且舊版快照不受覆寫影響（`npm --prefix web run build && uv run pytest tests/test_browser_auth_and_split_storage.py`）。
- [x] 5.2 更新 `ARCHITECTURE.md`、`DESIGN.md` 與 `PLAN.md` 同步反映 Google OAuth 2.0 模組、三層分離資料表、訪客記憶體暫存執行路徑與最新前端頁首／設定流程，並確認文件連結與目錄樹一致。
- [x] 5.3 調整既有瀏覽器回歸測試（`tests/test_browser_e2e.py` 等）對齊登入／訪客模式並執行完整非 fuzz 測試套件與前端建置驗證零回歸（`npm --prefix web run build && uv run pytest -m "not staffing_certified and not staffing_fuzz"`）。

## Workflow follow-up

- 確認實作完成、全套測試通過且完成審查後，依專案流程歸檔 `2026-12-17-google-oauth-and-split-storage` 並同步回主規格。

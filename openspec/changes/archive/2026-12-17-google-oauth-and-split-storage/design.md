# Design

## Context

現行系統（見 `ARCHITECTURE.md` 與 `proposal.md`）以 FastAPI + SQLite + React SPA 運作，所有 API（`src/scheduling/api.py`）皆固定綁定單一 `LOCAL_WORKSPACE`，並以整包月份版本（`configuration_versions` + `configuration_heads`）保存設定。背景執行器（`src/scheduling/runner.py`）與報告服務（`src/scheduling/report_service.py`）目前直接讀寫 SQLite 的 `runs`、`run_results`、`reports` 與 `deliveries` 資料表；前端 `web/src/App.tsx` 採原生 `history.pushState` 路由，頁首右側顯示固定文字「本機工作空間」，`web/src/Settings.tsx` 需先手動選月、按下「儲存全部設定」後才可「執行排班」。

本設計說明如何導入 Google OAuth 2.0 帳號認證、三層分離資料庫儲存（診所設定／當月排休／排班版本）以及未登入訪客零持久化記憶體暫存執行，同時維持獨立驗證器、凍結快照可重現性與無外部網路相依的自動化測試能力。

## Goals / Non-Goals

**Goals:**
- 以安全且最小相依的方式實作 Google OAuth 2.0 Authorization Code + PKCE + 伺服器端 Session Cookie，確保 1 Google 帳號 = 1 診所工作空間且跨帳號零外洩。
- 在 SQLite `schema_v4.sql` 建立三層分離資料表（`clinic_settings` 單筆覆寫、`monthly_leaves` 每月單筆覆寫、`runs` 新增多筆版本並凍結合成 `input_json` 快照），讓既有歷史版本查閱與獨立驗證邏輯完全沿用。
- 以統一的執行儲存介面協調「已登入 SQLite 執行」與「未登入訪客記憶體暫存執行」，確保訪客零 SQLite 寫入、支援完整月班表與網頁報告／瀏覽器列印 PDF，並於關頁或閒置逾時徹底釋放記憶體。
- 在前端實作右上角 Google 登入／登出按鈕、登入自動載入凍結診所設定、「編輯設定／完成編輯」切換、進入設定頁自動跳轉「當月排休」、「開始排班」依序自動覆寫儲存與訪客分頁暫存體驗。

**Non-Goals:**
- 不實作同診所多管理者權限控管、跨帳號資料分享或員工自填排休（`FUT-006`）。
- 不更換資料庫引擎（維持 SQLite；雲端資料庫與 HTTPS 代理部署仍依 `FUT-002`、`FUT-005`、`FUT-008` 另案驗收）。
- 不修改 CP-SAT 舒適公平型排班算法、19 層公平性順位或獨立驗證規則。

## Decisions

### D1. Google OAuth 2.0 驗證流程與伺服器端 Session（`src/scheduling/auth.py`）

- **選擇**：後端實作標準 OAuth 2.0 Authorization Code Flow + PKCE (`S256`) + `state` CSRF 防護，搭配伺服器端持久化 `auth_sessions` 資料表與不透明高熵 Token Cookie（`scheduling_session`，資料庫僅存 SHA-256 雜湊 `token_hash`）。
- **API 路由**：
  - `GET /api/auth/google/login`：產生 `state` 與 PKCE `code_verifier`/`code_challenge`（暫存於伺服器端具 10 分鐘 TTL 且一次消耗之記憶體表），重導向至 Google 授權頁（`scope=openid email profile`）。
  - `GET /api/auth/google/callback`：驗證 `state`、以 `code` + `code_verifier` 向 Google Token 端點交換權杖並取得經認證之 `sub`、`email`、`name`；依 `google_sub` 查詢或建立 `workspaces(kind='ACCOUNT')` 與 `users` 紀錄；簽發新 Session，設定 `HttpOnly; SameSite=Lax; Path=/`（於 HTTPS 或 `COOKIE_SECURE=1` 時加 `Secure`）Cookie 並 302 導回 `/settings`。
  - `GET /api/auth/me`：回傳 `{authenticated, oauthConfigured, user: {userId, email, name, workspaceId} | null}`。
  - `POST /api/auth/logout`：撤銷伺服器端 `auth_sessions`（設定 `revoked_at`）並清除 Cookie。
- **可測試性抽象**：定義 `GoogleOAuthClient` 介面；正式環境使用 `httpx`（或標準庫 `urllib`）呼叫 Google OAuth 端點並從環境變數讀取 `GOOGLE_CLIENT_ID`、`GOOGLE_CLIENT_SECRET`、`GOOGLE_REDIRECT_URI`、`COOKIE_SECURE`；測試環境可於 `create_app(oauth_client=FakeGoogleOAuthClient(...))` 注入離線假提供者，讓 pytest 與 Playwright 完整驗證登入、重導、跨帳號隔離與登出而不碰外網。
- **替代方案評估**：
  - *前端直連 Google Identity Services (GIS) 傳 `id_token` 至後端*：需額外引入前端第三方腳本且易受瀏覽器第三方 Cookie / 內容阻擋影響，且較難在離線 Playwright 測試重現完整重導流程；後端 Authorization Code + PKCE 更符合網站安全標準且完全不需載入第三方前端 SDK。
  - *無狀態 JWT Cookie*：無法在「登出」時立即強制撤銷已簽發 Cookie；伺服器端 `auth_sessions` 表可立即撤銷並支援過期清理。

### D2. SQLite `schema_v4.sql` 三層分離儲存與相容遷移

- **選擇**：新增遷移版本 4（`src/scheduling/schema_v4.sql`），於單一交易內完成以下變更：
  1. **擴充 `workspaces.kind`**：支援 `CHECK(kind IN ('LOCAL', 'ACCOUNT'))`（透過 SQLite 安全重建表模式並執行 `PRAGMA foreign_key_check` 確認既有外鍵完整）。
  2. **新增 `users` 與 `auth_sessions`**：
     - `users(id PRIMARY KEY, google_sub UNIQUE NOT NULL, email NOT NULL, name, picture_url, workspace_id UNIQUE NOT NULL REFERENCES workspaces(id) ON DELETE RESTRICT, created_at NOT NULL, updated_at NOT NULL)`
     - `auth_sessions(id PRIMARY KEY, token_hash UNIQUE NOT NULL, user_id NOT NULL REFERENCES users(id) ON DELETE CASCADE, workspace_id NOT NULL REFERENCES workspaces(id) ON DELETE RESTRICT, created_at NOT NULL, expires_at NOT NULL, revoked_at)`
  3. **新增 `clinic_settings`（每工作空間唯一 1 份、直接覆寫）**：
     - `clinic_settings(workspace_id PRIMARY KEY REFERENCES workspaces(id) ON DELETE RESTRICT, schema_version NOT NULL, policy_version NOT NULL, content_json NOT NULL CHECK(json_valid(content_json)), content_hash NOT NULL, updated_at NOT NULL)`
     - `content_json` 包含 `{"clinicSettings": <ClinicSettingsPayload>, "effectivePolicy": <effective_policy>}`；每次儲存以 `INSERT ... ON CONFLICT(workspace_id) DO UPDATE` 直接覆寫。
     - 員工編號配發沿用 `staff_registry(workspace_id, staff_id, employee_number)`，確保同一診所重複覆寫診所設定時既有人員編號不跳號、新增人員穩定配發新號。
  4. **新增 `monthly_leaves`（每工作空間每月唯一 1 份、直接覆寫）**：
     - `monthly_leaves(workspace_id NOT NULL REFERENCES workspaces(id) ON DELETE RESTRICT, month NOT NULL, content_json NOT NULL CHECK(json_valid(content_json)), content_hash NOT NULL, updated_at NOT NULL, PRIMARY KEY(workspace_id, month))`
     - `content_json` 包含 `{"closedDates": [...], "requests": [...]}`；每次儲存以 `INSERT ... ON CONFLICT(workspace_id, month) DO UPDATE` 直接覆寫。
  5. **解除 `runs.configuration_id` 對 `configuration_versions` 之強制非空外鍵**：
     - 調整 `runs.configuration_id` 為可空（`NULL` 表示由三層分離儲存於排班當下直接合成凍結 `input_json`，不寫入冗餘的 `configuration_versions` 版本列），保留既有 `runs.input_json`、`runs.input_hash`、`run_results`、`reports`、`deliveries` 結構不變。
- **資料切割與驗證契約（`src/scheduling/contracts.py`）**：
  - `ClinicSettings` 涵蓋 `Configuration` 排除 `period` 與 `requests` 後之全部欄位（`schemaVersion`, `calendar`, `shifts`, `roles`, `coverage`, `staff`, `fixedAssignments`, `mode`, `roleBindings`, `comfortPolicy`, `presentation`）。
  - `MonthlyLeave` 涵蓋 `month`、`closedDates`、`requests`。
  - 儲存 `clinic_settings` 時單獨通過 `ClinicSettings` 跨段契約檢核；儲存 `monthly_leaves` 或建立排班工作時，將 `clinic_settings` + `monthly_leaves` 合成完整 `Configuration` 並執行 `expand()` 驗證（包含 `REQUEST_AVAILABILITY_CONFLICT` 推導指定班衝突檢核）。
  - 若使用者編輯診所設定刪除了某位員工或變更了常態班別，而某月份曾有舊 `monthly_leaves` 紀錄：讀取該月排休時後端自動過濾或標記已不存在之 `staffId`/`shiftId` 引用並提示確認，覆寫或開始排班前必須通過完整合成檢核。
- **替代方案評估**：
  - *仍於每次修改寫入 `configuration_versions` 並另建指標表*：違背使用者明確定義的「診所參數設定只會有一份資料直接覆寫、當月排休每月一份直接覆寫、僅排班版本存多份」，且會持續累積未排班的草稿紀錄。直接在 `runs.input_json` 凍結當次排班快照既符合三層語義，又 100% 維持歷史版本不可變性。

### D3. 分離儲存與訪客暫存 API 邊界（`src/scheduling/api.py`）

- **已登入專用端點**（未登入回傳 `401 AUTH_REQUIRED`）：
  - `GET /api/clinic-settings`：讀回目前帳號工作空間唯一一份診所設定（尚未建立時回傳 `{exists: false, clinicSettings: defaultClinicSettings(), effectivePolicy: null, updatedAt: null}`）。
  - `PUT /api/clinic-settings`：驗證並直接覆寫該工作空間之 `clinic_settings`。
  - `GET /api/monthly-leaves?month=YYYY-MM`：讀回指定月份之當月排休（若當月尚無紀錄回傳 `{exists: false, month, closedDates: [], requests: [], updatedAt: null}`）。
  - `PUT /api/monthly-leaves`：依目前診所設定驗證並直接覆寫 `(workspace_id, month)` 之 `monthly_leaves`。
  - `POST /api/runs`：支援以 `{month, acceptMissingRequests, confirmedMissingStaffIds, seed, budgetMs, mode}` 組合資料庫中之 `clinic_settings` + `monthly_leaves`（當月未儲存排休時視同空白排休）並新增一筆持久化排班版本。
  - `POST /api/reports/{report_id}/deliveries`、`GET /api/reports/{report_id}/deliveries`、`GET /api/deliveries/{delivery_id}`：僅限已登入工作空間使用，未登入回傳 `401 AUTH_REQUIRED`。
- **訪客暫存專用端點**（不寫入 SQLite，需帶 `X-Guest-Session-Id` UUID Header）：
  - `POST /api/guest/runs`：直接接收完整 `configuration` 草稿與 `acceptMissingRequests`/`confirmedMissingStaffIds`/`seed`/`budgetMs`，完成 `Configuration` + `expand()` 與未填意願檢核後，在記憶體暫存區建立執行工作並回傳 `202`（與 `/api/runs` 回應格式一致）。
  - `POST /api/guest/session/clear`：立即清除該 `X-Guest-Session-Id` 在記憶體內的所有工作、結果與報告（若尚在求解中則發送中止訊號並清理）。
- **共用讀取端點（依工作階段自動分流）**：
  - `GET /api/runs`、`GET /api/runs/{run_id}`、`POST /api/runs/{run_id}/report`、`POST /api/reports/{report_id}/retry`、`GET /api/reports/{report_id}`：
    - 若帶有有效已登入 Session Cookie：讀寫 SQLite 中該帳號之 `workspace_id`。
    - 否則若帶有合法 `X-Guest-Session-Id` Header：讀寫 `EphemeralGuestStore` 中該分頁工作階段的記憶體紀錄。
    - 若兩者皆無：回傳空列表或 `404`/`401`（絕不讀取任何帳號或他人的資料）。

### D4. 未登入訪客零持久化記憶體暫存執行與報告檢視（`src/scheduling/ephemeral.py` + `runner.py`）

- **選擇**：建立執行緒安全的 `EphemeralGuestStore`（純記憶體 `dict`，受 `threading.RLock` 保護），實作與 `Repository` 相同簽章的排班與報告存取方法（`claim_next_queued_run`、`update_run_progress`、`save_normal_checkpoint`、`publish_final_result`、`transition_run_state`、`get_run`、`list_runs`、`create_report`、`get_report`、`get_report_by_result`、`update_report_artifact`）。
- **執行器協調**：`RunExecutor` 同時接受 `repository`（SQLite）與 `ephemeral_store`（記憶體），派發迴圈輪詢並認領待執行工作，依來源記錄對應 `store` 參考來寫回進度、獨立驗證與發布報告。如此訪客與已登入使用者共用 100% 相同的獨立 `spawn` 求解子行程、驗證器與 Jinja2 報告渲染器，且訪客對 SQLite 為零寫入。
- **關頁清除與記憶體保護**：
  - 前端在分頁啟動時透過 `sessionStorage` 建立唯一 `guestSessionId`（不寫入 `localStorage` 或跨分頁 Cookie），並於 `pagehide`（`!event.persisted`）透過 `navigator.sendBeacon`（攜帶 JSON body `{guestSessionId}` 至 `POST /api/guest/session/clear`）通知後端立即釋放。
  - 後端另於背景定期或操作時執行閒置 TTL 回收（預設 30 分鐘，可透過 `GUEST_SESSION_TTL_SECONDS` 調整）與最大同時暫存工作階段上限（預設 64 個，採 LRU 淘汰已完成之最舊工作階段），避免瀏覽器異常崩潰造成記憶體洩漏。
  - **訪客報告檢視與列印／另存 PDF**：因瀏覽器新開分頁導覽無法自訂 `X-Guest-Session-Id` Header，前端在訪客模式點選「檢視網頁報告」或「列印／另存 PDF」時，以 `fetch("/api/reports/{id}", {headers: {"X-Guest-Session-Id": ...}})` 取得完整自包含 HTML，轉為 `Blob` URL 開啟新分頁（列印時附帶自動列印觸發或呼叫 `print()`），全程不將工作階段識別暴露於 URL 亦不寫入磁碟或跨分頁 Cookie。

### D5. 前端狀態機與設定頁互動（`web/src/auth.tsx`、`App.tsx`、`Settings.tsx`）

- **全域認證狀態（`AuthProvider`）**：
  - 啟動時呼叫 `GET /api/auth/me` 並同步初始化分頁級 `sessionStorage` 之 `guestSessionId`。
  - 頂部頁首（`App.tsx`）右側：
    - 未登入顯示「使用 Google 帳號登入」按鈕（點擊導向 `/api/auth/google/login`；若後端尚未配置 OAuth 環境變數則停用並提示尚未設定 Google 登入）。
    - 已登入顯示帳號名稱／Email 與「登出」按鈕（點擊呼叫 `POST /api/auth/logout`，成功後清空前端所有狀態並重新產生新的 `guestSessionId`）。
- **排班設定頁（`Settings.tsx`）雙模式流程**：
  - **預設月份**：URL 未提供 `?month=` 時自動採用 `Asia/Taipei` 下個月（`n+1` 之 `YYYY-MM`）。
  - **已登入狀態**：
    1. 載入 `GET /api/clinic-settings` 與 `GET /api/monthly-leaves?month=<month>`。
    2. 若 `clinicSettingsExists === true`：`isEditingClinicSettings = false`（所有診所設定區塊包含營業設定、職務與需求、員工設定、每週固定班、排班模式、進階設定包於 `<fieldset disabled={!isEditingClinicSettings || busy || launching}>` 中全面凍結）；若首次登入尚無設定則 `isEditingClinicSettings = true`。
    3. 首次進入設定頁且 `clinicSettingsExists === true` 時，自動捲動並聚焦至 `#section-requests`（「當月排休」區塊）；後續點擊「編輯設定」不再強制捲動回排休區。
    4. 提供「編輯設定」／「完成編輯」按鈕（置於凍結 `<fieldset>` 之外）：點擊「編輯設定」解鎖全部診所設定控制項並改標為「完成編輯」；點擊「完成編輯」先執行前端檢核再呼叫 `PUT /api/clinic-settings` 直接覆寫資料庫，成功後重新凍結並改回「編輯設定」。
    5. 「當月排休」區塊位於診所設定凍結 `<fieldset>` 之外，永遠維持可編輯狀態。切換月份時保留已載入之診所設定，僅重新呼叫 `GET /api/monthly-leaves?month=<newMonth>`（無紀錄則清空為空白，有紀錄則載入已存排休）。
    6. 點擊「開始排班」：
       - 若 `isEditingClinicSettings === true`（使用者尚未點「完成編輯」）或診所設定尚未首次建立：先驗證並呼叫 `PUT /api/clinic-settings` 覆寫診所設定，成功後凍結並切換回「編輯設定」；若失敗立即中止並聚焦錯誤摘要。
       - 接著若當月排休有變更（或當月尚未建立但使用者有填寫）：驗證並呼叫 `PUT /api/monthly-leaves` 覆寫當月排休；若失敗中止並定位錯誤（如 `REQUEST_AVAILABILITY_CONFLICT`）。
       - 最後呼叫 `POST /api/runs` 啟動當月排班（遇未填意願 `409 MISSING_REQUESTS_CONFIRMATION_REQUIRED` 沿用既有確認對話框，確認後重送啟動並導向 `/runs/:runId`）。
  - **未登入訪客狀態**：
    - 不呼叫 `/api/clinic-settings` 與 `/api/monthly-leaves`；草稿保存在同分頁 `sessionStorage` 以便分頁內切換 `/settings`、`/schedules`、`/staffing-guide` 不遺失，關閉分頁即由瀏覽器自動清空。
    - 全部設定與排休欄位直接可編輯，提示訪客模式不寫入資料庫且關頁即清除。
    - 點擊「開始排班」直接呼叫 `POST /api/guest/runs`（同樣支援未填意願確認對話框），完成後於 `/schedules/:runId` 顯示完整班表與網頁報告／列印 PDF。

### D6. 既有測試與本機開發相容策略

- **選擇**：移除無條件暴露單一 `LOCAL_WORKSPACE` 給未登入瀏覽器的行為，避免匿名訪客誤讀或覆寫本機資料庫；`create_app()` 預設啟用「未登入 = 訪客暫存、已登入 = 帳號持久化」語義。
- **測試移轉**：
  - 測試工具提供共用的 `login_test_user(client, sub="...", email="...")` 輔助函式（透過注入之 `FakeGoogleOAuthClient` 完成真實 `/api/auth/google/login` → `/api/auth/google/callback` 流程並取得 Cookie），讓既有針對持久化排班／報告／寄送之 API 與 Playwright E2E 測試改在已登入工作空間驗證，同時新增專屬測試覆蓋未登入訪客零持久化、多帳號隔離與三層覆寫邏輯。
  - 若需保留舊版 `PUT /api/configuration` 單元測試（如契約驗證回歸），可將其對應至已登入測試工作空間或明確保留為已登入相容端點（並於後續評估除役）。

## Risks / Trade-offs

- **[SQLite `workspaces` 表重建風險]** → `schema_v4.sql` 修改 `workspaces.kind` CHECK 約束需重建資料表；必須於 `PRAGMA foreign_keys=OFF` 與 `BEGIN IMMEDIATE` 內完成，並於提交前執行 `PRAGMA foreign_key_check` 驗證零違規，且針對已含 `v1–v3` 歷史資料的 SQLite 檔撰寫升級回歸測試。
- **[編輯診所設定刪減員工／班別導致既有月份排休引用失效]** → 已保存的某月 `monthly_leaves` 可能引用已被刪除的 `staffId` 或停開的 `shiftId`；讀取與驗證時須明確偵測失效引用（於前端提示或提供清除），並在寫入與排班前通過完整合成檢核，避免產生不可解或無效快照。
- **[訪客關閉分頁時 `sendBeacon` 未必 100% 送達（如強制結束瀏覽器或斷網）]** → 除 `pagehide` 主動清除外，後端以閒置 TTL 自動回收與最大暫存工作階段上限作為雙重保障，並以分頁專屬 `sessionStorage` 確保重新開頁無法還原。
- **[單一 `RunExecutor` 同時服務已登入與訪客工作]** → 兩者共享單一背景求解程序池時，若大量訪客同時發起求解可能拉長排隊時間；為訪客單一工作階段限制同時僅允許 1 個執行中工作並套用既有 `budget_ms` 上限。
- **[本機 HTTP 開發與正式 HTTPS Cookie 安全]** → 本機 `http://127.0.0.1` 無法傳送 `Secure` Cookie；以環境變數 `COOKIE_SECURE`（預設依請求協定或於生產環境明確設為 `1`）控制，同時維持 `HttpOnly` 與 `SameSite=Lax`。

## Migration Plan

1. **資料庫原地升級**：啟動新版應用時，`Repository.__init__` 偵測 `schema_migrations` 缺少版本 4，自動以交易執行 `schema_v4.sql` 建立 `users`、`auth_sessions`、`clinic_settings`、`monthly_leaves`，擴充 `workspaces.kind` 並放寬 `runs.configuration_id` 為可空。既有的 `LOCAL` 工作空間與歷史 `runs`、`run_results`、`reports`、`deliveries` 完整保留不遺失。
2. **環境變數配置**：正式或測試環境需設定 `GOOGLE_CLIENT_ID`、`GOOGLE_CLIENT_SECRET`、`GOOGLE_REDIRECT_URI`（對應 Google Cloud Console 授權重新導向 URI，如 `https://<domain>/api/auth/google/callback`）與 `COOKIE_SECURE=1`（HTTPS 環境）。未設定時伺服器仍可啟動並提供未登入訪客模式，登入按鈕顯示提示且不崩潰。
3. **回滾策略**：若需回退至舊版，因既有 `configuration_versions`、`runs`、`run_results`、`reports`、`deliveries` 欄位與資料未被破壞，僅需停止服務並還原升級前之 SQLite 備份（建議升級前先備份 `scheduling.sqlite3`）。

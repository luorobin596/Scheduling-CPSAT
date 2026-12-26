# Design

## Context

系統已完成 Google OAuth 2.0 登入、三層分離 SQLite 儲存與訪客記憶體暫存（6.2），以及瀏覽器列印／另存 PDF（6.1）。依 [docs/cloud-deployment-cost.md](../../../docs/cloud-deployment-cost.md) 與 Issue #21 審查裁決，正式初期（5～20 間診所，延伸至 100 間）定案為**單一同源拓樸**：`Cloudflare Proxy（免費 CDN + WAF + HTTPS）→ 亞太區 VPS Caddy → 單一 Docker 容器（FastAPI 同源提供 web/dist 與 /api/*）` 搭配託管 PostgreSQL（初期選定 Neon Free，確認狀態：已由使用者確認）。

本設計說明 Change A 如何落實 OAuth Login CSRF 修補、帳號硬刪除防競態與防誤觸、郵件開關確定性 `403` 收口、安全標頭／訪客 Blob 列印相容／單一 ASGI `TrustedProxyMiddleware`／Fail-Closed 同源防護、不喚醒休眠資料庫的健康探針、去識別日誌、前端 `ErrorBoundary` 與 `/privacy` `/terms` 靜態頁，以及 CI 安全稽核。

## Goals / Non-Goals

**Goals:**
- 修補 Google OAuth Login CSRF：將 PKCE `state`、`code_verifier`、`return_to` 移至短期簽章加密 Cookie，消除伺服器記憶體 `_states` DoS 並實現無狀態 OAuth 握手。
- 實作防競態之帳號硬刪除（交易鎖定 → 立即砍 `auth_sessions` → 查活躍 `run_id` → 子至父刪 13 表 → Commit 後終止子行程與待寄佇列），並修正 `runner.py` 遇 `update_run_progress == False` 立即中止求解。
- 透過頁首展開選單（分隔線＋紅字「刪除帳號」）、預設焦點在「取消」＋單擊「我了解刪除後無法復原」勾選框防誤觸、不影響 Google 帳號提示、刪後 `rotateGuestSessionId()` 與跨分頁 `401` 同步登出，兼顧簡潔與安全。
- 郵件開關關閉時不啟動 `DeliveryService` 並讓 POST／GET 寄送端點於第一順位確定性回 `403 FEATURE_DISABLED`。
- 確保主站嚴格 CSP 與訪客 `blob:` 網頁報告列印鈕 100% 相容，並完成單一 ASGI `TrustedProxyMiddleware`、Fail-Closed 同源保護與 `config.py` 環境變數統一。
- 上線最小可用 `/privacy` 與 `/terms` 頁面＋頁尾聯絡入口，滿足 Google OAuth Consent Screen 正式發布門檻。

**Non-Goals:**
- 不強制刪帳前再跳 Google `prompt=login` 重認證（使用者與 Issue #21 明確不採納）。
- 不實作資源優先佇列、忙線等待動畫與速率限制（Change B）。
- 不實作 PostgreSQL 遷移、Dockerfile 與 R2 備份（Change C）。

## Decisions

### D1. 統一設定管理（`src/scheduling/config.py`）與 OAuth Login CSRF 修補

- **統一環境變數**：新增 `src/scheduling/config.py` 集中讀取設定，解決 `COOKIE_SECURE` 命名分裂（`COOKIE_SECURE` 與 `SCHEDULING_COOKIE_SECURE` 皆相容，後者優先）；同步在 `auth_logout` 的 `delete_cookie` 補齊 `secure`、`httponly=True`、`samesite="lax"`、`path="/"`，避免 HTTPS 瀏覽器無法清除 Cookie。
- **OAuth 短期簽章加密 Cookie**：於 `src/scheduling/auth.py` 以 `SCHEDULING_SESSION_SECRET`（未設定時於本機開發依程序啟動隨機產生，正式環境 `SCHEDULING_PUBLIC_ORIGIN` 設為 `https://` 時強制要求提供）衍生對稱驗證加密金鑰（AES-GCM 或 HMAC-SHA256 + Fernet/Encrypt-then-MAC），將 `{state, code_verifier, return_to, exp}`（TTL 10 分鐘）寫入 `HttpOnly; SameSite=Lax; Path=/api/auth/google`（HTTPS 時加 `Secure`）之暫存 Cookie `oauth_txn`；回呼時必須同時比對 URL `state` 與解密後之 Cookie `state` 一致，並立即清除該 Cookie。
  - **效益**：直接根除 Login CSRF（攻擊者無法將自己的 `state` 植入受害者瀏覽器 Cookie）、徹底移除記憶體 `_states` dict 避免 DoS，並為未來 6.5 多副本無狀態化鋪路。

### D2. 帳號硬刪除交易順序與 `runner.py` 競態修正

- **交易內順序**（`Repository.delete_account_workspace(user_id, workspace_id)`）：
  1. 開啟交易（SQLite `BEGIN IMMEDIATE` ＋ `PRAGMA foreign_keys=ON`；PG 交易內 `SELECT ... FROM workspaces WHERE id = %s AND kind = 'ACCOUNT' FOR UPDATE` 並驗證 `users` 所屬關係）。
  2. **立即刪除 `auth_sessions WHERE user_id = ?`**，使同帳號其他分頁或並行寫入請求在讀取 Session 時立即失效（401）。
  3. 查詢該 `workspace_id` 下處於 `QUEUED`／`RUNNING` 狀態的 `active_run_ids`。
  4. 依子表至父表硬刪 13 張表：`deliveries` → `reports` → `run_results` → `runs` → `monthly_leaves` → `clinic_settings` → `configuration_heads` → `configuration_versions` → `staff_registry` → `idempotency_requests` → `auth_sessions` → `users` → `workspaces`。
  5. Commit 成功後，呼叫 `RunExecutor.cancel_runs(active_run_ids)`，若 `DeliveryService` 有啟動亦取消該帳號待寄工作，最後清除瀏覽器 Session Cookie。
- **`runner.py` 競態與記憶體修復**：
  - 當 `Repository.update_run_progress(...)` 回傳 `False`（代表 `runs` 列已被硬刪除）時，`RunExecutor` 立即呼叫 `_terminate_process()` 中止該求解子行程並結束等待，不繼續消耗 CPU 或寫回 checkpoint／publish。
  - `_cancelled_run_ids` 在目標工作結束或超過上界（如 1,024 筆）時主動清理，避免長期執行記憶體無界成長。

### D3. 頁首展開式帳號選單、防誤觸確認與跨分頁同步登出

- 新增 `web/src/AccountMenu.tsx`：登入後右上角呈現帳號選單觸發鈕（`aria-haspopup="menu"`、`aria-expanded`），展開後依序顯示帳號資訊、「登出」、分隔線（`<hr role="separator" />`）與紅字「刪除帳號」（Escape 或點擊外部可關閉）。
- 點擊「刪除帳號」開啟確認對話框（`role="alertdialog"`、`aria-modal="true"`）：
  - **預設焦點鎖在「取消」按鈕**（防止 Enter 誤觸）。
  - 清楚條列將永久刪除帳號、診所設定、所有月份排休與過去全部排班紀錄及班表且無法復原，並顯目加註「**此操作僅刪除本系統資料，不會刪除或影響您的 Google 帳號**」。
  - 提供單一核取方塊「我了解刪除後無法復原」（不需重填 Email），勾選後才啟用「確認永久刪除」按鈕。
- 刪除成功後：前端呼叫 `rotateGuestSessionId()` 產生全新訪客分頁識別、清除舊狀態、導回 `/settings` 並顯示「帳號與所有排班資料已永久刪除」狀態橫幅；同時透過統一 `401` 回應攔截與 `localStorage` 登出廣播事件，讓同瀏覽器其他開啟的分頁自動同步切回未登入狀態。

### D4. 郵件功能開關確定性 `403 FEATURE_DISABLED` 收口

- `SCHEDULING_EMAIL_DELIVERY_ENABLED` 預設 `"0"`（`create_app(..., email_delivery_enabled=...)` 可供測試顯式覆寫）。
- 開關關閉時：
  - `create_app` **不初始化亦不啟動 `DeliveryService` 背景執行緒**（省資源且無無用執行緒）。
  - 固定檢核順序：所有 3 個郵件端點（`POST /api/reports/{reportId}/deliveries`、`GET /api/reports/{reportId}/deliveries`、`GET /api/deliveries/{deliveryId}`）**優先檢查功能開關**，關閉一律確定性回傳 **`403 Forbidden`（`error.code = "FEATURE_DISABLED"`）**（避免 `503` 污染 5xx 告警與誤觸 `ReportDeliveryPanel.tsx` 的 5xx 保留重試邏輯）。
  - 僅在開關啟用時，才依序檢查登入工作階段（未登入回 `401 AUTH_REQUIRED`）與工作空間歸屬（跨帳號回 `404`）。
- `GET /api/auth/me` 回傳 `features: { emailDeliveryEnabled: boolean }`；前端 `ScheduleView.tsx` 在關閉時隱藏整個郵件面板與寄送提示文案。

### D5. 安全標頭、訪客 Blob 列印相容、單一 ASGI `TrustedProxyMiddleware` 與 Fail-Closed 同源防護

- **修復主站 CSP 破壞訪客 Blob 列印鈕**：
  - 原因：主站套用 `script-src 'self'` 後，透過 `window.open(URL.createObjectURL(blob))` 開啟的 `blob:` 文件會繼承父頁面 CSP 並與 `<meta http-equiv="Content-Security-Policy">` 取交集，導致凍結 HTML 內聯 `<script>` 被封殺、列印按鈕失效。
  - 解法：將凍結報告列印腳本改為同源靜態外掛腳本（或於 `ScheduleView.tsx` `openGuestReport` 在新視窗 `load` 事件中直接由父視窗綁定 `#print-report-btn` 的 `click` 與自動列印，同時移除 inline `<script>` 依賴或於同源瀏覽保留外掛 `/report-print.js`）；並將 `REPORT_HTML_CSP` 補齊 `frame-ancestors 'none'; base-uri 'none'; form-action 'none'`。新增 Playwright 測試實際驗證開啟主站 CSP 後，已登入報告與訪客 `blob:` 報告的列印按鈕皆能觸發 `window.print()`。
- **單一 ASGI `TrustedProxyMiddleware`（`src/scheduling/ops.py`）**：
  - 不使用 `uvicorn.middleware.proxy_headers.ProxyHeadersMiddleware`（其 `uvicorn==0.54.0` 實作不讀 `X-Forwarded-Host`）。
  - 在 `ops.py` 實作純 ASGI `TrustedProxyMiddleware`：僅當直連 `client_ip` 屬於 `SCHEDULING_TRUSTED_PROXIES` 解析出之明確 CIDR 網路（正式環境**禁止 `*`**，設 `*` 啟動即報錯拒絕）時，才依序處理：
    - `X-Forwarded-Proto` 更新 `scope["scheme"]`。
    - 客戶端真實 IP：對 `X-Forwarded-For` 由**右向左**剝除所有屬於受信任 CIDR 之代理節點，取第一個非受信任 IP；僅在顯式設定 `SCHEDULING_TRUST_CF_HEADER=1` 且直連為受信任代理時，才優先讀取 `CF-Connecting-IP`，結果存入 `scope["state"]["client_ip"]`。
  - 正式環境（當設定 `SCHEDULING_PUBLIC_ORIGIN` 時）對外重新導向與 OAuth 回呼強制使用靜態設定之 `SCHEDULING_PUBLIC_ORIGIN` 與 `GOOGLE_REDIRECT_URI`，**不信任動態 `X-Forwarded-Host`** 以防 Host Header 注入。
- **Fail-Closed 同源保護（帶 Session Cookie 之寫入）**：
  - 對所有改變狀態之 `/api/*` 請求（`POST` / `PUT` / `PATCH` / `DELETE`）：
    1. 若 `Sec-Fetch-Site` 存在且不為 `same-origin`（含 `cross-site`、`same-site`）→ 立即回 `403 ORIGIN_FORBIDDEN`。
    2. 若 `Origin` 標頭為 `"null"` → 立即回 `403 ORIGIN_FORBIDDEN`。
    3. 若帶有 Session Cookie：MUST 具備有效 `Origin`（或回退 `Referer`）且完全符合允許來源（`SCHEDULING_PUBLIC_ORIGIN` / `SCHEDULING_ALLOWED_ORIGINS` 或請求自身 origin），**不放行缺少來源標頭之帶 Cookie 寫入**（Fail-Closed）；專案既有 API 測試透過共用 `authenticated_client` fixture 預設附帶同源 `Origin` 標頭保持相容。
    4. 未帶 Session Cookie 之訪客寫入若附帶 `Origin`/`Referer`，亦須符合同源白名單。
- **長快取標頭**：對 FastAPI 掛載的 `web/dist/assets/*`（Vite 含內容雜湊之靜態檔）加上 `Cache-Control: public, max-age=31536000, immutable`，讓 Cloudflare Proxy 直接於邊緣快取，實現單一同源免 Cloudflare Pages。

### D6. 健康探針、去識別日誌、前端 `ErrorBoundary`、法律頁與 CI 安全稽核

- **健康探針不喚醒休眠資料庫**：
  - `GET /healthz`：零資料庫查詢、純程序存活檢查，回 `200 {"status": "ok"}`；容器 `HEALTHCHECK` 與外部 5 分鐘監控一律打 `/healthz`。
  - `GET /readyz`：預設檢查程序就緒（Executor 執行緒存活且非關閉中），僅在發布冒煙或帶 `?deep=1` 主動檢核時執行資料庫 `SELECT 1`，避免高頻探針讓託管資料庫永不休眠。
- **結構化日誌與 Sentry**：
  - `X-Request-Id` 驗證正則 `^[A-Za-z0-9._-]{1,64}$`，不符則丟棄改以系統產生 UUID。
  - JSON 請求日誌記錄 FastAPI 路由樣板（`route.path`，如 `/api/runs/{run_id}`）並**嚴格不記錄 query string**（防止洩漏 OAuth `code`/`state`）、Cookie、員工姓名或排休日期。
  - 可選 Sentry 設 `send_default_pii=False`、`include_local_variables=False` 與 `before_send` 脫敏 hook（過濾 Cookie／Authorization／查詢字串／請求 body）。
- **前端 `ErrorBoundary` 與 `/privacy` `/terms`**：
  - `web/src/ErrorBoundary.tsx` 歸屬前端能力（`configuration-ui`），錯誤畫面首選按鈕為「返回排班設定（不重新整理頁面）」，透過重置錯誤狀態與前端路由切換保留未登入訪客的 `sessionStorage` 草稿與伺服器暫存成果，次選才提供「重新整理頁面」。
  - `web/src/LegalPages.tsx` 提供最小可用版 `/privacy`（說明收集之 Google `sub`/`email`/`name`、診所排班設定與月排休用途、訪客資料不落盤原則、隨時可於帳號選單永久硬刪除資料與聯絡信箱）與 `/terms`（說明排班輔助性質、使用者責任與服務免責），並於頁尾放置「隱私權政策」、「服務條款」與聯絡回報信箱連結。
- **CI 依賴安全稽核與清理**：
  - `.github/workflows/ci.yml`：移除已不需要之 `fonts-noto-cjk` 安裝步驟；PR 稽核 Job 執行 `npm --prefix web audit --omit=dev --audit-level=high` 與 `uv export --frozen --no-dev --no-emit-project` 搭配 `pip-audit`。
  - 新增獨立 `.github/workflows/security-weekly.yml`（每週排程執行前後端含 dev 依賴之全量掃描）與 `.github/dependabot.yml`；`pyproject.toml` 釘死 `uvicorn` 版本上下限避免上游中間件行為漂移。

## Risks / Trade-offs

- **[帶 Cookie 寫入改 Fail-Closed 後，既有後端 API 測試需補同源 `Origin`]** → 於 `tests/conftest.py` 的 `authenticated_client`（及相關直接建立 `httpx.AsyncClient` 之測試）預設加上同源 `Origin` 標頭，並另寫專項測試驗證無 `Origin`、`Origin: null` 與跨站 `Sec-Fetch-Site` 皆確實遭 `403` 拒絕。
- **[OAuth 交易改存簽章 Cookie，測試環境若跨 host（`localhost` vs `127.0.0.1`）會漏帶 Cookie]** → 文件與 `test_server.py` 統一對齊同一 host，並於 `test_auth.py` 覆蓋 Login CSRF（偽造 state、缺 Cookie、不同瀏覽器回呼）遭拒測試。
- **[訪客 Blob 報告列印改由父視窗綁定時，彈出視窗 `load` 時機差異]** → 實作同時處理「`document.readyState === "complete"` 立即綁定」與「`load` 事件綁定」，並以 Playwright 實際驗證主站嚴格 CSP 啟用下點擊 `#print-report-btn` 與自動列印皆成功。

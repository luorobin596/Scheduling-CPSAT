# Design

## Context

系統目前已落地 Google OAuth 2.0 登入、三層分離 SQLite 儲存（`clinic_settings`、`monthly_leaves`、`runs`）與未登入訪客純記憶體暫存執行（`EphemeralGuestStore`），並已透過 [docs/cloud-deployment-cost.md](../../../docs/cloud-deployment-cost.md) 與 [PLAN.md](../../../PLAN.md) 確立雲端第一版目標規模為 **5～20 間診所**（Cloudflare Pages ＋一般雲端主機＋Neon PostgreSQL，並預留 20～100 間升級 Neon Launch 與 100+ 間導入 Redis ＋獨立 CP-SAT Worker 水平擴充）。

本設計說明變更 A（見 `proposal.md`）的技術落地方案，涵蓋帳號選單與永久硬刪除、郵件寄出預設關閉、安全標頭與寫入同源保護、受信任代理標頭、健康探針與去識別結構化日誌、前端容錯邊界及 CI 安全稽核。

## Goals / Non-Goals

**Goals:**
- 提供原子性、無孤兒資料的帳號與工作空間硬刪除 API（`DELETE /api/auth/account`），並先安全中止進行中的求解子行程。
- 在頁首右上角改採可展開的帳號選單（內含「登出」與「刪除帳號」），刪除時僅需一次明確防呆確認對話框（不需手動重填 Email）。
- 預設關閉郵件寄送功能（`SCHEDULING_EMAIL_DELIVERY_ENABLED=0`），隱藏前端寄送表單且於後端回傳 `503 FEATURE_DISABLED`，同時保留既有寄送模組供未來隨時以環境變數啟用。
- 補齊全站安全標頭、主站 CSP、寫入請求同源保護（CSRF 雙重防線）、受信任代理標頭解析、`/healthz` 與 `/readyz` 健康探針、去識別結構化 JSON 日誌、可選 Sentry 掛勾與前端 `ErrorBoundary`。
- 在 GitHub Actions CI 與 Dependabot 納入前後端依賴高風險漏洞掃描。

**Non-Goals:**
- 本變更不處理資源優先調度、訪客排隊動畫／預估等待秒數與 IP／帳號速率限制（留待後續 Change B）。
- 本變更不進行 SQLite → Neon PostgreSQL 驅動與 Schema 遷移、不撰寫 `Dockerfile`／`docker-compose.yml`／發布回滾 Runbook（留待後續 Change C，對齊 `PLAN.md` 6.3–6.4）。
- 本變更不撰寫「隱私權政策」與「服務條款」靜態頁面（已於 `release-scope` 列為待訂規格）。

## Decisions

### D1. 帳號硬刪除交易與進行中求解中止流程

- **決策**：在 `Repository.delete_account_workspace(user_id, workspace_id)` 以單一 `BEGIN IMMEDIATE` 交易（開啟 `PRAGMA foreign_keys=ON`）依子表至父表順序硬刪除：`deliveries` → `reports` → `run_results` → `runs` → `monthly_leaves` → `clinic_settings` → `configuration_heads` → `configuration_versions` → `staff_registry` → `idempotency_requests` → `auth_sessions` → `users` → `workspaces`（僅允許刪除 `kind = 'ACCOUNT'`，禁止誤刪 `LOCAL`）。
- **進行中工作處置**：在呼叫交易刪除前，`DELETE /api/auth/account` 先查詢該 `workspace_id` 下處於 `QUEUED` / `RUNNING` 狀態的 `run_id`，呼叫 `RunExecutor.cancel_runs(active_ids)` 立即中止求解子行程；`RunExecutor` 在子行程結束嘗試寫回狀態時，若該 `run_id` 已因刪帳不存在（`NotFound`），視為已取消並靜默結束，不記錄未處理例外。
- **替代方案評估**：軟刪除（標記 `deleted_at`）雖可事後復原，但不符合使用者明確要求「刪除帳號及該帳號設定資料及過去所有排班紀錄及班表」，且保留已刪診所的人員姓名與排休紀錄會增加隱私合規負擔；因此採用徹底硬刪除。

### D2. 頁首展開式帳號選單與防呆確認（無障礙與操作簡化）

- **決策**：新增 `web/src/AccountMenu.tsx` 取代 `web/src/App.tsx` 右上角原本的「帳號文字＋獨立登出鈕」。已登入時顯示單一帳號選單觸發鈕（`aria-haspopup="menu"`、`aria-expanded`），點擊展開包含「登出」與危險操作「刪除帳號」的選單；支援點擊外部或按 `Escape` 收合。
- 點選「刪除帳號」後開啟置中確認對話框（`role="alertdialog"`、`aria-modal="true"`），以條列明確告知將永久刪除帳號、診所設定、所有月份排休及過去所有排班紀錄與班表且無法復原，提供「取消」與「確認永久刪除」按鈕（不要求再手動輸入 Email），點選確認後呼叫 `DELETE /api/auth/account`、重置前端認證狀態並導回 `/settings`。
- **相容性**：測試與鍵盤操作皆可透過點開帳號選單存取「登出」與「刪除帳號」，維持現有鍵盤無障礙焦點管理。

### D3. 郵件寄送功能開關（預設關閉、可無痛恢復）

- **決策**：新增環境變數 `SCHEDULING_EMAIL_DELIVERY_ENABLED`（預設 `"0"`；`"1"` / `"true"` 為啟用），並透過 `GET /api/auth/me` 回傳 `features: { emailDeliveryEnabled: boolean }`（同時支援在 `create_app(..., email_delivery_enabled=...)` 顯式覆寫以維持既有郵件單元與瀏覽器測試可獨立覆蓋）。
- 當開關關閉時：
  - `POST /api/reports/{reportId}/deliveries` 回傳 `503 Service Unavailable`（`error.code = "FEATURE_DISABLED"`）。
  - 前端 `ScheduleView.tsx` 檢查 `features.emailDeliveryEnabled`：關閉時完全不渲染 `ReportDeliveryPanel`，亦不顯示訪客「登入後可寄送」字樣（訪客提示改為「登入 Google 帳號後可自動保存診所設定、當月排休與歷次排班版本」）。
- **替代方案評估**：直接刪除 `mail.py` / `delivery_service.py` / `deliveries` 資料表會破壞既有 schema v3 相容性與日後再次開啟郵件功能的成本；採功能開關預設關閉既讓上線介面乾淨、又能於未來零重工恢復。

### D4. 安全標頭、同源保護與受信任代理標頭（`src/scheduling/ops.py`）

- **全站安全標頭 Middleware**：
  - 所有回應統一補上（僅在原回應未設該標頭時補齊，以免覆寫凍結報告專屬的 `REPORT_HTML_CSP`）：
    - `X-Content-Type-Options: nosniff`
    - `X-Frame-Options: DENY`
    - `Referrer-Policy: strict-origin-when-cross-origin`
    - `Permissions-Policy: camera=(), microphone=(), geolocation=()`
    - `Content-Security-Policy`（主站預設：`default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; connect-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'`）
    - 若為 HTTPS（`request.url.scheme == "https"` 或 `SCHEDULING_COOKIE_SECURE=1`），附加 `Strict-Transport-Security: max-age=31536000; includeSubDomains`。
- **同源保護 Middleware（CSRF 雙重防線）**：
  - 對所有 `POST` / `PUT` / `PATCH` / `DELETE` 的 `/api/*` 請求：若帶有 `Origin`（優先）或 `Referer` 標頭，抽取其 `scheme://host[:port]` 比對允許清單（由 `SCHEDULING_ALLOWED_ORIGINS` 逗號分隔設定；若未設定則比對目前請求經受信任代理正規化後的自身 origin）。不符時立即回 `403 {"error": {"code": "ORIGIN_FORBIDDEN", ...}}`。
  - 未帶 `Origin`／`Referer` 的非瀏覽器同機測試請求（如 `httpx.ASGITransport` / curl）不阻擋，以維持既有 API 測試相容性；所有瀏覽器跨站表單／Fetch／XHR／`sendBeacon` 請求皆會自動附帶 `Origin`，因此可被確實攔截。
- **受信任反向代理標頭**：
  - 透過 `SCHEDULING_TRUSTED_PROXIES`（例如 `127.0.0.1,::1` 或 `*` 供雲端受控網路使用；預設為空代表不盲信外部偽造標頭）啟用 `uvicorn.middleware.proxy_headers.ProxyHeadersMiddleware`（或等效輕量實作），確保在 Cloudflare / Caddy / Nginx 後面正確識別 `https` 協定與公開網域。

### D5. 健康探針、去識別結構化日誌與可選 Sentry

- **`GET /healthz`**：不查 DB，直接回 `200 {"status": "ok"}`（供容器 Liveness 探針使用）。
- **`GET /readyz`**：執行 SQLite `SELECT 1` 並檢查 `RunExecutor` 執行緒是否存活（`_started` 且 thread `is_alive()`）；全數正常回 `200 {"status": "ready", "checks": {"database": "ok", "executor": "ok"}}`，任一異常回 `503 {"status": "not_ready", "checks": {...}}`。
- **去識別結構化日誌**：於請求 Middleware 產生或沿用（經長度與字元清理之）`X-Request-Id`，於請求完成時以單行 JSON 記錄 `event="http_request"`, `request_id`, `method`, `path`, `status`, `latency_ms`, `auth_mode`, `workspace_id`（經 `request.state` 傳遞，絕不紀錄 query 中 OAuth `code`/`state` 值、Cookie、員工姓名或請求 body）。
- **可選 Sentry**：若環境變數 `SENTRY_DSN` 有值且安裝 `sentry_sdk` 則呼叫初始化（`send_default_pii=False`）；未設定或未安裝時完全無副作用，不增加非必要硬依賴。
- **前端 `ErrorBoundary`**：新增 `web/src/ErrorBoundary.tsx` 包住 `AppShell`，攔截執行期渲染例外並顯示友善中文錯誤提示與「重新整理頁面」按鈕。

### D6. CI 安全稽核與 Dependabot

- 在 `.github/workflows/ci.yml` 新增 `security-audit` Job（於 PR、push 到 `main` 與每週一排程觸發）：
  - 前端：`npm --prefix web audit --audit-level=high`
  - 後端：`uv run --with pip-audit pip-audit --strict`（掃描鎖定環境中的 Python 依賴）
- 新增 `.github/dependabot.yml` 監控 `npm`（`/web`）、`uv`（`/`）與 `github-actions`，每週自動檢查安全更新。

## Risks / Trade-offs

- **[既有郵件測試預設受開關影響]** → `tests/test_deliver_selected_report.py` 與 `tests/browser/test_version_deliveries.py` 原本預期郵件功能啟用；測試中改為顯式以 `email_delivery_enabled=True`（或環境變數）驗證啟用情境，並另增預設關閉情境驗證回傳 `503 FEATURE_DISABLED` 與前端隱藏。
- **[既有瀏覽器測試中直接點擊頁首「登出」鈕]** → `tests/browser/test_browser_auth_and_split_storage.py` 原本直接找 `button[name="登出"]`；改為先點擊帳號選單展開再點選「登出」，並新增完整「展開選單 → 刪除帳號 → 取消／確認刪除 → 重登空白驗證」測試。
- **[`pip-audit` 在 CI 遇上游暫無修補之低影響漏洞]** → 僅對 `High`/`Critical` 或已修復漏洞設為阻擋；若遇上游無解且不影響執行路徑者，以明確註解與到期日在 CI 設定忽略清單追蹤，不關閉整個掃描。
- **[`Origin` 同源檢查與反向代理設定錯誤導致正常寫入被擋]** → 預設未設 `SCHEDULING_ALLOWED_ORIGINS` 時自動比對請求自身 `scheme://host[:port]`（搭配受信任代理標頭），文件與測試涵蓋本機 HTTP 與代理 HTTPS 兩種情境。

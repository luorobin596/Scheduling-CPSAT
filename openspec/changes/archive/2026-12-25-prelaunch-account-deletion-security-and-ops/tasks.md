# Tasks

## 1. 統一設定、OAuth Login CSRF 修補與帳號永久硬刪除（`AUTH-REQ-001` / `AUTH-REQ-004`）

- [x] 1.1 新增 `src/scheduling/config.py` 集中管理環境變數（相容 `COOKIE_SECURE` 與 `SCHEDULING_COOKIE_SECURE`、`SCHEDULING_PUBLIC_ORIGIN`、`SCHEDULING_SESSION_SECRET`、`SCHEDULING_EMAIL_DELIVERY_ENABLED` 等），補齊 `auth_logout` `delete_cookie` 的 `secure`/`httponly`/`samesite` 屬性，並於 `src/scheduling/auth.py` 將 OAuth PKCE `state` 與 `code_verifier` 改存短期簽章加密 `HttpOnly; SameSite=Lax` Cookie（移除記憶體 `_states`）；於 `tests/test_auth.py` 新增 Login CSRF（遺失 Cookie／偽造 state／跨瀏覽器重放）遭拒測試（`uv run pytest tests/test_auth.py -k csrf`）。
- [x] 1.2 於 `src/scheduling/repository.py` 實作 `delete_account_workspace(user_id, workspace_id)`（單一交易內鎖定驗證 `kind='ACCOUNT'` → 立即刪除 `auth_sessions` 阻斷並發寫入 → 查出活躍 `run_id` → 子至父硬刪 13 表），於 `src/scheduling/runner.py` 修正 `update_run_progress` 回傳 `False` 時立即中止求解子行程並限制 `_cancelled_run_ids` 記憶體上限，並於 `src/scheduling/api.py` 新增 `DELETE /api/auth/account`（Commit 後呼叫 `cancel_runs()`、取消待寄佇列並清除 Cookie）；於 `tests/test_auth.py` 驗證硬刪除零殘留、進行中求解遭中止、不影響他院與 `LOCAL` 工作空間、舊 Cookie 回 `401` 且同 Google 帳號重登為空白帳號（`uv run pytest tests/test_auth.py`）。

## 2. 郵件寄出功能開關確定性 `403` 收口（`API-REQ-005` / `UI-REQ-006`）

- [x] 2.1 於 `src/scheduling/api.py` 接入 `SCHEDULING_EMAIL_DELIVERY_ENABLED`（預設 `"0"`）與 `create_app(..., email_delivery_enabled=...)`：關閉時不啟動 `DeliveryService` 背景執行緒、於 `GET /api/auth/me` 回傳 `features.emailDeliveryEnabled`，並讓 `POST /api/reports/{reportId}/deliveries`、`GET /api/reports/{reportId}/deliveries` 與 `GET /api/deliveries/{deliveryId}` 依固定順序優先檢查開關並確定性回傳 `403 FEATURE_DISABLED`；更新 `tests/test_deliver_selected_report.py` 驗證預設關閉三端點皆回 `403 FEATURE_DISABLED` 且顯式啟用時回歸全數通過（`uv run pytest tests/test_deliver_selected_report.py`）。

## 3. 安全標頭、報告 CSP、單一 ASGI 代理鏈、Fail-Closed 同源防護與健康／日誌（`OPS-REQ-001`～`OPS-REQ-004`）

- [x] 3.1 新增 `src/scheduling/ops.py` 並掛載於 `src/scheduling/api.py`：(a) 純 ASGI `TrustedProxyMiddleware`（禁 `SCHEDULING_TRUSTED_PROXIES=*`，以明確 CIDR 驗證代理、XFF 右向左剝離、僅 `SCHEDULING_TRUST_CF_HEADER=1` 讀 `CF-Connecting-IP`、正式環境固定 `SCHEDULING_PUBLIC_ORIGIN` 與 `GOOGLE_REDIRECT_URI`）；(b) 全站安全標頭、主站 CSP、`web/dist/assets/*` 長快取標頭，並於 `src/scheduling/reporting.py` 補齊 `REPORT_HTML_CSP` 之 `frame-ancestors 'none'; base-uri 'none'; form-action 'none'`；(c) 帶 Session Cookie 寫入 Fail-Closed 同源保護（拒 `Origin: null`、`Sec-Fetch-Site != same-origin` 及缺來源標頭之帶 Cookie 寫入，回 `403 ORIGIN_FORBIDDEN`）；(d) `X-Request-Id` 白名單 `^[A-Za-z0-9._-]{1,64}$`、記錄 route template 禁記 query string 之去識別 JSON 日誌與可選 Sentry（`include_local_variables=False` + `before_send` 脫敏）；新增 `tests/test_ops_security.py` 並更新 `tests/conftest.py` 補上同源 `Origin` 驗證通過（`uv run pytest tests/test_ops_security.py`）。
- [x] 3.2 於 `src/scheduling/api.py` 新增 `GET /healthz`（零 DB 查詢 Liveness）與 `GET /readyz`（預設僅檢查執行器存活不打 DB，帶 `?deep=1` 主動執行 `SELECT 1` 與執行器檢核，異常回 `503`），於 `tests/test_ops_security.py` 驗證 `/healthz` 不觸發 DB 查詢及 `/readyz?deep=1` 正常 `200`／異常 `503`（`uv run pytest tests/test_ops_security.py -k health`）。

## 4. 前端展開帳號選單、防誤觸刪帳、Blob 列印相容、ErrorBoundary 與法律靜態頁（`UI-REQ-021` / `UI-REQ-026` / `UI-REQ-006` / `UI-REQ-018`）

- [x] 4.1 更新 `web/src/auth.tsx`（讀取 `features.emailDeliveryEnabled`、新增 `deleteAccount()` 與 `rotateGuestSessionId()`、統一攔截 `401` 同步登出其他分頁）；新增 `web/src/AccountMenu.tsx`（分隔線＋紅字「刪除帳號」、確認對話框預設焦點在「取消」＋單擊「我了解刪除後無法復原」勾選框＋不影響 Google 帳號提示、刪後顯示完成橫幅）、`web/src/ErrorBoundary.tsx`（首選「不重整返回排班設定」保留訪客成果）與 `web/src/LegalPages.tsx`（`/privacy`、`/terms` 與頁尾聯絡回報入口）；更新 `web/src/App.tsx`、`web/src/ScheduleView.tsx`（依 `emailDeliveryEnabled` 隱藏寄送面板，並修復訪客 `blob:` 報告在主站 CSP 下的列印按鈕綁定）與 `web/src/style.css`（`npm --prefix web run build`）。
- [x] 4.2 更新 `tests/browser/test_browser_auth_and_split_storage.py` 與 `tests/browser/test_version_deliveries.py`：驗證展開選單登出與刪帳防誤觸流程（預設焦點在取消、勾選框啟用確認、硬刪零殘留、刪後橫幅、同帳號重登空白）、訪客 `blob:` 網頁報告在主站 CSP 下點擊列印鈕成功觸發 `window.print()`、預設隱藏郵件面板與顯式啟用回歸、`/privacy` `/terms` 路由直連，以及 `ErrorBoundary` 不重整復原（`npm --prefix web run build && uv run pytest tests/browser/test_browser_auth_and_split_storage.py tests/browser/test_version_deliveries.py -q`）。

## 5. CI 依賴安全稽核、依賴釘版、索引文件同步與全套回歸（`OPS-REQ-005`）

- [x] 5.1 釘死 `pyproject.toml` 之 `uvicorn` 版本並更新 `uv.lock`；更新 `.github/workflows/ci.yml` 移除殘留之 `fonts-noto-cjk` 並加入 PR 漏洞阻擋 Job（`npm --prefix web audit --omit=dev --audit-level=high` 與 `uv export --frozen --no-dev --no-emit-project` 搭配 `pip-audit`）；新增獨立 `.github/workflows/security-weekly.yml`（每週全量掃描）與 `.github/dependabot.yml`，並於本機實測前後端掃描指令通過。
- [x] 5.2 同步更新 `ARCHITECTURE.md`、`DESIGN.md`、`PLAN.md`、`AGENTS.md` 與 `docs/spec-writing.md`（補上 `service-operations` 與 `user-auth` 索引），最後執行完整建置與非 fuzz 測試套件驗證零回歸（`npm --prefix web run build && uv run pytest -m "not staffing_certified and not staffing_fuzz" -q`）。

## Workflow follow-up

- 待全部任務完成、測試通過並經使用者確認後，歸檔 `2026-12-25-prelaunch-account-deletion-security-and-ops` 並同步主規格，開立 PR 合併回 `main`。

## Verification summary (PR #23 P0/P1 review fixes)

- `npm --prefix web run build`：`tsc --noEmit && vite build` 通過（`dist/assets/index-taaLaYsQ.js`）。
- `openspec validate --all --strict`：`11 passed, 0 failed`。
- `npm --prefix web audit --package-lock-only --omit=dev --audit-level=high`：`found 0 vulnerabilities`。
- `uvx --from pip-audit==2.10.1 pip-audit -r requirements-prod.txt --no-deps --disable-pip`：`No known vulnerabilities found`。
- `uv run --locked pytest -m "not staffing_certified and not staffing_fuzz" -q`：首輪 `263 passed, 5 failed`（修補 canonical Base64URL、middleware 500 安全標頭、FK `IntegrityError` 區分、worker 函式 pickle 範圍與跨分頁保護路由測試）。
- 受影響模組回歸 `uv run --locked pytest tests/test_ops_security.py tests/test_auth.py tests/test_render_version_reports.py tests/test_deliver_selected_report.py tests/test_configuration.py tests/browser/test_browser_auth_and_split_storage.py tests/browser/test_version_reports.py -q`：`47 passed`（含 5 項修復全數通過）。

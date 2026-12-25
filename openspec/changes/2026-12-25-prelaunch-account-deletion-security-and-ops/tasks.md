# Tasks

## 1. 後端帳號永久硬刪除（`AUTH-REQ-004`）

- [ ] 1.1 於 `src/scheduling/repository.py` 新增 `list_active_run_ids(scope)` 與 `delete_account_workspace(user_id, workspace_id)`（單一 `BEGIN IMMEDIATE` 交易、開啟外鍵約束、依子表至父表徹底刪除所有資料且僅限 `kind='ACCOUNT'`），並更新 `src/scheduling/runner.py` 妥善處理因帳號刪除而中止之求解子行程；於 `tests/test_auth.py` 新增單元測試驗證硬刪除零殘留、不影響其他帳號與 `LOCAL` 工作空間保護（`uv run pytest tests/test_auth.py -k delete`）。
- [ ] 1.2 於 `src/scheduling/api.py` 新增 `DELETE /api/auth/account` 端點（驗證登入 Session、先取消進行中子行程、執行交易硬刪除並清除 Session Cookie），於 `tests/test_auth.py` 新增 API 測試驗證未登入回 `401`、已登入刪除後舊 Cookie 立即回 `401`、所有關聯表列數歸零且同一 Google 帳號重登為全新空白工作空間（`uv run pytest tests/test_auth.py`）。

## 2. 郵件寄出功能開關（預設關閉，`API-REQ-005` / `UI-REQ-006`）

- [ ] 2.1 於 `src/scheduling/api.py` 新增 `SCHEDULING_EMAIL_DELIVERY_ENABLED`（預設 `"0"`）與 `create_app(..., email_delivery_enabled=...)`，於 `GET /api/auth/me` 回傳 `features.emailDeliveryEnabled` 並在關閉時讓 `POST /api/reports/{reportId}/deliveries` 回傳 `503 FEATURE_DISABLED`；更新 `tests/test_deliver_selected_report.py` 同時驗證預設關閉回 `503` 與顯式啟用後既有寄送回歸通過（`uv run pytest tests/test_deliver_selected_report.py`）。

## 3. 安全標頭、寫入同源保護、受信任代理與健康／可觀測性（`OPS-REQ-001`～`OPS-REQ-004`）

- [ ] 3.1 新增 `src/scheduling/ops.py` 並於 `src/scheduling/api.py` 掛載：(a) 受信任代理標頭解析（`SCHEDULING_TRUSTED_PROXIES`）；(b) 全站安全標頭與主站 CSP（不覆寫報告專屬 `REPORT_HTML_CSP`，HTTPS 下附加 HSTS）；(c) 狀態變更 `/api/*` 請求 `Origin`/`Referer` 同源保護（`SCHEDULING_ALLOWED_ORIGINS`，違規回 `403 ORIGIN_FORBIDDEN`）；(d) 去識別結構化 JSON 請求日誌（回傳 `X-Request-Id`）與可選 `SENTRY_DSN` 初始化；新增 `tests/test_ops_security.py` 驗證安全標頭、報告 CSP 保留、跨站寫入 `403`、代理 HTTPS 辨識與日誌不含 Cookie／排休明細（`uv run pytest tests/test_ops_security.py`）。
- [ ] 3.2 於 `src/scheduling/api.py` 新增無須登入之 `GET /healthz`（Liveness）與 `GET /readyz`（檢查 DB `SELECT 1` 與 `RunExecutor` 執行緒存活，異常回 `503`），並於 `tests/test_ops_security.py` 驗證正常 `200` 與異常 `503` 回應（`uv run pytest tests/test_ops_security.py -k health`）。

## 4. 前端展開式帳號選單、刪帳確認、隱藏郵件面板與 `ErrorBoundary`（`UI-REQ-021` / `UI-REQ-006` / `OPS-REQ-004`）

- [ ] 4.1 更新 `web/src/auth.tsx` 讀取 `features.emailDeliveryEnabled` 並新增 `deleteAccount()` 動作；新增 `web/src/AccountMenu.tsx` 與 `web/src/ErrorBoundary.tsx` 並更新 `web/src/App.tsx`、`web/src/style.css`：登入後右上角顯示可展開帳號選單（含「登出」與「刪除帳號」）、點擊「刪除帳號」顯示一次防呆確認對話框（無須再輸入 Email）並於確認後完成硬刪除返回未登入頁，同時以 `ErrorBoundary` 包裹應用程式根節點；更新 `web/src/ScheduleView.tsx` 依 `features.emailDeliveryEnabled` 隱藏郵件寄送介面（`npm --prefix web run build`）。
- [ ] 4.2 更新 `tests/browser/test_browser_auth_and_split_storage.py` 與 `tests/browser/test_version_deliveries.py`：驗證展開帳號選單登出、展開選單刪除帳號（先取消不刪 → 再確認永久刪除並查 SQLite 零殘留、重登為空白帳號）、預設隱藏郵件寄送介面、顯式開啟郵件旗標維持既有寄送回歸，以及 `ErrorBoundary` 復原畫面（`npm --prefix web run build && uv run pytest tests/browser/test_browser_auth_and_split_storage.py tests/browser/test_version_deliveries.py -q`）。

## 5. CI 依賴安全稽核、文件同步與全套回歸（`OPS-REQ-005`）

- [ ] 5.1 更新 `.github/workflows/ci.yml` 新增前後端依賴安全稽核 Job（`npm --prefix web audit --audit-level=high` 與 `pip-audit`、PR 與每週排程觸發），並新增 `.github/dependabot.yml`；於本機實測前後端稽核指令通過無高風險漏洞。
- [ ] 5.2 同步更新 `ARCHITECTURE.md`、`DESIGN.md`、`PLAN.md`（修正已封存 `2026-12-17-google-oauth-and-split-storage` 連結並同步本變更之安全與維運模組），最後執行完整建置與非 fuzz 測試套件驗證零回歸（`npm --prefix web run build && uv run pytest -m "not staffing_certified and not staffing_fuzz" -q`）。

## Workflow follow-up

- 待全部任務完成、全套測試通過且經使用者確認後，歸檔 `2026-12-25-prelaunch-account-deletion-security-and-ops` 並同步主規格，開立 PR 合併回 `main`。
- 後續接續規劃 **Change B**（登入優先資源調度、忙線等待動畫／預估秒數與速率限制）與 **Change C**（Neon PostgreSQL 遷移、輕量化 `Dockerfile`／`docker-compose.yml` 與發布／回滾手冊）。

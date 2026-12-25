# Proposal

## Why

第一版本機驗收、瀏覽器列印／另存 PDF（6.1）與 Google OAuth 2.0 登入及三層分離儲存（6.2）均已完成，但在依 [docs/cloud-deployment-cost.md](../../../docs/cloud-deployment-cost.md) 進入初期 5～20 間診所全雲端試營運（Cloudflare Pages ＋一般雲端主機＋Neon PostgreSQL，並預留後續擴展架構）前，仍缺少關鍵的上線安全、維運與帳號治理能力：使用者無法自行刪除帳號與所有診所歷史資料、尚未暫時關閉第一版不開放的郵件寄出功能、後端尚無全站安全標頭／同源寫入保護／受信任代理標頭／`/healthz` 與 `/readyz` 健康探針／結構化日誌，且 CI 尚未納管前後端依賴漏洞掃描。

## What Changes

- **頁首展開式帳號選單與永久刪除帳號（硬刪除）**：
  - 已登入時，頁首右上方改顯示展開式帳號選單按鈕（呈現帳號識別），展開後提供「登出」與「刪除帳號」。
  - 點選「刪除帳號」後顯示防呆確認對話框，說明將永久刪除帳號、診所設定、所有月份排休及過去所有排班紀錄與班表且無法復原，由使用者直接點選確認刪除（無須再次輸入 Email）。
  - 新增 `DELETE /api/auth/account` 端點：中止該帳號尚在執行中的求解子行程，並於單一資料庫交易內依相依順序徹底硬刪除該帳號與所屬 `workspace_id` 全部資料（設定、月排休、排班工作與結果、報告、寄送、員工編號登記、冪等鍵、工作階段、使用者與工作空間），立即清除 Session Cookie；同一 Google 帳號日後再登入視為全新空白帳號。
- **第一版上線預設關閉郵件寄出功能**：
  - **BREAKING（預設行為調整）**：後端新增功能開關 `SCHEDULING_EMAIL_DELIVERY_ENABLED`（預設 `0` 關閉）；關閉時 `POST /api/reports/{reportId}/deliveries` 回傳 `503 FEATURE_DISABLED`，前端班表頁隱藏郵件寄送表單，專注月班表、凍結網頁報告與瀏覽器列印／另存 PDF（保留原資料庫結構與實作，待未來需要時開啟旗標即可恢復）。
- **上線安全加固與反向代理相容**：
  - 新增全站安全標頭 Middleware（`X-Content-Type-Options: nosniff`、`X-Frame-Options: DENY`、`Referrer-Policy`、`Permissions-Policy`、HTTPS 下啟用 `Strict-Transport-Security` 與主站 SPA CSP，同時保留凍結 HTML 報告既有 SHA-256 CSP）。
  - 新增狀態變更請求（`POST` / `PUT` / `PATCH` / `DELETE`）同源檢查（驗證 `Origin`／`Referer` 須符合請求來源或 `SCHEDULING_ALLOWED_ORIGINS` 白名單，不符回 `403 ORIGIN_FORBIDDEN`）。
  - 支援受信任反向代理標頭（`SCHEDULING_TRUSTED_PROXIES` 解析 `X-Forwarded-Proto` 與 `X-Forwarded-Host`），確保部署於 Cloudflare／反向代理後 OAuth 重新導向與 `Secure` Cookie 正確運作。
- **健康探針、可觀測性、前端容錯與 CI 安全稽核**：
  - 新增 `GET /healthz`（Liveness）與 `GET /readyz`（Readiness，驗證資料庫可連線與 [`RunExecutor`](../../../src/scheduling/runner.py) 存活）。
  - 新增去識別結構化 JSON 請求日誌（附 `request_id`、`latency_ms`、`auth_mode`、`workspace_id`，嚴格排除 Cookie、Token 與個人排休明細）及可選 `SENTRY_DSN` 錯誤追蹤掛勾（未設定時靜默不啟用）。
  - 前端最外層新增 React `ErrorBoundary` 友善中文復原畫面。
  - `.github/workflows/ci.yml` 新增前後端依賴安全掃描（`npm audit --audit-level=high` 與 `pip-audit`）並建立 `.github/dependabot.yml`。
- **對齊 PR #19 雲端規劃與待訂規格記錄**：
  - 於 `release-scope` 同步記錄第一版 5～20 間診所採 Cloudflare Pages ＋一般雲端主機＋Neon PostgreSQL（並預留 Redis ＋獨立 Worker 水平擴充路徑），且將「隱私權政策／服務條款頁」標註為 Google OAuth 正式發布前待補之前端靜態頁。
- **明確不納入本變更（拆為後續 Change B / Change C）**：
  - 登入優先資源調度、訪客忙線等待動畫／預估等待時間與 IP／帳號速率限制（下一階段 Change B）。
  - Neon PostgreSQL 儲存層遷移、輕量化 `Dockerfile`／`docker-compose.yml` 與發布／回滾手冊（下一階段 Change C，對應 `PLAN.md` 6.3–6.4）。
  - 隱私權政策與服務條款頁文案與前端頁面（列為待訂規格，後續另案處理）。

## Capabilities

### New Capabilities

- `service-operations`: 服務上線安全加固與維運基礎能力，涵蓋全站安全標頭與主站 CSP、寫入請求同源保護與受信任代理標頭、`/healthz` 與 `/readyz` 健康探針、去識別結構化日誌與可選錯誤追蹤、前端容錯邊界及 CI 依賴漏洞稽核。

### Modified Capabilities

- `user-auth`: 新增帳號與診所工作空間全部資料永久刪除能力（`AUTH-REQ-004`）。
- `configuration-ui`: 調整 `UI-REQ-021` 頁首右上角登入後改為展開式帳號選單（含「登出」與「刪除帳號」）及一次防呆確認刪除流程。
- `schedule-view`: 調整 `UI-REQ-006`，第一版上線預設隱藏郵件寄送介面並保留網頁月班表、報告與瀏覽器列印／另存 PDF。
- `scheduling-service`: 調整 `API-REQ-005`，郵件寄送端點受預設關閉之功能開關控管。
- `release-scope`: 更新 `FUT-002`、`FUT-005` 與 `FUT-007`，對齊 PR #19 的 5～20 間診所 Neon PostgreSQL 部署規劃、帳號刪除納入首版能力，並將隱私權政策／服務條款頁列為 Google OAuth 正式發布前待補規格。

## Impact

- **後端程式**：`src/scheduling/api.py`、`src/scheduling/repository.py`、`src/scheduling/auth.py`、`src/scheduling/runner.py`，並新增安全標頭／同源檢查／結構化日誌／可選 Sentry 輔助模組 `src/scheduling/ops.py`。
- **前端程式**：`web/src/App.tsx`、`web/src/auth.tsx`、`web/src/ScheduleView.tsx`、`web/src/style.css`，並新增 `web/src/ErrorBoundary.tsx` 與 `web/src/AccountMenu.tsx`。
- **CI 與安全設定**：`.github/workflows/ci.yml`、`.github/dependabot.yml`。
- **測試與文件**：新增後端與 Playwright 瀏覽器測試（帳號選單與硬刪除、郵件寄送開關、安全標頭／同源拒絕、`/healthz` `/readyz`、ErrorBoundary），同步更新 `ARCHITECTURE.md`、`DESIGN.md`、`PLAN.md`（修正已封存 change 連結）。

# Proposal

## Why

第一版本機驗收、瀏覽器列印／另存 PDF（6.1）與 Google OAuth 2.0 登入及三層分離儲存（6.2）均已完成。依 [docs/cloud-deployment-cost.md](../../../docs/cloud-deployment-cost.md) 與 Issue #21 審查裁決，系統進入初期 5～20 間診所全雲端單一同源試營運（`Cloudflare Proxy → VPS Caddy → 單一 Docker 容器（FastAPI 同源提供 web/dist 與 /api/*）＋ 託管 PostgreSQL`）前，必須補齊關鍵的帳號治理、OAuth 上線門檻、安全防護與維運基礎能力：使用者自行永久刪除帳號、修補 OAuth Login CSRF、補齊 Google OAuth 正式發布必備的 `/privacy` 與 `/terms` 靜態頁、第一版確定性關閉郵件寄出、全站安全標頭／同源 Fail-Closed 防護／受信任代理鏈、`/healthz` `/readyz` 與去識別日誌、前端容錯邊界及 CI 依賴安全掃描。

## What Changes

- **Google OAuth 上線門檻修補（Login CSRF ＋ 法律靜態頁）**：
  - OAuth PKCE `state` 與 `code_verifier` 由程序記憶體 `_states` 改存短期簽章加密之 `HttpOnly; SameSite=Lax; Secure` Cookie，修補 Login CSRF、消除記憶體灌水 DoS 並為未來多副本無狀態化鋪路。
  - 新增最小可用版 `/privacy`（隱私權政策）與 `/terms`（服務條款）前端靜態頁，並於全站頁尾提供連結與聯絡回報入口，滿足 Google OAuth Consent Screen 正式發布與個資告知要求。
- **頁首展開式帳號選單與永久刪除帳號（硬刪除）**：
  - 已登入時，頁首右上方改顯示展開式帳號選單按鈕，展開後以分隔線拉開「登出」與紅字「刪除帳號」。
  - 點選「刪除帳號」後開啟確認對話框（預設焦點鎖在「取消」），明確加註「不會刪除或影響您的 Google 帳號」，提供單擊「我了解刪除後無法復原」勾選框解鎖「確認永久刪除」按鈕（無須重填 Email、不強跳 Google 重登）；刪除完成後呼叫 `rotateGuestSessionId()` 並顯示刪除完成橫幅，前端統一攔截 `401` 同步登出其他分頁。
  - 新增 `DELETE /api/auth/account`：於單一交易先鎖定驗證 `(user_id, workspace_id, kind='ACCOUNT')` → 立即刪除 `auth_sessions` 阻斷並發寫入 → 查出活躍 `run_id` → 子至父硬刪 13 表 → Commit 後呼叫 `cancel_runs()` 與取消待寄佇列；同步修正 `RunExecutor` 在 `update_run_progress` 回傳 `False`（工作已被刪）時立即終止子行程並避免 `_cancelled_run_ids` 無限成長。
- **第一版上線確定性關閉郵件寄出功能**：
  - **BREAKING（預設行為調整）**：後端新增 `SCHEDULING_EMAIL_DELIVERY_ENABLED`（預設 `0` 關閉）；關閉時不啟動 `DeliveryService` 背景執行緒，且 `POST /api/reports/{reportId}/deliveries`、`GET /api/reports/{reportId}/deliveries` 與 `GET /api/deliveries/{deliveryId}` 統一於第一順位確定性回傳 **`403 Forbidden`（`FEATURE_DISABLED`）**（不使用 `503` 以免污染 5xx 告警與誤觸前端 5xx 重試）；前端隱藏郵件寄送面板。
- **安全標頭、CSP、受信任代理鏈與 Fail-Closed 同源防護**：
  - 新增統一設定模組 `src/scheduling/config.py`（相容既有 `COOKIE_SECURE` 與 `SCHEDULING_COOKIE_SECURE`，並補齊 `auth_logout` `delete_cookie` 之 `secure`/`httponly`/`samesite` 屬性）。
  - 新增全站安全標頭、主站 CSP 與 `web/dist/assets/*` 長快取標頭；修復主站 CSP 透過 `blob:` 破壞訪客報告列印鈕的問題（`ScheduleView.tsx` 由父視窗 `load` 綁定 `#print-report-btn` 或改同源 `/report-print.js`），並補齊 `REPORT_HTML_CSP` 之 `frame-ancestors 'none'; base-uri 'none'; form-action 'none'`。
  - 於 `src/scheduling/ops.py` 實作單一 ASGI `TrustedProxyMiddleware`（取代忽略 `X-Forwarded-Host` 的 `uvicorn.ProxyHeadersMiddleware`）；正式環境禁止 `SCHEDULING_TRUSTED_PROXIES=*`，強制明確 CIDR；客戶端 IP 由 `X-Forwarded-For` 右向左剝除受信任代理取得，僅顯式設 `SCHEDULING_TRUST_CF_HEADER=1` 才讀 `CF-Connecting-IP`；正式環境強制設定 `SCHEDULING_PUBLIC_ORIGIN` 與 `GOOGLE_REDIRECT_URI`。
  - 狀態變更端點對帶 Session Cookie 的寫入採 **Fail-Closed 同源保護**：明確拒絕 `Origin: null`、`Sec-Fetch-Site != same-origin` 與缺乏有效來源標頭之帶 Cookie 寫入（回 `403 ORIGIN_FORBIDDEN`）。
- **健康探針、去識別日誌、前端容錯邊界與 CI 依賴安全稽核**：
  - 新增 `GET /healthz`（Liveness，零 DB 查詢，供容器與外部監控定時探活）與 `GET /readyz`（Readiness，僅供發布冒煙或 `?deep=1` 主動檢核 DB 與執行器，禁止高頻定時打 DB 以免喚醒休眠資料庫）。
  - 去識別結構化 JSON 請求日誌：`X-Request-Id` 嚴格白名單 `^[A-Za-z0-9._-]{1,64}$`、記錄 FastAPI route template 且禁記 query string；可選 Sentry 強制 `include_local_variables=False` ＋ `before_send` 脫敏。
  - 前端 `ErrorBoundary` 歸入前端能力，提供首選「不重整返回排班設定」（避免重整觸發 `pagehide` 清光訪客成果）。
  - CI 新增獨立安全稽核：後端用 `uv export --frozen --no-dev --no-emit-project` 搭配 `pip-audit`、前端 PR 用 `npm --prefix web audit --omit=dev --audit-level=high`、每週全量掃描拆獨立 workflow、新增 `.github/dependabot.yml`；順手移除 `ci.yml` 殘留的 `fonts-noto-cjk` 並釘死 `pyproject.toml` 之 `uvicorn` 版本。
- **明確不納入本變更（對齊 Change B / Change C）**：
  - 登入優先佇列、訪客忙線排隊動畫與速率限制由 Change B 處理；託管 PostgreSQL 遷移、單容器交付與 R2 備份由 Change C 處理。
  - 明確不採納：刪帳不強制 Google `prompt=login` 重認證。

## Capabilities

### New Capabilities

- `service-operations`: 後端上線安全加固與維運基礎能力，涵蓋全站安全標頭與報告 CSP 補全、Fail-Closed 寫入同源保護與受信任代理鏈、`/healthz` 與按需 `/readyz` 健康探針、去識別結構化日誌與可選錯誤追蹤、CI 依賴安全稽核。

### Modified Capabilities

- `user-auth`: 修補 `AUTH-REQ-001`（OAuth PKCE `state`/`code_verifier` 改短期簽章加密 Cookie 修補 Login CSRF）並新增 `AUTH-REQ-004`（帳號與工作空間全部資料原子硬刪除）。
- `configuration-ui`: 更新 `UI-REQ-021`（頁首展開式帳號選單、分隔線＋紅字刪除帳號、預設焦點在取消＋確認勾選框＋不影響 Google 帳號提示、刪後輪換訪客識別與跨分頁 401 同步登出），並新增 `UI-REQ-026`（前端容錯邊界首選不重整復原與 `/privacy`、`/terms` 法律靜態頁及聯絡入口）。
- `schedule-view`: 更新 `UI-REQ-006`（預設隱藏郵件寄送介面）與 `UI-REQ-018`（補齊訪客 `blob:` 網頁報告在主站 CSP 下的列印按鈕正常運作）。
- `scheduling-service`: 更新 `API-REQ-005`（郵件功能開關預設關閉、不啟動背景執行緒、固定檢核順序且 POST/GET 寄送端點一致回傳 `403 FEATURE_DISABLED`）。
- `release-scope`: 更新 `FUT-002`、`FUT-005`、`FUT-007`（規格層採供應商中立用語、定案單一同源拓樸、納入帳號硬刪除與 `/privacy` `/terms` 最小上線頁面）。

## Impact

- **後端程式**：新增 `src/scheduling/config.py`、`src/scheduling/ops.py`；修改 `src/scheduling/api.py`、`src/scheduling/auth.py`、`src/scheduling/repository.py`、`src/scheduling/runner.py`、`src/scheduling/reporting.py`；`pyproject.toml` 釘死 `uvicorn` 版本。
- **前端程式**：新增 `web/src/AccountMenu.tsx`、`web/src/ErrorBoundary.tsx`、`web/src/LegalPages.tsx`；修改 `web/src/App.tsx`、`web/src/auth.tsx`、`web/src/ScheduleView.tsx`、`web/src/style.css`。
- **CI 與文件**：修改 `.github/workflows/ci.yml`、新增 `.github/workflows/security-weekly.yml` 與 `.github/dependabot.yml`；更新 `ARCHITECTURE.md`、`DESIGN.md`、`PLAN.md`、`AGENTS.md` 與 `docs/spec-writing.md`。

# 整體技術設計

第一版要在單一本機工作空間重現一次月排班：管理者能找回當次輸入，系統能獨立核對指派，報告能追溯到同一次結果。以下記錄跨模組共同遵循的技術需求。已接通的模組與資料流見 [架構圖](ARCHITECTURE.md)。

## 技術選擇與落地狀態

| 範圍 | 技術與用途 | 目前狀態 |
|---|---|---|
| 使用者介面 | React、TypeScript、Vite。頁首整合 Google OAuth 展開式帳號選單（登出／防誤觸永久刪帳）；內建 `ErrorBoundary`、`/privacy` `/terms` 法律頁與 CSP 相容訪客 `blob:` 列印。 | 設定、工作進度、歷次班表與報告（寄送依後端開關隱藏）、建議人數說明頁、帳號選單與法律頁均已落地。[前端入口](web/src/App.tsx) · [認證與跨分頁同步](web/src/auth.tsx) · [帳號選單](web/src/AccountMenu.tsx) · [錯誤邊界](web/src/ErrorBoundary.tsx) · [法律頁](web/src/LegalPages.tsx) |
| 應用與契約 | Python、FastAPI、Pydantic。集中環境設定（`config.py`），驗證分離診所設定、當月排休與完整合成契約，依 Session Cookie 或訪客暫存識別分流。 | 已接通 `/healthz`、`/readyz`、`/api/auth/*`（含 `DELETE /account`）、`/api/clinic-settings`、`/api/monthly-leaves`、`/api/guest/*`、`/api/runs`、`/api/reports`、`/api/deliveries`（預設關閉回 `403 FEATURE_DISABLED`）。[HTTP 入口](src/scheduling/api.py) · [環境設定](src/scheduling/config.py) · [認證](src/scheduling/auth.py) |
| 安全與維運 | 純 ASGI `TrustedProxyMiddleware`（禁 `*` CIDR、XFF 右向左剝除、不讀動態 `X-Forwarded-Host`）與 `SecurityAndObservabilityMiddleware`（安全標頭、主站 CSP、`/assets/*` 長快取、Fail-Closed 同源防護、`X-Request-Id`、route template 去識別 JSON 日誌、可選脫敏 Sentry）。 | 已落地並納入 CI 漏洞掃描（`ci.yml`、`security-weekly.yml`、`dependabot.yml`）與 `uvicorn==0.54.0` 釘版。[安全與觀測中介層](src/scheduling/ops.py) · [報告 CSP](src/scheduling/reporting.py) |
| 運算與驗證 | OR-Tools CP-SAT 表達硬條件與十九順位嚴格最佳化；獨立驗證器依來源資料檢核正常與回補結果。 | 已完整落地並納入多規模人力認證與隨機休假 Fuzz 驗證。[舒適公平型規格](openspec/specs/comfort-scheduling/spec.md) |
| 持久化與訪客暫存 | Python sqlite3（v1–v4 migration）與純記憶體 `EphemeralGuestStore`。帳號刪除於單一交易先砍 `auth_sessions` 再子至父硬刪 13 表（禁刪 `LOCAL`）；未登入訪客零 SQLite 寫入。 | 已落地並通過跨帳號隔離、13 表硬刪與關頁清除驗證。[v4 結構](src/scheduling/schema_v4.sql) · [訪客暫存](src/scheduling/ephemeral.py) · [目標資料契約](openspec/specs/schedule-data/spec.md) |
| 背景工作與交付 | 獨立 `spawn` 子行程求解、Jinja2 產生列印友善 HTML（瀏覽器列印／另存 PDF）；郵件寄送由 `SCHEDULING_EMAIL_DELIVERY_ENABLED` 控制（預設 `"0"` 不啟動背景執行緒）。 | 已落地並驗證重啟復原、刪帳即時中止子行程與取消待寄佇列、預設關閉確定性 `403` 收口。[背景排程器](src/scheduling/runner.py) · [報告服務](src/scheduling/report_service.py) · [寄送服務](src/scheduling/delivery_service.py) |

## 跨模組需求

1. **輸入可追溯。** 設定使用穩定 ID 引用班別、職務與人員。已登入帳號分離覆寫診所設定與當月排休，建立排班版本時將當下診所設定、當月排休與有效政策凍結為不可變 `input_json` 快照，確保後續覆寫不影響既有歷史班表與報告。[資料契約](openspec/specs/schedule-data/spec.md) · [儲存實作](src/scheduling/repository.py)
2. **求解結果可獨立核對。** 舒適公平型依序處理正常班與回補。公平性比較遵守已核准的十九順位與精確比例；每次交付均需檢核硬條件並重算指標。應分別呈現合法可行、已證明最優、已證明無解及限時未取得解。時數達標型另有自己的政策與核准流程。[舒適公平型運算與驗收](openspec/specs/comfort-scheduling/spec.md) · [時數達標型](openspec/specs/release-scope/spec.md)
3. **報告跟隨選定版本。** 正常班與最終結果各有快照，歷史畫面、凍結網頁報告、瀏覽器列印／另存 PDF 與（啟用後之）已登入郵件均指向管理者選定的版本。求解、報告與寄送分別記錄狀態，郵件關閉或失敗時仍可查閱班表與列印報告。[後端交付規格](openspec/specs/scheduling-service/spec.md) · [前端操作規格](openspec/specs/schedule-view/spec.md)
4. **工作空間隔離、無狀態 OAuth、同源防護與帳號硬刪除。** 每個 Google OAuth 2.0 註冊帳號對應唯一一個 `ACCOUNT` 工作空間，PKCE `state`／`code_verifier` 存於短期簽章加密 `HttpOnly` Cookie（`scheduling_oauth_txn`）防禦 Login CSRF。所有帶 Session Cookie 之狀態變更 API 執行 Fail-Closed 同源驗證（拒 `Origin: null`、跨站 `Sec-Fetch-Site` 與缺來源標頭）。`DELETE /api/auth/account` 單一交易砍 Session 後硬刪 13 表並中止進行中子行程與待寄工作；`runner.py` 遇 `update_run_progress == False` 立即中止子行程。
5. **探針不喚醒休眠資料庫與去識別觀測。** `GET /healthz` 與預設 `GET /readyz` 不執行 DB 查詢（僅 `?deep=1` 執行 `SELECT 1`），避免高頻監控阻礙託管資料庫自動休眠。結構化 JSON 日誌僅記錄 FastAPI 路由樣板，嚴禁記錄 query string、Cookie 或員工排休明細；`X-Request-Id` 依白名單正則 `^[A-Za-z0-9._-]{1,64}$` 檢核。

## 建置與驗證

Python 由 uv 依 [.python-version](.python-version)、[pyproject.toml](pyproject.toml)（已釘死 `uvicorn==0.54.0`）與 [uv.lock](uv.lock) 重建；前端由 nvm 選用 [.nvmrc](.nvmrc) 指定的 Node.js，再由 npm 依 [套件宣告](web/package.json) 與 [鎖檔](web/package-lock.json) 建置。PR CI 強制執行生產環境 `npm audit --omit=dev --audit-level=high` 與 `pip-audit` 阻擋高危漏洞；另有每週全量掃描（`security-weekly.yml`）與 Dependabot。

pytest 驗證契約、保存交易與求解規則，Playwright 驗證管理者從瀏覽器完成的操作。小型窮舉案例用來核對公平性順位；完整月份需另行驗證求解、版本及報告。診所端到端驗收使用[已核准的實際參數](docs/clinic-profile.md)，執行結果記在對應 [OpenSpec change](openspec/changes/) 的 tasks.md。

| 操作 | 根目錄命令 |
|---|---|
| 重建 Python 與前端環境 | 依序執行 `uv sync --locked`、`nvm use`、`npm --prefix web ci` |
| 驗證公平性、完整應用或瀏覽器操作 | `uv run --locked python -m pytest tests/test_scoring.py -q`、`uv run --locked python -m pytest tests -q`、`uv run --locked python -m pytest tests/browser -q` |
| 建置網頁、開啟同源服務 | `npm --prefix web run build`，再執行 `uv run --locked python -m uvicorn scheduling.api:app --app-dir src --host 127.0.0.1 --reload` |
| 啟動前端開發服務 | `npm --prefix web run dev` |

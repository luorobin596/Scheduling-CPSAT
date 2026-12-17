# 整體技術設計

第一版要在單一本機工作空間重現一次月排班：管理者能找回當次輸入，系統能獨立核對指派，報告能追溯到同一次結果。以下記錄跨模組共同遵循的技術需求。已接通的模組與資料流見 [架構圖](ARCHITECTURE.md)。

## 技術選擇與落地狀態

| 範圍 | 技術與用途 | 目前狀態 |
|---|---|---|
| 使用者介面 | React、TypeScript、Vite。頁首整合 Google OAuth 登入／登出；設定頁支援登入凍結診所設定、跳轉當月排休與訪客分頁暫存。 | 設定、工作進度、歷次班表與報告／寄送、建議人數說明頁均已落地。[前端入口](web/src/App.tsx) · [認證與訪客工作階段](web/src/auth.tsx) |
| 應用與契約 | Python、FastAPI、Pydantic。驗證分離診所設定、當月排休與完整合成契約，依 Session Cookie 或訪客暫存識別分流。 | 已接通 `/api/auth/*`、`/api/clinic-settings`、`/api/monthly-leaves`、`/api/guest/*`、`/api/runs`、`/api/reports`、`/api/deliveries`。[HTTP 入口](src/scheduling/api.py) · [契約](src/scheduling/contracts.py) · [認證](src/scheduling/auth.py) |
| 運算與驗證 | OR-Tools CP-SAT 表達硬條件與十九順位嚴格最佳化；獨立驗證器依來源資料檢核正常與回補結果。 | 已完整落地並納入多規模人力認證與隨機休假 Fuzz 驗證。[舒適公平型規格](openspec/specs/comfort-scheduling/spec.md) |
| 持久化與訪客暫存 | Python sqlite3（v1–v4 migration）與純記憶體 `EphemeralGuestStore`。已登入帳號以 `clinic_settings`（單筆覆寫）、`monthly_leaves`（按月單筆覆寫）、`runs`（多筆凍結快照）分離保存；未登入訪客零 SQLite 寫入。 | 已落地並通過跨帳號隔離與關頁清除驗證。[v4 結構](src/scheduling/schema_v4.sql) · [訪客暫存](src/scheduling/ephemeral.py) · [目標資料契約](openspec/specs/schedule-data/spec.md) |
| 背景工作與交付 | 獨立 `spawn` 子行程求解、Jinja2 產生列印友善 HTML（瀏覽器列印／另存 PDF），已登入帳號可選受控 SMTP 寄送。 | 已落地並驗證重啟復原、同版凍結快照與訪客零寄送隔離。[背景排程器](src/scheduling/runner.py) · [報告服務](src/scheduling/report_service.py) |

## 跨模組需求

1. **輸入可追溯。** 設定使用穩定 ID 引用班別、職務與人員。已登入帳號分離覆寫診所設定與當月排休，建立排班版本時將當下診所設定、當月排休與有效政策凍結為不可變 `input_json` 快照，確保後續覆寫不影響既有歷史班表與報告。[資料契約](openspec/specs/schedule-data/spec.md) · [儲存實作](src/scheduling/repository.py)
2. **求解結果可獨立核對。** 舒適公平型依序處理正常班與回補。公平性比較遵守已核准的十九順位與精確比例；每次交付均需檢核硬條件並重算指標。應分別呈現合法可行、已證明最優、已證明無解及限時未取得解。時數達標型另有自己的政策與核准流程。[舒適公平型運算與驗收](openspec/specs/comfort-scheduling/spec.md) · [時數達標型](openspec/specs/release-scope/spec.md)
3. **報告跟隨選定版本。** 正常班與最終結果各有快照，歷史畫面、凍結網頁報告、瀏覽器列印／另存 PDF 與已登入郵件均指向管理者選定的版本。求解、報告與寄送分別記錄狀態，寄送失敗時仍可查閱班表。[後端交付規格](openspec/specs/scheduling-service/spec.md) · [前端操作規格](openspec/specs/schedule-view/spec.md)
4. **工作空間與訪客隔離由後端強制執行。** 每個 Google OAuth 2.0 註冊帳號對應唯一一個 `ACCOUNT` 工作空間，所有 API 嚴格限定目前有效 Session Cookie 所屬工作空間；未登入訪客採分頁專屬 `X-Guest-Session-Id` 於記憶體執行與檢視，不寫入 SQLite 並於關頁 `sendBeacon` 或閒置 TTL 釋放。正式對外上線前仍須依 FUT-005 完成 HTTPS 與反向代理驗收。[網站範圍與上線條件](openspec/specs/release-scope/spec.md)

## 建置與驗證

Python 由 uv 依 [.python-version](.python-version)、[pyproject.toml](pyproject.toml) 與 [uv.lock](uv.lock) 重建；前端由 nvm 選用 [.nvmrc](.nvmrc) 指定的 Node.js，再由 npm 依 [套件宣告](web/package.json) 與 [鎖檔](web/package-lock.json) 建置。正式應用從專案根目錄執行下列命令，validation/ 使用獨立環境。

pytest 驗證契約、保存交易與求解規則，Playwright 驗證管理者從瀏覽器完成的操作。小型窮舉案例用來核對公平性順位；完整月份需另行驗證求解、版本及報告。診所端到端驗收使用[已核准的實際參數](docs/clinic-profile.md)，執行結果記在對應 [OpenSpec change](openspec/changes/) 的 tasks.md。

| 操作 | 根目錄命令 |
|---|---|
| 重建 Python 與前端環境 | 依序執行 `uv sync --locked`、`nvm use`、`npm --prefix web ci` |
| 驗證公平性、完整應用或瀏覽器操作 | `uv run --locked python -m pytest tests/test_scoring.py -q`、`uv run --locked python -m pytest tests -q`、`uv run --locked python -m pytest tests/browser -q` |
| 建置網頁、開啟同源服務 | `npm --prefix web run build`，再執行 `uv run --locked python -m uvicorn scheduling.api:app --app-dir src --host 127.0.0.1 --reload` |
| 啟動前端開發服務 | `npm --prefix web run dev` |

# 整體技術設計

第一版要在單一本機工作空間重現一次月排班：管理者能找回當次輸入，系統能獨立核對指派，報告能追溯到同一次結果。以下記錄跨模組共同遵循的技術需求。已接通的模組與資料流見 [架構圖](ARCHITECTURE.md)。

## 技術選擇與落地狀態

| 範圍 | 技術與用途 | 目前狀態 |
|---|---|---|
| 使用者介面 | React、TypeScript、Vite。設定頁處理草稿與操作回饋，透過同源 HTTP API 存取資料。 | 已用於設定流程；班表、歷史與報告頁待開發。[前端入口](web/src/App.tsx) |
| 應用與契約 | Python、FastAPI、Pydantic。後端驗證型別、引用及排休衝突，再協調儲存與求解。 | 設定讀寫已接通；建立及查詢排班工作的 API 屬後續切片。[HTTP 入口](src/scheduling/api.py) · [契約](src/scheduling/contracts.py) |
| 運算與驗證 | OR-Tools CP-SAT 表達硬條件與嚴格優先順位；獨立驗證器依來源資料檢核結果。 | 已有正常班可行性、獨立硬條件檢核及有限候選比較。完整月模型與回補待整合。[舒適公平型規格](openspec/specs/comfort-scheduling/spec.md) |
| 持久化 | Python sqlite3 與本機 SQLite。以工作空間、月份及版本識別設定；交易保護同時編輯與重試。 | 已保存設定版本及有效政策。排班工作、結果快照與報告資料表仍在設計範圍。[現行 schema](src/scheduling/schema.sql) · [目標資料契約](openspec/specs/schedule-data/spec.md) |
| 背景工作與交付 | 目前提案採獨立 Python 行程求解、Jinja2 產生 HTML、Chromium 輸出 PDF，再按管理者選擇透過 SMTP 寄送。 | 工作狀態、重啟復原與版本一致性須隨對應功能驗收。[執行與交付設計](openspec/changes/archive/2026-11-26-migrate-scheduling-specifications/design-contracts.md) |

## 跨模組需求

1. **輸入可追溯。** 設定使用穩定 ID 引用班別、職務與人員。保存設定時保留有效政策；建立排班時應固定輸入版本，區分原始排休、推導的指定班與實際指派。既有設定讀寫使用基底版本檢查與冪等鍵，避免舊草稿覆寫新設定或重試產生第二個版本。[資料契約](openspec/specs/schedule-data/spec.md) · [儲存實作](src/scheduling/repository.py)
2. **求解結果可獨立核對。** 舒適公平型依序處理正常班與回補。公平性比較遵守已核准的十九順位與精確比例；每次交付均需檢核硬條件並重算指標。應分別呈現合法可行、已證明最優、已證明無解及限時未取得解。時數達標型另有自己的政策與核准流程。[舒適公平型運算與驗收](openspec/specs/comfort-scheduling/spec.md) · [時數達標型](openspec/specs/release-scope/spec.md)
3. **報告跟隨選定版本。** 正常班與最終結果各有快照，歷史畫面、HTML、PDF 與郵件均須指向管理者選定的版本。求解、報告與寄送分別記錄狀態，寄送失敗時仍可查閱班表。寄送結果不明時的處理依後端重試設計。[後端交付規格](openspec/specs/scheduling-service/spec.md) · [前端操作規格](openspec/specs/schedule-view/spec.md)
4. **工作空間由後端決定。** 本機使用單一 LOCAL 工作空間。網站初期規劃一個註冊帳號管理一間診所，訪客使用獨立暫存範圍；設定、工作、結果與報告均須沿用同一歸屬。訪客清理期限、部署平台及後續儲存方案仍待確認。對外上線前應依 FUT-005 完成 HTTPS 與代理驗收。[網站範圍與上線條件](openspec/specs/release-scope/spec.md)

## 建置與驗證

Python 由 uv 依 [.python-version](.python-version)、[pyproject.toml](pyproject.toml) 與 [uv.lock](uv.lock) 重建；前端由 nvm 選用 [.nvmrc](.nvmrc) 指定的 Node.js，再由 npm 依 [套件宣告](web/package.json) 與 [鎖檔](web/package-lock.json) 建置。正式應用從專案根目錄執行下列命令，validation/ 使用獨立環境。

pytest 驗證契約、保存交易與求解規則，Playwright 驗證管理者從瀏覽器完成的操作。小型窮舉案例用來核對公平性順位；完整月份需另行驗證求解、版本及報告。診所端到端驗收使用[已核准的實際參數](docs/clinic-profile.md)，執行結果記在對應 [OpenSpec change](openspec/changes/) 的 tasks.md。

| 操作 | 根目錄命令 |
|---|---|
| 重建 Python 與前端環境 | 依序執行 `uv sync --locked`、`nvm use`、`npm --prefix web ci` |
| 驗證公平性、完整應用或瀏覽器操作 | `uv run --locked python -m pytest tests/test_scoring.py -q`、`uv run --locked python -m pytest tests -q`、`uv run --locked python -m pytest tests/browser -q` |
| 建置網頁、開啟同源服務 | `npm --prefix web run build`，再執行 `uv run --locked python -m uvicorn scheduling.api:app --app-dir src --host 127.0.0.1 --reload` |
| 啟動前端開發服務 | `npm --prefix web run dev` |

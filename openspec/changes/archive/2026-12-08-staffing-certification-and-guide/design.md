# Design

## Context

詳見 [proposal.md](proposal.md)。現行系統已完成第一版 12 項切片、`CPF-REQ-033` L04 收斂強化、雙向 AC 偏差（PR #13）與報告 `report-3` 紅字對齊（PR #14）。透過對 `main`（`20ebda0`）進行唯讀實測（30s／60s／120s 預算）得到下列客觀基準：

- **對外保證認證區**：`N=3/4`、`N=3/5`（同日至少 3 人出勤）、`N=3/5+兒童`、`N=4/6`、`N=5/7` 於 30s–60s 內可穩定達成 `proven_prefix = 17/19` 且 `late_deficit = 0`、雙向 `ac_deviation = 0`、`early_deficit = 0`（密集半日休實際診所 2026-12 達 `0/0/0` 且 `proven_prefix = 16/19`）。
- **L18–L19 現行求解瓶頸**：單執行緒 CP-SAT（`num_search_workers = 1`）即使給滿正式預設 120s，仍會卡在 L18（`other_weekly_dispersion_sum`，多週 BC/AB 平方離散總和），連帶阻擋 L19。
- **數學下限與大場瓶頸**：
  - `N=2/3`（任何正常上班週）：在 `minimumFullTime = 1` 且每人每日最多 2 節下，無論當日 2 人或 3 人出勤，只要 `C = 2` 就強制至少 1 人上 AC；3 人各 3 晚＝9 晚至少需 4 天 `C = 2` ⇒ 必有 `≥ 4` 次 AC（大於 3 人合計目標 3 次），實測已證明 L09–L10 最優仍具 `ac_deviation = 2`。
  - `N=4/7`：平日 C 班總格數 `5 × 4 = 20 < 7 × 3 = 21`，無休假週數學上必然缺晚班。
  - `N=5/8`、`N=6/9`、`N=6/10`：無休假或少休假週被迫 AC 數高（`S − N = 3..4`），且現行求解器在 120s 內停於 L09／L13。

本變更在**不修改任何排班運算核心程式碼**的前提下，完成測試套件整併與認證升級、GitHub Actions CI 與上線後獨立執行流程，以及前端 `/staffing-guide` 建議人數說明頁。

## Goals / Non-Goals

**Goals:**
1. 將 4 份重疊矩陣／分層測試整併為單一乾淨、無重複且不污染 Git 工作樹的認證測試套件（`tests/staffing_matrix_helpers.py` + `tests/test_staffing_certification.py` + 保留 `tests/test_layer1_infeasible_boundaries.py`），並無損保留所有獨有覆蓋情境。
2. 對「對外保證認證區」強制執行硬斷言：`verify_final_snapshot == ()`、`independent_score` 一致、`proven_prefix >= 17`（密集半日休 2026-12 實診所 `>= 16`）、`late_deficit == 0`、雙向 `ac_deviation == 0`、`early_deficit == 0`、`final_shortfall <= normal_shortfall`；對「已知數學／效能限制區」強制執行 100% 合規斷言並如實輸出數據。
3. 建立兩條 GitHub Actions 工作流程（`ci.yml` 與 `staffing-certification.yml`），讓每次 PR、夜間排程、發版前與網站上線後都能純記憶體獨立驗證並留存認證報告 Artifacts。
4. 新增前端 `/staffing-guide`「建議人數」唯讀頁面（與 FastAPI SPA 路由轉發），以清楚對照表與白話說明呈現兩大區域與估算基準。

**Non-Goals:**
1. **不修改任何排班運算核心**：`solver.py`、`backfill.py`、`normal.py`、`scoring.py`、`validation.py`、`rest.py`、`calendar.py`、`staffing.py`、`contracts.py`、`exact_ratio.py`、`snapshots.py`、`reporting.py`、`mail.py` 一律零改動（L18–L19 與大場 L09／L13 優化留待未來獨立演算法提案）。
2. 不觸碰鎖定環境檔（`.python-version`、`uv.lock`、`tests/test_environment.py`）。
3. 不在正式上線的 FastAPI 應用進程內開放測試 API 端點，避免消耗正式服務 CPU 或觸碰正式 SQLite。

## Decisions

### Decision 1：分層 Pytest Marker 與預算／`stop_after_layer=17` 策略
- **選擇**：於 `pyproject.toml` 的 `[tool.pytest.ini_options]` 註冊三個 markers：`staffing_smoke`、`staffing_certified`、`staffing_fuzz`（僅新增 marker 宣告，不改 `[project]` 與依賴，不影響 `uv.lock`）。
  - **`staffing_smoke`**（PR 必跑，約 1–2 分鐘）：
    - `tests/test_layer1_infeasible_boundaries.py`（7 類共 8 個不可行邊界安全拒絕）。
    - 代表性保證規模快速驗證（`N=3/4`、`N=3/5+兒童`、`N=4/6`、`N=5/7`，設定 `stop_after_layer=17`），一旦證完 L01–L17 立即結束，無需在 L18 空轉。
    - 非四小時班別契約拒絕檢核（`FUT-009`）。
  - **`staffing_certified`**（完整認證，夜間／手動／發版前，約 5–8 分鐘）：
    - **對外保證認證區**：覆蓋 `N=3/4`、`N=3/5`、`N=3/5+兒童`（含實際 2026-12 診所資料）、`N=4/6`、`N=5/7` × 多元休假型態（常態均勻休假、不撞晚班之大量半日休、高度不均制度容量、集中撞期、未提交混用）與特殊結構（單日／連假 3 日特殊休診、28/30 天跨月、週六日皆休診、`SHARED` 共享計數、3 職務資格不均、固定班不代班停開、兩班制診所、偏晚／放寬／含週六週目標對照）。
      - 保證區核心規模案例使用 `stop_after_layer=17`（安全上限 60s–90s），確保 L01–L17 100% 證明最優（`proven_prefix == 17`）且 `late_deficit == 0`、`ac_deviation == 0`、`early_deficit == 0`（2026-12 實診所密集半日休強制 `proven_prefix >= 16` 且 `0/0/0`）。
      - 結構變化對照案例（如 `SHARED`、3 職務、固定班不代班停開、偏晚目標 `2/2/1`、兩班制、週六日休診）驗證雙階段 `verify_final_snapshot == ()`、分數重算一致與各專屬不變量（如 `role_closures >= 1`、零預排休額度、指定休診日無排班等）。
    - **已知數學／效能限制區**：`N=2/3`（含週內緩衝與全勤週）、`N=4/7`、`N=5/8`、`N=6/9`、`N=6/10`、`N=6/10+雙職務複合大場`、`N=3/3`（超緊供給 60%）。不設 `stop_after_layer`（使用固定預算 30s–45s），強制斷言 `verify_final_snapshot == ()`、分數一致與回補不退化，並將實際 `proven_prefix`、三項偏差與數學／效能分類寫入報表；另附一組不設 `stop_after_layer` 之 `N=3/5+兒童` 探測點追蹤 L18／L19 是否收斂。
  - **`staffing_fuzz`**（每週／手動，確定性隨機種子壓測）：
    - 對 5 個對外保證認證原型（純骨科 `N=3/4`、純骨科 `N=3/5`、完整 `docs/clinic-profile.md` 參數〔含無特殊休診與 `2026-12-25` 特殊休診〕、純骨科 `N=4/6`、純骨科 `N=5/7`）各跑確定性隨機休假劇本（預設每組 8 筆共 40 筆，可用 `FUZZ_SAMPLES_PER_ARCHETYPE` 覆寫；混用全天休、半日休與未提交），強制全部可行樣本通過 `verify_final_snapshot == ()`、分數一致與回補不退化，無解樣本必附非空 `diagnostics`，並按原型統計輸出 `proven_prefix >= 17` 與三項週目標 `0/0/0` 達標率。
- **為何不寫在 `conftest.py` 而寫在 `pyproject.toml`**：`pyproject.toml` 已有 `[tool.pytest.ini_options]`，新增 `markers` 是標準作法且經檢查 `tests/test_environment.py` 不鎖定 `pyproject.toml`，亦不改動 `uv.lock`。
- **報表輸出不污染 Git**：所有測試預設不寫任何檔案到 `openspec/changes/archive/` 或倉庫內；僅當設定環境變數 `STAFFING_REPORT_DIR` 時輸出 `certification-report.md`、`certification-report.json`、`fuzz-report.json`、`layer1-report.json`。

### Decision 2：4 份重複測試檔案之去重與獨有覆蓋對照
- 移除 4 份重複檔案：
  - `tests/test_backend_scenario_matrix.py`
  - `tests/test_layer2_pairwise_matrix.py`
  - `tests/test_layer3_random_leave_fuzz.py`
  - `tests/test_layer4_go_no_go_gate.py`
- 共用建構函式與獨立驗證輔助函式抽至 `tests/staffing_matrix_helpers.py`（供 `test_layer1_infeasible_boundaries.py` 與 `test_staffing_certification.py` 共用）。
- 所有獨有邊界（B1 高度不均容量 5 種容量、B2 大量半日休、B3 集中撞期、B4 未提交預排休、C1 2026-12 實診所資料、C2b 固定班不代班停開、C3 `SHARED`、C4 3 職務不均資格、D1a/D1b 單日與 3 日特殊休診、D2a/D2b 28/30 天跨月、D3 非 240 分鐘契約拒絕、D4 週六日休診零預排休、E1a/E1b/E2/E3 政策對照、F1 複合大場、F2 超緊 `N=3/3`）全數無損保留於 `tests/test_staffing_certification.py`；C2a 與 F3a/b/c 已完整由 `tests/test_layer1_infeasible_boundaries.py` 涵蓋。

### Decision 3：GitHub Actions 雙工作流程與上線後驗證方式
- **`.github/workflows/ci.yml`**（`pull_request` 與 `push` 到 `main`）：
  - `permissions: contents: read`、`concurrency` 取消舊同分支執行。
  - Job 1 `backend-and-smoke`：`actions/checkout@v4`、`astral-sh/setup-uv@v5` + `uv sync --locked`（自動讀 `.python-version` 3.12.14），執行：
    `uv run --locked pytest --ignore=tests/browser -m "not staffing_certified and not staffing_fuzz" -q`（包含全部既有單元／整合測試 + `test_layer1_infeasible_boundaries.py` + `staffing_smoke`）。
  - Job 2 `web-build`：`actions/checkout@v4`、`actions/setup-node@v4`（讀 `.nvmrc`）、`npm --prefix web ci`、`npm --prefix web run build`（執行 `tsc --noEmit && vite build`）。
  - （註：若未來擴充瀏覽器 CI，可於單獨 job 補 Chromium 安裝；本次 `ci.yml` 保持 < 3–4 分鐘輕量穩定。）
- **`.github/workflows/staffing-certification.yml`**（`schedule` 每日／每週 UTC 排程 + `workflow_dispatch` 手動觸發，可選 `suite: certified | fuzz | all`）：
  - 使用 `STAFFING_REPORT_DIR=reports/staffing` 執行 `pytest -m staffing_certified` 與／或 `pytest -m staffing_fuzz`，透過 `actions/upload-artifact@v4`（`if: always()`）上傳 Markdown 與 JSON 認證報告，並將摘要寫入 `$GITHUB_STEP_SUMMARY`。
  - **網站上線後執行**：完全復用同一套純記憶體測試（GitHub Actions 排程／手動點擊「Run workflow」，或於部署前／獨立容器執行同一條 `uv run --locked pytest -m staffing_certified` 命令），零資料庫依賴、不影響線上診所流量與正式資料。

### Decision 4：前端「建議人數」說明頁（`/staffing-guide`）與 SPA 路由
- **前端實作**：
  - 新增 `web/src/StaffingGuide.tsx`（純唯讀、無表單、無 API 依賴），直接內嵌靜態結構化資料表與說明段落，依既有配色與無障礙規範設計：
    - 頂部摘要卡片：舒適型週目標（`1 AC（含於 3 晚）／3 晚／2 早`，請假週依剩餘天數換算）與每週工時估算公式（`17N − 1`、每節 4 小時、全職 40 小時、建議供給 80%–100%）。
    - **主對照表（依每節需求 N = 2～6 呈現，清楚以狀態標籤區分兩大區域）**：
      - 欄位：`每節人數 N`、`每週需求工時`、`理論人數 (÷40)`、`建議正職人數`、`系統保證分區`（綠底「對外保證達標區」／琥珀底「已知數學／效能限制區」）、`週目標與收斂說明／實務建議`。
      - 清楚列出每個 `N` 下不同人數所屬分區（例如 `N=2` 區分有休假緩衝 vs 無休假週；`N=3` 含 `4 人`、`5 人`、`5 人＋兒童 4 固定班`；`N=4` 區分 `6 人`〔保證達標〕vs `7 人`〔晚班數學上限 `21 > 20`〕；`N=5` 區分 `7 人`〔保證達標〕vs `8 人`〔被迫 AC 與大場收斂限制〕；`N=6` 標示 `9～10 人` 屬限制區並說明兼職補班建議）。
    - **分區定義與數學限制白話說明區塊**：
      - 解釋「對外保證達標區」代表什麼（自動化測試已驗證 100% 合法合規、雙向 AC 與早晚班三項零偏差、19 層前 17 層已證明最優；並誠實標註第 18–19 層為現行求解瓶頸）。
      - 解釋兩個數學下限（晚班 `3S ≤ 5N` 與單日被迫 AC `S − N`）以及 `N=6` 為何吃緊。
      - 明確提醒「本表未納入兒童班等額外獨立固定班；若有額外獨立職務需求須另計人力」。
  - `web/src/App.tsx`：於 `<nav className="header-nav" aria-label="主要導覽">` 新增第 3 個連結 `建議人數`（`/staffing-guide`），設定 `aria-current={isStaffingGuide ? "page" : undefined}` 並正確切換 `<StaffingGuide />`。
  - `src/scheduling/api.py`：僅在現有 `/schedules` 路由下方新增 3 行 `@app.get("/staffing-guide", include_in_schema=False)` 回傳 `web/dist/index.html`（不動任何運算或 API 商業邏輯）。
  - `web/src/style.css`：沿用既有 `#174d43`／`#eef3f0`／`#dcfce7`／`#fef9c3` 設計語彙，新增語意化表格與狀態標籤樣式（維持 WCAG AA 對比與小螢幕水平捲動）。

## Risks / Trade-offs

- **[風險] 保證區某個休假組合在單一種子下偶發需要較多時間才能證完 L17** → 對策：對保證區案例設定合理安全上限預算（45s–90s）搭配 `stop_after_layer=17`（達標即提前返回，實測多數 5–25s 結束）；實作時實際完整跑過所有 `staffing_certified` 與 `staffing_fuzz` 案例，若發現任何特定組合真有數學下限或收斂問題，誠實向使用者回報而不私自降級門檻。
- **[風險] 移除舊測試後若遺漏某個邊界情境會造成回歸覆蓋退化** → 對策：於 `tasks.md` 逐項核對舊 4 檔的每一組獨有情境對照表，確保 100% 遷移後才刪除舊檔。
- **[風險] 主導覽新增第 3 個連結影響既有瀏覽器測試 `tests/browser/test_smoke.py`** → 對策：已盤點所有瀏覽器測試，僅 `test_smoke.py` 斷言導覽連結清單，於同一變更同步更新並新增 `tests/browser/test_staffing_guide.py` 驗證直連、重整與內容呈現。
- **[風險] CI 執行時間過長影響開發節奏** → 對策：PR 閘門 `ci.yml` 僅跑核心測試＋`staffing_smoke`＋前端 build（目標 2–4 分鐘）；重型 `staffing_certified` 與 `staffing_fuzz` 獨立在 `staffing-certification.yml` 排程與手動執行。

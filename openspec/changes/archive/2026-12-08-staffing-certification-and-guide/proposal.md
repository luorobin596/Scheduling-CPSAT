# Proposal

## Why

目前程式碼庫中有 4 份高度重疊的後端矩陣與分層驗證測試（`test_backend_scenario_matrix.py`、`test_layer2_pairwise_matrix.py`、`test_layer3_random_leave_fuzz.py`、`test_layer4_go_no_go_gate.py`，共逾 1,790 行），不僅缺乏對舒適型週目標（`1 AC（含於 3 晚）／3 晚／2 早` 含雙向 AC 偏差）與高層收斂的硬斷言、未檢核最終快照（`verify_final_snapshot`）、且尚未建立 GitHub Actions 自動化驗證與上線後可執行的測試機制。同時，現行實測已揭露不同人數區間在數學下限與求解器收斂層數上的真實邊界，系統需要將「對外保證達標區」與「已知數學／效能限制區」同時落實為自動化認證測試與前端「建議人數」說明頁，避免對外承諾與實際運算能力脫節。

## What Changes

1. **後端人數認證測試套件重構與去重（不動排班演算法核心）**：
   - 新增分層認證測試套件（`staffing_smoke`、`staffing_certified`、`staffing_fuzz`），涵蓋 `N=2..6` 跨供需規模、多元休假型態（全天休、半日休、高度不均容量、撞期、未提交）及多職務／特殊休診／跨月邊界。
   - **對外保證認證區**（`N=3/4`、`N=3/5`、`N=3/5+兒童`、`N=4/6`、`N=5/7`）強制硬斷言：正常與最終快照雙階段獨立驗證 0 違規（`verify_final_snapshot == ()`）、19 層分數重算一致、`proven_prefix >= 17`（密集半日休 2026-12 實診所達 `>= 16`；L18–L19 標記為已知求解瓶頸）、週目標偏差 `晚班缺口 = 0`、`AC 雙向偏差 = 0`、`早班缺口 = 0`（含請假週依 `CPF-REQ-014` 調整後目標），且回補不退化並守住週目標上限。
   - **已知數學／效能限制區**（`N=2/3`、`N=4/7`、`N=5/8`、`N=6/9`、`N=6/10` 與人力極端邊界 `N=3/3`）強制硬斷言 100% 合法合規（0 違規、分數重算一致、回補不退化），並如實輸出實測 `proven_prefix`、偏差值與數學／效能原因至認證報表。
   - 保留 `tests/test_layer1_infeasible_boundaries.py`（調整為依環境變數才寫檔，避免日常執行污染 Git），整併並**移除** 4 份重複測試檔案（`test_backend_scenario_matrix.py`、`test_layer2_pairwise_matrix.py`、`test_layer3_random_leave_fuzz.py`、`test_layer4_go_no_go_gate.py`），將所有獨有覆蓋情境無損遷移至統一認證套件。
2. **GitHub Actions CI 與上線後獨立執行機制**：
   - 新增 `.github/workflows/ci.yml`（PR／push `main` 快速閘門：核心後端測試、`staffing_smoke`、前端型別檢查與 build）。
   - 新增 `.github/workflows/staffing-certification.yml`（排程／手動觸發：執行完整 `staffing_certified` 與 `staffing_fuzz`，純記憶體運算不連正式 DB，並上傳可稽核之 Markdown／JSON 認證報告 Artifacts）。
3. **前端新增「建議人數」說明頁（`/staffing-guide`）**：
   - 於頂部主導覽列新增「建議人數」入口，建立獨立唯讀頁面，以清楚表格與說明呈現「對外保證達標區」與「已知數學／效能限制區」、每週工時／人數換算方式（`17N − 1`、每節 4 小時、全職 40 小時）、舒適週目標規則（`1 AC／3 晚／2 早` 及請假週自動換算）、數學下限說明（`3S ≤ 5N` 與被迫 AC）與未納入兒童固定班之提醒。
   - 於 `src/scheduling/api.py` 僅新增 `/staffing-guide` SPA 靜態頁路由轉發（不動任何排班運算核心程式碼）。

## Capabilities

### New Capabilities

（無新增獨立能力；全部需求併入既有正式能力。）

### Modified Capabilities

- `comfort-scheduling`：將既有 `CPF-REQ-031-L1`～`L4` 與 `CPF-REQ-032` 的重疊矩陣／分層驗證規格，升級整併為具明確「對外保證認證區（`proven_prefix >= 17` 且週目標三項零偏差）」與「已知數學／效能限制區（100% 合規可觀測）」之統一後端人力認證套件與 CI／上線後自動化驗證需求（更新 `CPF-REQ-031-L1`～`L4`、`CPF-REQ-032` 並新增 `CPF-REQ-034`）。
- `configuration-ui`：新增 `UI-REQ-020`（建議人數說明頁 `/staffing-guide`），要求主導覽提供獨立唯讀頁面呈現對外保證達標區與已知數學／效能限制區之對照表、估算公式與注意事項。

## Impact

- **不修改任何排班運算引擎邏輯**：`src/scheduling/solver.py`、`backfill.py`、`normal.py`、`scoring.py`、`validation.py`、`rest.py`、`calendar.py`、`staffing.py`、`contracts.py`、`exact_ratio.py`、`snapshots.py`、`reporting.py`、`mail.py` 全數維持零改動。
- **測試與設定**：
  - 新增 `tests/staffing_matrix_helpers.py`、`tests/test_staffing_certification.py`、`tests/browser/test_staffing_guide.py`；更新 `tests/test_layer1_infeasible_boundaries.py`、`tests/browser/test_smoke.py` 與 `pyproject.toml`（僅新增 pytest markers，不改依賴與 `uv.lock`）。
  - 移除 4 份重複測試檔案：`tests/test_backend_scenario_matrix.py`、`tests/test_layer2_pairwise_matrix.py`、`tests/test_layer3_random_leave_fuzz.py`、`tests/test_layer4_go_no_go_gate.py`。
- **CI／自動化**：新增 `.github/workflows/ci.yml` 與 `.github/workflows/staffing-certification.yml`。
- **前端與 SPA 路由**：新增 `web/src/StaffingGuide.tsx`，更新 `web/src/App.tsx`、`web/src/style.css` 與 `src/scheduling/api.py`（僅新增 `/staffing-guide` 靜態 HTML 路由），同步更新 `ARCHITECTURE.md`。

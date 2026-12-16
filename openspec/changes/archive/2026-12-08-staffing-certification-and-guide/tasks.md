# Tasks

## 1. Pytest Marker 設定與後端認證輔助模組

- [x] 1.1 在 `pyproject.toml` 的 `[tool.pytest.ini_options]` 註冊 `staffing_smoke`、`staffing_certified`、`staffing_fuzz` 三個 markers（不動 `[project]` 與依賴、不改 `uv.lock`），並以 `uv run --locked pytest --markers` 驗證三個標記已註冊且 `uv run --locked pytest tests/test_environment.py -q` 通過。
- [x] 1.2 建立 `tests/staffing_matrix_helpers.py`，整理共用設定建構器（`N=2..6` 骨科、`+兒童` 4 固定班、`SHARED` 共享計數、3 職務資格不均、兩班制、2026-12 實際診所排休與多樣化休假生成器）、雙階段獨立驗證函式（呼叫 `verify_final_snapshot`、`independent_score`、雙向 AC 偏差與回補缺班計算）以及環境變數 `STAFFING_REPORT_DIR` 控制之 Markdown／JSON 報表寫入器；確認 `tests/test_layer1_infeasible_boundaries.py` 改由 `tests.staffing_matrix_helpers` 匯入、加上 `pytestmark = pytest.mark.staffing_smoke`、預設不寫入 `openspec/changes/archive/`，並以 `uv run --locked pytest tests/test_layer1_infeasible_boundaries.py -q` 驗證 8/8 案例通過且 `git status` 無多餘修改。

## 2. 統一後端人力認證套件與去重清理

- [x] 2.1 建立 `tests/test_staffing_certification.py`，依 `CPF-REQ-034`、`CPF-REQ-031-L3` 與 `CPF-REQ-032` 實作三層測試：
  - `staffing_smoke`：代表性保證規模（`N=3/4`、`N=3/5+兒童`、`N=4/6`、`N=5/7`）硬斷言 `verify_final_snapshot == ()`、`proven_prefix >= 17`、週目標三項 `0/0/0` 與 `final_shortfall <= normal_shortfall`，加上非四小時契約拒絕檢核。
  - `staffing_certified`：完整「對外保證認證區」（`N=3/4`、`N=3/5`、`N=3/5+兒童` 含 2026-12 實診所資料、`N=4/6`、`N=5/7`，搭配常態均勻休假、大量半日休、高度不均容量 5 種容量、集中撞期、未提交混用、單日與連假 3 日特殊休診、28/30 天跨月）強制硬斷言 `proven_prefix >= 17`（密集半日休 2026-12 實診所 `>= 16`）與週目標三項 `0/0/0`；完整保留結構對照（固定班不代班停開、`SHARED`、3 職務、週六日休診零預排休、偏晚／放寬／含週六／兩班制政策）；以及「已知數學／效能限制區」（`N=2/3` 含緩衝與全勤、`N=4/7`、`N=5/8`、`N=6/9`、`N=6/10`、複合大場 `N=6/10+雙職務`、超緊 `N=3/3` 與 L18 觀察點）強制 100% 雙階段合規並於報表明註限制原因。
  - `staffing_fuzz`：5 個認證原型（純骨科 `N=3/4`、純骨科 `N=3/5`、完整 `docs/clinic-profile.md` 診所參數〔含無休診與 `2026-12-25` 休診〕、純骨科 `N=4/6`、純骨科 `N=5/7`）之確定性隨機休假壓測，強制全部可行樣本 `verify_final_snapshot == ()`、無解必附診斷，並輸出各原型之 `proven_prefix >= 17` 與三項零偏差統計。
- [x] 2.2 確認舊 4 份檔案所有獨有覆蓋均已無損遷移後，移除重複測試檔案：`tests/test_backend_scenario_matrix.py`、`tests/test_layer2_pairwise_matrix.py`、`tests/test_layer3_random_leave_fuzz.py`、`tests/test_layer4_go_no_go_gate.py`；執行 `uv run --locked pytest -m staffing_smoke -v` 驗證全數通過且無未定義匯入。
- [x] 2.3 實地執行完整 `STAFFING_REPORT_DIR=/tmp/staffing-cert-31 uv run --locked pytest -m staffing_certified -v`（31/31 通過）與 `staffing_fuzz` 全部 5 原型（40 組全部通過，含新增 `FZ-O5` 純骨科 `N=3/5` 與 `FZ-CP` 完整 `docs/clinic-profile.md` 16/16 通過），確認全部斷言通過、認證報告（Markdown／JSON）成功產出且 `git diff src/scheduling/` 中排班演算核心零異動。

## 3. GitHub Actions CI 與上線後獨立認證工作流程

- [x] 3.1 建立 `.github/workflows/ci.yml`（觸發於 `pull_request` 與 `push` 到 `main`，含 `permissions: contents: read` 與 `concurrency`）：並行執行 `backend-and-smoke`（`uv sync --locked` + `uv run --locked pytest --ignore=tests/browser -m "not staffing_certified and not staffing_fuzz" -q`）與 `web-build`（依 `.nvmrc` 安裝 Node、`npm --prefix web ci`、`npm --prefix web run build`），並驗證本地執行完全相同命令皆通過（208 passed）。
- [x] 3.2 建立 `.github/workflows/staffing-certification.yml`（觸發於每日／每週排程 `schedule` 與手動 `workflow_dispatch` 含 `suite` 選項 `certified | fuzz | all`）：純記憶體執行對應 marker、寫入 `reports/staffing` 並以 `actions/upload-artifact`（`if: always()`）上傳 Markdown／JSON 認證報告與寫入 `$GITHUB_STEP_SUMMARY`；以 Python YAML 解析器驗證兩份 workflow YAML 語法正確無誤。

## 4. 前端「建議人數」說明頁（`/staffing-guide`）與 SPA 路由

- [x] 4.1 建立 `web/src/StaffingGuide.tsx` 唯讀頁面元件並於 `web/src/style.css` 新增對應表格與分區標籤樣式，依 `UI-REQ-020` 清楚呈現：估算公式（`17N − 1`、4 小時／節、全職 40 小時、80%–100% 區間）、舒適週目標與請假週換算規則、區分「對外保證達標區」（綠標）與「已知數學／效能限制區」（琥珀標）之完整 `N=2..6` 對照表、數學下限白話說明（`3S ≤ 5N`、被迫 AC `S − N` 與 `N=2/3` 之 `C=2 → AC ≥ 1`）及未納入兒童班等額外獨立職務提醒。
- [x] 4.2 更新 `web/src/App.tsx` 於 `主要導覽` 新增「建議人數」（`/staffing-guide`，含 `aria-current="page"` 與頁面切換），並於 `src/scheduling/api.py` 僅新增 `@app.get("/staffing-guide", include_in_schema=False)` 靜態 HTML 路由轉發；執行 `npm --prefix web run build` 驗證 TypeScript 型別檢查與 Vite 建置零錯誤。
- [x] 4.3 更新 `tests/browser/test_smoke.py`（主導覽連結清單納入「建議人數」）並新增 `tests/browser/test_staffing_guide.py` 驗證從主導覽點擊進入、直連 `/staffing-guide` 與重新整理不 404、唯讀無表單輸入項，以及「對外保證達標區」與「已知數學／效能限制區」表格與說明文字完整顯示；執行 `uv run --locked pytest tests/browser/test_smoke.py tests/browser/test_staffing_guide.py -q` 驗證全數通過（2 passed）。
- [x] 4.4 更新 `ARCHITECTURE.md`（納入 `/staffing-guide` 路由、`.github/workflows/` 與認證測試目錄說明），並檢查 `git status` 與 `git diff --stat`。

## 5. 全系統回歸整合檢查

- [x] 5.1 執行完整非重型後端回歸（`uv run --locked pytest --ignore=tests/browser -m "not staffing_certified and not staffing_fuzz" -q`：208 passed）、前端建置（`npm --prefix web run build`）、相關瀏覽器測試（`uv run --locked pytest tests/browser/test_smoke.py tests/browser/test_staffing_guide.py -q`：2 passed）與 `openspec validate --all`（8 passed），確認全部通過且未修改任何排班運算核心（`solver.py`、`backfill.py`、`normal.py`、`scoring.py`、`validation.py` 等）。

## Workflow follow-up

- 待使用者審核實測數據、頁面與程式碼後，執行 `openspec-archive-change` 同步正式規格並封存本 change，再推送分支並開立 Pull Request 合併回 `main`。

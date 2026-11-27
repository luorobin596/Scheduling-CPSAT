# 實作與獨立驗收

## 1. 從可行指派產生分數（T16）

- [x] 1.1 建立可窮舉的小月份，從原始指派手算完整週目標、超額固定、自願／非自願單節、當月正職容量，以及「週內特殊休診致開診適用星期少於目標總天數時啟動虛擬展開」的早晚班分配與月統計隔離（CPF-REQ-012–017/020）。
- [x] 1.2 連接正式模型與精確整數編碼，用有理數窮舉比對十九分量及最佳候選，回歸 T03 的五人與八人數值界限（CPF-REQ-018）。

## 2. 證明與結果（T16）

- [x] 2.1 測試中途截止時已取得可行解的交付、無可行解的診斷、預排休與分層共用時限，以及模型整數超界；區別已證前綴與本層可行值（CPF-REQ-029）。
- [x] 2.2 在全數同分與先前分量不同的兩個人工案例核對週六同日配對，並驗證變更適用星期時早晚／AC 的統計（CPF-REQ-027）。
- [x] 2.3 從 solve-legal-normal-month 的入口取得完整月正常快照與獨立重算結果；執行 uv run --locked python -m pytest tests/test_scoring.py tests/test_solver_oracle.py -q，再執行新增整月及停止情境測試，在本 change 記錄 T16 的測試證據。

## T16 驗收證據

- **實作範圍**：
  - `src/scheduling/domain.py`：`Metrics` 新增可選 `other_patterns` 欄位支援任意數量的其餘比較班型。
  - `src/scheduling/scoring.py`：新增零 CP-SAT 依賴的 `WeeklyTargets`、`compute_weekly_targets()`、`extract_month_metrics()` 與 `pattern_sets()`，並於 `score()` 支援 `other_patterns`。
  - `src/scheduling/normal.py`：`solve_legal_normal_month()` 支援共用 `deadline` 參數以對齊預排休與分層最佳化之單一總時限。
  - `src/scheduling/solver.py`：抽取共用 `_ObjectiveBuilder`，新增 `optimize_normal_month()` 串接 `solve_legal_normal_month()`、完整月精確 19 順位編碼（含 `exact_ratio.py`）、每層獨立驗證與編碼分數比對、週六同日配對決勝（僅於 19 層全證後執行且不退化 incumbent）與完整停止／證明狀態回報；同步對齊 `solve_candidates()` 支援 `other_patterns`。
  - `ARCHITECTURE.md`：同步更新 `solver.py` 與 `scoring.py` 模組責任說明。
- **驗證指令與結果**：
  - `uv run --locked --python /opt/pyenv/versions/3.12.16/bin/python python -m pytest tests/test_scoring.py tests/test_solver_oracle.py tests/test_month_optimization.py -q` → **63 passed in 8.75s**（涵蓋既有 T03/計分 51 項與新增整月/停止/5人與8人數值界限/週六配對/固定班飽和測試 12 項）。
  - `.venv/bin/python -m pytest tests --ignore=tests/browser --ignore=tests/test_environment.py -q` → **115 passed in 10.58s**（全後端無回歸；本 VM pyenv Python 為 3.12.16，與 `.python-version` 3.12.14 差異依環境說明略過 `test_environment.py`）。
  - `openspec validate optimize-month-fairness` → `Change 'optimize-month-fairness' is valid`。
  - `git diff --check` → 無空白／格式錯誤。


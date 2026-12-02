# Tasks：優化第 4 層精確比例離散度收斂效能

- [x] 1.1 修改 `src/scheduling/exact_ratio.py` 與 `src/scheduling/solver.py`，在 L03 證完最優差值 `S` 後，動態對每對 `(diff_ij, square_ij)` 加上等價隱含界 `|diff_ij| <= S // unit_scale_ij`。
- [x] 1.2 於縮緊後總上界 `<= 10^14` 時對 L04 採用單目標精確整數求和（超界退回 1024 進位 `digits`），並對 `max_abs_ij <= 64` 補加精確查表約束。
- [x] 1.3 執行回歸測試（`tests/test_solver_oracle.py`、`tests/test_month_optimization.py`、`tests/test_scoring.py`、`tests/test_extra_shifts.py`、`tests/test_hard_constraints.py`）89/89 全數通過。
- [x] 1.4 實測 B1（預算 30 秒）：L04 從 117.61s（逾時）降至 0.51s（PROVEN_OPTIMAL），總進度達 17/19 層，週目標缺口由 17/6/6 降至 2/0/0，獨立 `score` 與 `violations` 一致。

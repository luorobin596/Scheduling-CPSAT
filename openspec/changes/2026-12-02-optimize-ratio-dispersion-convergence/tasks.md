# Tasks：優化第 4 層精確比例離散度收斂效能

- [ ] 1.1 修改 `src/scheduling/exact_ratio.py` 與 `src/scheduling/solver.py`，在 L03 證完最優差值 `S` 後，動態對每對 `(diff_ij, square_ij)` 加上等價隱含界 `|diff_ij| <= S // unit_scale_ij`。
- [ ] 1.2 於縮緊後總上界 `<= 10^14` 時對 L04 採用單目標精確整數求和（超界退回 1024 進位 `digits`），並對 `max_abs_ij <= 64` 補加精確查表約束。
- [ ] 1.3 執行回歸測試（`tests/test_solver_oracle.py`、`tests/test_month_optimization.py`、`tests/test_scoring.py`、`tests/test_extra_shifts.py`）驗證 100% 數學等價。
- [ ] 1.4 執行 `tests/test_backend_scenario_matrix.py -k b1`（預算 30 秒），確認 B1 通過 L04 並達 `proven_prefix >= 16`、獨立 `score` 與 `violations` 皆通過。

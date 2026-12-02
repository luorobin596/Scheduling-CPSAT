# 設計說明：L04 精確比例離散度收斂強化（design.md）

## 1. 瓶頸根因

在 [`src/scheduling/exact_ratio.py`](../../../src/scheduling/exact_ratio.py) 中：
- 每對員工 `(i, j)` 建立 `diff_ij = a * h_i - b * h_j`（`a = c_j / gcd`, `b = c_i / gcd`）與 `square_ij = diff_ij²`（`add_multiplication_equality`）。
- L04 目標透過 `digits(..., BASE=1024)` 拆成多數位與有號 `carry` 鏈，且在 L03 證完最優達成率差 `S` 後，並未回頭縮緊 `diff_ij` 與 `square_ij` 的 domain。

## 2. 數學等價優化方案

1. **L03→L04 動態隱含界（Implied Bounds）**：
   - 設 L03 證完後之精確整數差為 `S`（滿足 `max(r) - min(r) == S / denominator`）。
   - 對任意一對 `(i, j)`，設 `unit_scale_ij = denominator // (c_i * a)`，必有 `|diff_ij| * unit_scale_ij <= S`，即 `max_abs_ij = S // unit_scale_ij`。
   - 進入 L04 前直接加約束：`-max_abs_ij <= diff_ij <= max_abs_ij` 與 `0 <= square_ij <= max_abs_ij²`。
   - 若 `S == 0`，所有 `diff_ij == 0`、`square_ij == 0`，L04 直接於零時間內證完為 0。
2. **單一精確線性目標優先，超界才退回多數位分解**：
   - 縮緊後若 `sum((unit_scale_ij²) * (max_abs_ij²)) <= 10^14`（遠低於 CP-SAT int64 上限 `9.22 × 10^18`），直接以單一線性表達式最佳化，消除 `digits` 與 `carry` 鏈造成的 LP 鬆弛劣化。
   - 若超過 `10^14`，仍退回原有 `digits(..., BASE=1024)` 編碼，維持大數值安全（`CPF-REQ-018`）。
3. **小範圍平方改用精確查表**：
   - 當 `max_abs_ij <= 64` 時，以 `add_allowed_assignments([diff_ij, square_ij], [(d, d*d) for d in range(-max_abs_ij, max_abs_ij + 1)])` 收緊二次方鬆弛界。

## 3. 驗證不變量

- 窮舉對照（`tests/test_solver_oracle.py`）與 5 人／8 人數值界回歸（`tests/test_month_optimization.py`）結果完全不變。
- 異質容量 B1（5 人全天休 0/5/7/9/12 天）於 30 秒內穩定通過 L04 並達 `proven_prefix >= 16`。

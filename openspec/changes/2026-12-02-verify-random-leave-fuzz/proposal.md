# 驗證 Layer 3：固定週目標（1/2/2）之隨機休假模糊壓測（Fuzz）

## Why

實務上每月變動最劇烈、最難預測的輸入是各員工的自由排休（全天休、半日休、撞期、每人請假天數不均、未提交）。僅以少數固定排休樣本驗證容易產生倖存者偏差，必須以大樣本隨機休假模糊壓測量化 P50／P90／P99 的收斂層數、週目標達成率與無解診斷命中率。

## What Changes

建立四層驗證架構之 **Layer 3（隨機休假模糊壓測）**（`tests/test_layer3_random_leave_fuzz.py`），固定週目標 `1 AC / 2 晚 / 2 早`，針對三種代表性診所原型（小型、中型含雙職固定班、中大型），以確定性隨機種子生成 45～60 組隨機休假劇本批次執行，並輸出結構化 JSON 證據供 Layer 4 彙整。

## Dependencies

- **前置條件（Prerequisites）**：
  - [2026-12-02-optimize-ratio-dispersion-convergence](../2026-12-02-optimize-ratio-dispersion-convergence/proposal.md)（隨機不均休假將頻繁觸發異質容量，須先完成 L04 收斂強化）。
  - [2026-12-02-add-actionable-infeasibility-diagnostics](../2026-12-02-add-actionable-infeasibility-diagnostics/proposal.md)（隨機休假若偶發撞期無解，須回報具體診斷碼而非籠統失敗）。
  - [2026-12-02-verify-pairwise-clinic-matrix](../2026-12-02-verify-pairwise-clinic-matrix/proposal.md)（Layer 2：先確認基礎診所原型結構本身無交互缺陷，再對其進行大量休假擾動）。
- **被以下驗證 change 依賴（Downstream Dependents）**：
  - [2026-12-02-verify-multi-clinic-go-no-go](../2026-12-02-verify-multi-clinic-go-no-go/proposal.md)（Layer 4：Go/No-Go 門檻判定）。

## Out of Scope

- 不修改排班運算核心；僅執行批次模糊壓測並產出證據。
- 固定週目標為 `1 AC / 2 晚 / 2 早`（週一～五）。

## Capabilities

### Modified Capabilities

- `comfort-scheduling`：新增 `CPF-REQ-031-L3`（隨機休假模糊壓測驗證）。

## Impact

- 新增 `tests/test_layer3_random_leave_fuzz.py` 與證據輸出 `layer3-report.json`。

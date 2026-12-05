# 驗證 Layer 1：多診所不可行邊界與可行動錯誤診斷

## Why

開放多診所自行填寫參數後，必然會出現人力不足、人數超週六名額、休假撞期或規則衝突等無解設定。必須透過獨立驗證套件確保每一類不可行設定都能在極短時間內安全拒絕、絕不誤交付，並回報具體可行動的錯誤原因。

## What Changes

建立四層驗證架構之 **Layer 1（不可行邊界測試）**（`tests/test_layer1_infeasible_boundaries.py`），固定週目標 `1 AC / 2 晚 / 2 早`，覆蓋 7 類不可行成因並輸出結構化 JSON 證據供 Layer 4 彙整。

## Dependencies

- **前置條件（Prerequisites）**：
  - [2026-12-02-add-actionable-infeasibility-diagnostics](../2026-12-02-add-actionable-infeasibility-diagnostics/proposal.md)（必須先實作 `DAILY_CAPACITY_EXCEEDED_BY_STAFF` 與 `DAILY_STAFF_SHORTAGE_FOR_MINIMUM`）。
- **被以下驗證 change 依賴（Downstream Dependents）**：
  - [2026-12-02-verify-multi-clinic-go-no-go](../2026-12-02-verify-multi-clinic-go-no-go/proposal.md)（Layer 4：Go/No-Go 門檻判定要求 Layer 1 診斷命中率 100%）。

## Out of Scope

- 不修改任何排班運算核心程式碼，僅執行後端驗證與產出證據。
- 不涵蓋前端錯誤畫面顯示。

## Capabilities

### Modified Capabilities

- `comfort-scheduling`：新增 `CPF-REQ-031-L1`（多診所不可行邊界安全拒絕與診斷驗證）。

## Impact

- 新增 `tests/test_layer1_infeasible_boundaries.py` 與證據輸出 `layer1-report.json`。

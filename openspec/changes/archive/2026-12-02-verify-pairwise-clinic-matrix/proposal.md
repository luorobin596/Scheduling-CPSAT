# 驗證 Layer 2：固定週目標（1/2/2）之 Pairwise 成對參數組合矩陣

## Why

單因子矩陣（`2026-12-01-backend-scenario-matrix-testing`）一次只變動單一參數，無法檢出「兩個以上參數同時改變」時的交互問題（例如：大診所＋異質容量＋非均等班長＋SHARED 計數或特殊休診同時出現）。透過 Pairwise 成對覆蓋可在可控測試組數內涵蓋所有二元參數交互。

## What Changes

建立四層驗證架構之 **Layer 2（Pairwise 成對組合測試）**（`tests/test_layer2_pairwise_matrix.py`），固定週目標 `1 AC / 2 晚 / 2 早`，生成確定性成對覆蓋組合（約 32～40 組），執行完整兩階段排班與獨立驗證，輸出結構化 JSON 證據供 Layer 3 與 Layer 4 使用。

## Dependencies

- **前置條件（Prerequisites）**：
  - [2026-12-02-optimize-ratio-dispersion-convergence](../2026-12-02-optimize-ratio-dispersion-convergence/proposal.md)（必須先解掉 L04 異質容量卡死瓶頸，否則含不均容量之組合將普遍停在 3/19 層）。
  - [2026-12-01-backend-scenario-matrix-testing](../2026-12-01-backend-scenario-matrix-testing/proposal.md)（提供單因子基線對照）。
- **被以下驗證 change 依賴（Downstream Dependents）**：
  - [2026-12-02-verify-random-leave-fuzz](../2026-12-02-verify-random-leave-fuzz/proposal.md)（Layer 3：依 Layer 2 確認穩定之診所原型範圍執行隨機休假壓測）。
  - [2026-12-02-verify-multi-clinic-go-no-go](../2026-12-02-verify-multi-clinic-go-no-go/proposal.md)（Layer 4：Go/No-Go 門檻判定）。

## Out of Scope

- 不修改排班運算核心；僅驗證後端運算能力並產出證據。
- 固定週目標為 `1 AC / 2 晚 / 2 早`（週一～五），不變動週目標數值。

## Capabilities

### Modified Capabilities

- `comfort-scheduling`：新增 `CPF-REQ-031-L2`（Pairwise 成對參數組合驗證）。

## Impact

- 新增 `tests/test_layer2_pairwise_matrix.py` 與證據輸出 `layer2-report.json`。

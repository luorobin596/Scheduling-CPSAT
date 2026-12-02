# 驗證 Layer 4：多診所部署前 Go/No-Go 量化門檻與總報表

## Why

Layer 1（不可行邊界）、Layer 2（Pairwise 成對矩陣）與 Layer 3（隨機休假 Fuzz）各自產出局部測試證據，仍需統一的彙整與量化門檻檢查，才能客觀判定後端排班運算核心是否已達到對外開放給多間診所使用的就緒標準（Go / No-Go）。

## What Changes

建立四層驗證架構之 **Layer 4（Go/No-Go 門檻驗證與總報表）**（`tests/test_layer4_go_no_go_gate.py`），讀取 Layer 1～3 產出之 JSON 證據，自動計算所有硬門檻與品質分位數（P50／P90／P99），並產出可稽核之最終 `go-no-go-report.md` 與 `go-no-go-report.json`。

## Dependencies

- **前置條件（Prerequisites，缺一不可）**：
  - [2026-12-02-verify-infeasible-boundary-diagnostics](../2026-12-02-verify-infeasible-boundary-diagnostics/proposal.md)（須先產出 `layer1-report.json`）。
  - [2026-12-02-verify-pairwise-clinic-matrix](../2026-12-02-verify-pairwise-clinic-matrix/proposal.md)（須先產出 `layer2-report.json`）。
  - [2026-12-02-verify-random-leave-fuzz](../2026-12-02-verify-random-leave-fuzz/proposal.md)（須先產出 `layer3-report.json`）。
- **被以下 change 依賴（Downstream Dependents）**：
  - 無（為本階段後端多診所運算驗證的最終彙整關卡；通過後方可供未來網站多租戶階段引用）。

## Out of Scope

- 不重複執行 CP-SAT 求解，專責稽核 Layer 1～3 之完整證據與門檻計算。
- 不涵蓋前端、認證授權或基礎設施壓測。

## Capabilities

### Modified Capabilities

- `comfort-scheduling`：新增 `CPF-REQ-031-L4`（多診所部署前 Go/No-Go 量化門檻判定）。

## Impact

- 新增 `tests/test_layer4_go_no_go_gate.py` 與最終決策報告 `go-no-go-report.md`、`go-no-go-report.json`。

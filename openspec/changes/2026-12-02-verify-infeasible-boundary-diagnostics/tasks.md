# Tasks：驗證 Layer 1（不可行邊界與可行動診斷）

> 前置條件：須先完成 `2026-12-02-add-actionable-infeasibility-diagnostics`。

- [x] 1.1 建立 `tests/test_layer1_infeasible_boundaries.py`，實作 L1-01 至 L1-07（8 個案例）不可行邊界測試與耗時／診斷碼斷言。
- [x] 1.2 執行測試（8/8 通過，耗時 3.98s）並產出 `layer1-report.json`，100% 精準拒絕與診斷命中。

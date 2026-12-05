# Tasks：驗證 Layer 4（Go/No-Go 量化門檻與總報表）

> 前置條件：須先完成 Layer 1（`verify-infeasible-boundary-diagnostics`）、Layer 2（`verify-pairwise-clinic-matrix`）與 Layer 3（`verify-random-leave-fuzz`）。

- [x] 1.1 建立 `tests/test_layer4_go_no_go_gate.py`，讀取 Layer 1～3 JSON 報告並計算所有硬門檻、收斂達標率、週目標達成比例與 P50／P90／P99 分位數。
- [x] 1.2 執行門檻測試（硬門檻 100% 通過）並產出 `go-no-go-report.md` 與 `go-no-go-report.json`，完成 85 組實測之 Go/No-Go 判定與瓶頸清單。

# Tasks：驗證 Layer 2（Pairwise 成對參數組合矩陣）

> 前置條件：須先完成 `2026-12-02-optimize-ratio-dispersion-convergence` 與 `2026-12-01-backend-scenario-matrix-testing`。

- [x] 1.1 建立 `tests/test_layer2_pairwise_matrix.py`，實作確定性 Pairwise 成對覆蓋生成器（32 組達成 100% 2-way 覆蓋）與 5 維度診所設定建構器（固定週目標 1/2/2）。
- [x] 1.2 執行完整 Pairwise 套件（32/32 通過，耗時 8m08s，獨立驗證 0 違規）並產出 `layer2-report.json`。

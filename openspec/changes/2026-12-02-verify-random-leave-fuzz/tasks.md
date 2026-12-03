# Tasks：驗證 Layer 3（隨機休假模糊壓測 Fuzz）

> 前置條件：須先完成 `2026-12-02-optimize-ratio-dispersion-convergence`、`2026-12-02-add-actionable-infeasibility-diagnostics` 與 `2026-12-02-verify-pairwise-clinic-matrix`。

- [x] 1.1 建立 `tests/test_layer3_random_leave_fuzz.py`，實作 3 種診所原型與確定性隨機休假生成器（全天休／半日休／不均天數／未提交混用，固定週目標 1/2/2）。
- [x] 1.2 執行 45 組隨機休假壓測（45/45 通過，耗時 7m22s，獨立驗證 0 違規），並產出 `layer3-report.json`。

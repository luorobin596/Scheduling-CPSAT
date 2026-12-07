# Tasks：後端多情境排班運算能力測試矩陣

## 1. 建立測試分支與矩陣測試套件

- [x] 1.1 由 `main` 建立獨立後端測試分支 `test/backend-scenario-matrix`，清理暫存診斷檔（保留矩陣測試所需檔案）。
- [x] 1.2 實作 [`tests/test_backend_scenario_matrix.py`](../../../tests/test_backend_scenario_matrix.py)，涵蓋 `design.md` 定義之 A～F 六群共 34 個後端運算情境（僅測試後端運算核心，不涉及前端／API／DB）。
- [x] 1.3 每個可行情境均強制驗證：`result.validation_errors == ()`、獨立 `violations(...) == []`、獨立 `score(...) == normal_snapshot.score`、回補後缺班人次 `<=` 正常班缺班人次；不可行／未支援情境強制驗證安全拒絕與診斷存在。
- [x] 1.4 測試結束自動輸出結構化彙總表（JSON 與 Markdown），記錄每組狀態、`proven_prefix`、耗時、正常／最終缺班、回補班數、週目標缺口、單節 R、達成率 R、工時 min–max 與診斷碼。

## 2. 執行測試與整理驗收證據

- [x] 2.1 以合適預算（`MATRIX_BUDGET_SECONDS=15`，F1 複合大場 `40` 秒）執行 `tests/test_backend_scenario_matrix.py` 全部 A～F 群 34 個情境，pytest 34/34 全數通過。
- [x] 2.2 檢視結構化彙總表（`matrix-report.md`／`matrix-report.json`），對收斂瓶頸與異常現象標註原因並整理成測試結論回報。

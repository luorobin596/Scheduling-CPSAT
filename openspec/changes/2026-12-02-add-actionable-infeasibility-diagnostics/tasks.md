# Tasks：新增單日名額超額與人力短缺可行動無解診斷

- [ ] 1.1 於 `src/scheduling/normal.py` 實作單日供需檢查輔助函式，分別偵測 `DAILY_STAFF_SHORTAGE_FOR_MINIMUM`（含各班最低正職、每日最大可排節數與平日不同人數下限）與 `DAILY_CAPACITY_EXCEEDED_BY_STAFF`（必須上班正職數 > 當日開放總上限）。
- [ ] 1.2 將零預排休必然短缺整合至 `_pre_rest_independent_analysis` 實現快速短回路；將套用預排休後之單日超額／短缺整合至 `solve_legal_normal_month` 全部嘗試失敗時之診斷彙整。
- [ ] 1.3 執行既有測試回歸（`tests/test_hard_constraints.py`、`tests/test_rest.py`、`tests/test_backend_scenario_matrix.py`）確認無迴歸，並確認 A2 與 F3a 回報具體日期與結構化診斷碼。

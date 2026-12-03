# Tasks：新增單日名額超額與人力短缺可行動無解診斷

- [x] 1.1 於 `src/scheduling/normal.py` 實作單日供需檢查輔助函式，分別偵測 `DAILY_STAFF_SHORTAGE_FOR_MINIMUM`（含各班最低正職、每日最大可排節數與平日不同人數下限）與 `DAILY_CAPACITY_EXCEEDED_BY_STAFF`（必須上班正職數 > 當日開放總上限）。
- [x] 1.2 將套用預排休後之單日超額／短缺整合至 `solve_legal_normal_month` 失敗嘗試診斷彙整（同時完整保留既有 `_pre_rest_independent_analysis` 的 `NO_LEGAL_SUBSTITUTE` 與預排休耗盡／預算語義）。
- [x] 1.3 執行既有測試回歸（33/33 + 5/5 通過），並實測確認 A2 回報 `DAILY_STAFF_SHORTAGE_FOR_MINIMUM`（2026-12-17）、F3a 回報 `DAILY_CAPACITY_EXCEEDED_BY_STAFF`（2026-12-12／19）。

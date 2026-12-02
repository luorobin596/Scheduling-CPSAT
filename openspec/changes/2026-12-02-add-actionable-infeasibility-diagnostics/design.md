# 設計說明：單日名額超額與人力短缺可行動診斷（design.md）

## 1. 新增診斷碼與結構

在 [`src/scheduling/normal.py`](../../../src/scheduling/normal.py) 沿用既有 `InfeasibilityDiagnostic(code, rule_id, message, date, shift_id, role_id, original_staff_id, details)` 資料結構，新增兩類具體診斷：

| 診斷碼 | `rule_id` | 觸發條件 | `details` 欄位 |
|---|---|---|---|
| `DAILY_CAPACITY_EXCEEDED_BY_STAFF` | `CPF-REQ-020` | 某營業日必須至少上 1 節之正職人數（有合法可排班型、無個人全休、未在當日預排休）`>` 當日全院開放時段 `maximumCount` 總和（扣除已停開職務）。 | `activeStaffCount`, `maxTotalSlots`, `excessStaff` |
| `DAILY_STAFF_SHORTAGE_FOR_MINIMUM` | `CPF-REQ-004` | (a) 某營業日所有可用正職最大可排非重疊節數總和 `<` 當日開放時段 `minimumFullTime` 總和；或 (b) 某班／某職務可用正職人數 `<` `minimumFullTime` / `roleRequirement.minimumCount`；或 (c) 某職務當日可用正職人數 `<` `dailyDistinctMinimums`。 | `availableStaffCount`, `maxAssignableShifts`, `requiredMinimumShifts`, `shortageKind` |

## 2. 檢查介入點

1. **零預排休前置短回路（`_pre_rest_independent_analysis`）**：
   - 僅檢查「即使不安排任何系統預排休也必然發生的」短缺（即 `DAILY_STAFF_SHORTAGE_FOR_MINIMUM`；注意 `DAILY_CAPACITY_EXCEEDED_BY_STAFF` 不能在零預排休時直接判定無解，因為系統預排休可能把多餘人數排休掉！）。
   - 若零預排休已觸發 `DAILY_STAFF_SHORTAGE_FOR_MINIMUM`，直接短回路回報 `INFEASIBLE`，免去 32 次無效預排休重試。
2. **單次預排休嘗試失敗分析**：
   - 當某組預排休組合 CP-SAT 判定 `INFEASIBLE` 時，對該組合套用單日供需檢查，記錄觸發的 `DAILY_CAPACITY_EXCEEDED_BY_STAFF` 或 `DAILY_STAFF_SHORTAGE_FOR_MINIMUM`。
   - 若全部預排休嘗試皆失敗，彙整最具代表性之具體診斷（優先保留日期與數值細節）回傳；若未命中上述結構性原因（如複雜跨班重疊衝突），仍保留原 `HARD_CONSTRAINTS_INFEASIBLE` 後備。

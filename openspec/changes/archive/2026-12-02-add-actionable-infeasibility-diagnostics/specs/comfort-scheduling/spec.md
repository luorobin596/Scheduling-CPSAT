# comfort-scheduling Specification（Delta：可行動無解前置診斷）

## ADDED Requirements

### Requirement: CPF-REQ-030 單日名額超額與人力短缺之可行動無解診斷

當設定因單日可排名額少於必須上班之正職人數，或因單日可用正職人數／最大可排班數不足以涵蓋最低正職需求與平日不同人數下限而無解時，運算核心 SHALL 回報具明確 `code`（`DAILY_CAPACITY_EXCEEDED_BY_STAFF` 或 `DAILY_STAFF_SHORTAGE_FOR_MINIMUM`）、對應 `date` 與量化 `details` 之診斷資訊，而非僅回報空白細節之 `HARD_CONSTRAINTS_INFEASIBLE`。

#### Scenario: CPF-AC-030-A 週六人數超名額回報具體日期與超額數

- **WHEN** 週六全院開放時段上限總和為 5，但有 6 位正職且無足夠休假或預排休覆蓋週六
- **THEN** 求解安全回報無解（絕不交付合法班表），且 `diagnostics` 包含 `code='DAILY_CAPACITY_EXCEEDED_BY_STAFF'`、對應週六 `date` 與 `details`（含 `activeStaffCount`、`maxTotalSlots`）。

#### Scenario: CPF-AC-030-B 少人力休假撞期回報具體日期與人力短缺數

- **WHEN** 某營業日因多人個人全天休假導致可用正職最大可排班數少於當日 `minimumFullTime` 總和，或可用人數少於平日不同正職最低人數
- **THEN** 前置分析即快速回報無解，且 `diagnostics` 包含 `code='DAILY_STAFF_SHORTAGE_FOR_MINIMUM'`、對應 `date` 與可用／需求明細。

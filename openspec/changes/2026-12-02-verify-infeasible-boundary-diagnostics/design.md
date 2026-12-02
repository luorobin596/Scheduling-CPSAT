# 設計說明：Layer 1 不可行邊界驗證（design.md）

## 測試案例清單（7 類，固定週目標 1/2/2）

| 編號 | 不可行成因 | 預期結果與診斷碼 | 耗時門檻 |
|---|---|---|---|
| L1-01 | 週六人數超名額（N=2/4人、N=3/6人，無足夠週六休假） | `INFEASIBLE`/`NO_SOLUTION_FOUND` ＋ `DAILY_CAPACITY_EXCEEDED_BY_STAFF`（含週六 `date`） | `< 5s` |
| L1-02 | 少人力休假撞期（N=2/3人同日 2 人全休，1 人最多上 2 節 < 3 班最低需求） | `INFEASIBLE` ＋ `DAILY_STAFF_SHORTAGE_FOR_MINIMUM`（含撞期 `date`） | `< 2s` |
| L1-03 | 平日不同正職最低人數不足（某日僅剩 1 人可用但 `dailyDistinctMinimums=2`） | `INFEASIBLE` ＋ `DAILY_STAFF_SHORTAGE_FOR_MINIMUM`（含 `date`） | `< 2s` |
| L1-04 | 固定班原人與所有代理人同日全休（`allowSubstitution=True`） | `INFEASIBLE` ＋ `NO_LEGAL_SUBSTITUTE`（含 `date`） | `< 2s` |
| L1-05 | 個人排休推導指定班撞常態不可用（CPF-REQ-002） | 契約或檢核拒絕 `RequestConflict` | `< 1s` |
| L1-06 | 每週固定休診超過週末天數（週三／六／日休診） | 明確拒絕 `UNSUPPORTED_CALENDAR_POLICY` | `< 1s` |
| L1-07 | 某職務開放班別 `minimumFullTime >= 1` 但全院無任何正職具備該職務資格 | `INFEASIBLE` ＋ `DAILY_STAFF_SHORTAGE_FOR_MINIMUM` | `< 2s` |

## 證據輸出

輸出 `openspec/changes/2026-12-02-verify-infeasible-boundary-diagnostics/layer1-report.json`，供 Layer 4 讀取統計。

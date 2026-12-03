# 設計說明：Layer 2 Pairwise 成對參數組合矩陣（design.md）

## 1. 固定條件
- 模式：`COMFORT`
- 週目標：固定 `applicableWeekdays=[1, 2, 3, 4, 5]`、`acTarget=1`、`otherLateTarget=2`、`earlyTarget=2`。
- 每組執行完整兩階段 [`solve_full_month`](../../../src/scheduling/backfill.py) 並強制執行獨立 [`violations`](../../../src/scheduling/validation.py) 與 [`score`](../../../src/scheduling/scoring.py) 重算。

## 2. Pairwise 參數維度（確定性成對覆蓋）

| 維度 | 取值集合 |
|---|---|
| `scale`（每節 N / 正職數，供給約 80%～98%） | `(2, 3)`, `(3, 4)`, `(3, 5)`, `(4, 6)`, `(5, 7)`, `(5, 8)`, `(6, 9)`, `(6, 10)` |
| `role_structure` | `SINGLE_ORTHO`, `DUAL_FIXED_SUB`, `SHARED_DUAL` |
| `leave_profile` | `UNIFORM_LIGHT`, `UNEVEN_CAPACITIES`, `HEAVY_PARTIAL`, `MIXED_UNSUBMITTED` |
| `calendar_shift` | `STD_240`, `UNEVEN_210_240_270`, `SPECIAL_CLOSURE_1D`, `WEEKEND_BOTH_CLOSED` |
| `month` | `2026-02`（28 天）, `2026-11`（30 天）, `2026-12`（31 天） |

採用確定性貪婪成對覆蓋生成器（固定種子），確保上述五維度任意兩個維度的每一對取值組合至少出現一次（約 32～38 組，排除物理上不合法的特殊配對如少人力雙職無代理人，改以等比例資格調整確保合法輸入）。

## 3. 觀測指標與證據輸出
輸出 `openspec/changes/2026-12-02-verify-pairwise-clinic-matrix/layer2-report.json`，每組記錄：`case_id`、五維度參數、`status`、`proven_prefix`、`elapsed_s`、`independent_violations`、`normal_shortfall`、`final_shortfall`、`backfill_count`、`late_gap`、`ac_gap`、`early_gap`、`singles_r`、`ratio_r_pct`、`diagnostics`。

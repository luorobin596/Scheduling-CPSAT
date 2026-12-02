# 多診所後端運算就緒 Go/No-Go 驗證總報表

- **綜合判定**：`CONDITIONAL_GO_BUDGET_OR_UNEVEN_SHIFT_TUNING_NEEDED`
- **涵蓋總案例數**：Layer 1（8）＋ Layer 2（32）＋ Layer 3（45）＝ **85 組**

## 一、硬門檻檢核（必須 100%）

| 項目 | 實測結果 | 狀態 |
|---|---|---|
| 獨立驗證 0 違規（Layer 2 + Layer 3 全部 71 組可行解） | 0 違規 | PASS |
| Layer 1 不可行邊界精準拒絕與診斷命中率 | 8/8（100.0%） | PASS |
| Layer 2 + Layer 3 偶發無解診斷非空率 | 6/6 | PASS |

## 二、收斂層數、週目標達成與耗時統計

| 分群 | 總數 | 可行 / 無解 | `proven>=16` | `proven>=15` | 週目標 `0/0/0` | `proven` P50 / min | 耗時 P50 / P90 (s) |
|---|---:|---|---|---|---|---|---|
| Layer 2 全部（12–22s 預算） | 32 | 27 / 5 | 10/27 (37.0%) | 11/27 (40.7%) | 13/27 (48.1%) | 13 / 2 | 22.05 / 22.06 |
|   ├─ Layer 2 標準均等班長（240分） | 24 | 20 / 4 | 10/20 (50.0%) | 11/20 (55.0%) | 13/20 (65.0%) | 15 / 10 | 22.04 / 22.07 |
|   └─ Layer 2 非均等班長（210/240/270分） | 8 | 7 / 1 | 0/7 (0.0%) | 0/7 (0.0%) | 0/7 (0.0%) | 5 / 2 | 22.05 / 22.06 |
| Layer 3 隨機休假 Fuzz 全部（10s 預算） | 45 | 44 / 1 | 25/44 (56.8%) | 27/44 (61.4%) | 28/44 (63.6%) | 16 / 5 | 10.04 / 10.05 |
|   ├─ SMALL（N=3/4人） | 15 | 15 / 0 | 15/15 (100.0%) | 15/15 (100.0%) | 15/15 (100.0%) | 17 / 17 | 10.03 / 10.04 |
|   ├─ MEDIUM_CLINIC（N=3/5人+小兒固定班） | 15 | 14 / 1 | 10/14 (71.4%) | 12/14 (85.7%) | 11/14 (78.6%) | 16 / 12 | 10.04 / 10.04 |
|   └─ LARGE（N=4/6人 & N=5/8人） | 15 | 15 / 0 | 0/15 (0.0%) | 0/15 (0.0%) | 2/15 (13.3%) | 12 / 5 | 10.04 / 10.06 |
| **Layer 2 + Layer 3 合計** | 77 | 71 / 6 | 35/71 (49.3%) | 38/71 (53.5%) | 41/71 (57.7%) | 15 / 2 | 10.04 / 22.05 |

## 三、低收斂案例清單（`proven_prefix < 15`，共 33 組）

| 編號 | 規模 | 預算(s) | 已證層 | 週目標缺口(晚/AC/早) | 備註 |
|---|---|---:|---:|---|---|
| L2-07 | N=3/5 | 12.0 | 10/19 | 1/0/0 | SINGLE_ORTHO / HEAVY_PARTIAL / UNEVEN_210_240_270 |
| L2-11 | N=4/6 | 12.0 | 13/19 | 0/0/5 | DUAL_FIXED_SUB / UNIFORM_LIGHT / UNEVEN_210_240_270 |
| L2-13 | N=5/7 | 22.0 | 2/19 | 3/14/17 | SHARED_DUAL / MIXED_UNSUBMITTED / UNEVEN_210_240_270 |
| L2-14 | N=5/8 | 22.0 | 10/19 | 0/0/16 | DUAL_FIXED_SUB / HEAVY_PARTIAL / WEEKEND_BOTH_CLOSED |
| L2-16 | N=5/8 | 22.0 | 14/19 | 1/0/0 | SINGLE_ORTHO / UNEVEN_CAPACITIES / SPECIAL_CLOSURE_1D |
| L2-17 | N=6/9 | 22.0 | 13/19 | 0/0/6 | SINGLE_ORTHO / MIXED_UNSUBMITTED / WEEKEND_BOTH_CLOSED |
| L2-19 | N=5/8 | 22.0 | 10/19 | 0/0/6 | SHARED_DUAL / UNIFORM_LIGHT / STD_240 |
| L2-21 | N=6/9 | 22.0 | 2/19 | 77/30/1 | SHARED_DUAL / UNEVEN_CAPACITIES / UNEVEN_210_240_270 |
| L2-22 | N=6/10 | 22.0 | 11/19 | 0/0/0 | SINGLE_ORTHO / UNIFORM_LIGHT / STD_240 |
| L2-23 | N=6/10 | 22.0 | 5/19 | 47/26/7 | DUAL_FIXED_SUB / UNEVEN_CAPACITIES / UNEVEN_210_240_270 |
| L2-24 | N=6/10 | 22.0 | 10/19 | 3/0/1 | SHARED_DUAL / HEAVY_PARTIAL / SPECIAL_CLOSURE_1D |
| L2-25 | N=2/3 | 12.0 | 12/19 | 0/0/0 | SINGLE_ORTHO / MIXED_UNSUBMITTED / WEEKEND_BOTH_CLOSED |
| L2-26 | N=3/4 | 12.0 | 13/19 | 0/0/3 | SINGLE_ORTHO / HEAVY_PARTIAL / UNEVEN_210_240_270 |
| L2-28 | N=4/6 | 12.0 | 12/19 | 0/0/8 | SINGLE_ORTHO / HEAVY_PARTIAL / WEEKEND_BOTH_CLOSED |
| L2-30 | N=5/8 | 22.0 | 5/19 | 19/10/4 | SINGLE_ORTHO / MIXED_UNSUBMITTED / UNEVEN_210_240_270 |
| L2-32 | N=6/10 | 22.0 | 10/19 | 0/0/0 | SINGLE_ORTHO / MIXED_UNSUBMITTED / WEEKEND_BOTH_CLOSED |
| L3-M06 | N=3/5 | 10.0 | 13/19 | 0/0/7 | MEDIUM_CLINIC |
| L3-M15 | N=3/5 | 10.0 | 12/19 | 0/0/5 | MEDIUM_CLINIC |
| L3-L01 | N=4/6 | 10.0 | 13/19 | 0/0/6 | LARGE |
| L3-L02 | N=4/6 | 10.0 | 13/19 | 0/0/5 | LARGE |

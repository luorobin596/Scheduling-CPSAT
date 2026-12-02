# 設計說明：Layer 4 Go/No-Go 量化門檻與報表（design.md）

## 1. 輸入證據
讀取三個前置驗證 change 之 JSON 報告：
- `openspec/changes/2026-12-02-verify-infeasible-boundary-diagnostics/layer1-report.json`
- `openspec/changes/2026-12-02-verify-pairwise-clinic-matrix/layer2-report.json`
- `openspec/changes/2026-12-02-verify-random-leave-fuzz/layer3-report.json`

## 2. Go / No-Go 量化門檻

| 指標類別 | 指標名稱 | Go 門檻 | 說明 |
|---|---|---:|---|
| **硬門檻** | 獨立驗證 0 違規率（Layer 2 + Layer 3 全部可行解） | **100%** | 任一違規即 No-Go |
| **硬門檻** | Layer 1 不可行邊界精準拒絕與診斷命中率 | **100%** | 7 類全數於時限內回報預期診斷碼 |
| **硬門檻** | Layer 3 偶發無解診斷非空率 | **100%** | 不得誤交付、不得回傳空白診斷 |
| **收斂門檻** | 合理人力區間可行情境 `proven_prefix >= 16` 達標率 | **≥ 90%**（目標 ≥ 95%） | 統計 Layer 2 與 Layer 3 分別及合併達標率 |
| **品質觀測** | 週目標缺口為 `0/0/0` 比例（Layer 2 + Layer 3） | 記錄實際比例 | 對非零案例單獨列出供檢核是否為物理下界 |
| **效能觀測** | 求解耗時與 `proven_prefix` 之 P50 / P90 / P99 | 記錄實際數值 | 供規劃未來網頁後端 worker 逾時與併發數 |

## 3. 輸出物
- `openspec/changes/2026-12-02-verify-multi-clinic-go-no-go/go-no-go-report.md`
- `openspec/changes/2026-12-02-verify-multi-clinic-go-no-go/go-no-go-report.json`

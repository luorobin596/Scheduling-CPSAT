# 設計說明：Layer 3 隨機休假模糊壓測（design.md）

## 1. 三種診所原型（固定週目標 1/2/2，2026-12）

| 原型 | 規模與結構 | 隨機休假樣本數 |
|---|---|---:|
| `SMALL` | N=3、4 人、純骨科（供給下緣 ~80%） | 15 組 |
| `MEDIUM_CLINIC` | N=3、5 人、骨科＋小兒 4 固定班（現行診所結構） | 15 組 |
| `LARGE` | N=4、6 人（8 組）＋ N=5、8 人（7 組）、純骨科 | 15 組 |

共 **45 組**確定性隨機種子樣本（可透過環境變數 `FUZZ_SAMPLES_PER_ARCHETYPE` 調整）。

## 2. 隨機休假生成規則（貼近真實診所）
每位員工獨立抽取：
- 10% 機率為 `NOT_SUBMITTED`（無個人排休）。
- 90% 機率為 `SUBMITTED`：抽取 `0～7` 天休假日，其中約 60% 為 `FULL_OFF`、40% 為 `PARTIAL_OFF`（隨機單節 A／B／C，週六僅 A／B），且不對固定班原人與代理人同時抽同一固定班日（除非刻意測撞期，讓隨機結果自然同時包含可行與偶發無解）。

## 3. 驗證不變量與輸出
- 凡 `status in ("OPTIMAL", "FEASIBLE")`：必通過 `validation_errors == ()`、獨立 `violations == []`、獨立 `score` 一致、回補後缺班 `<=` 正常班缺班。
- 凡 `status in ("INFEASIBLE", "NO_SOLUTION_FOUND")`：必不交付班表且 `diagnostics` 非空。
- 輸出 `openspec/changes/2026-12-02-verify-random-leave-fuzz/layer3-report.json` 供 Layer 4 計算 P50／P90／P99 與達標率。

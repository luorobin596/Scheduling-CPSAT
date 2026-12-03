# comfort-scheduling Specification（Delta：Layer 4 Go/No-Go 門檻驗證）

## ADDED Requirements

### Requirement: CPF-REQ-031-L4 多診所部署前 Go/No-Go 量化門檻判定

後端驗證關卡 SHALL 彙整 Layer 1、Layer 2 與 Layer 3 之驗證證據，計算獨立驗證 0 違規率、不可行診斷命中率、`proven_prefix >= 16` 達標率、週目標達成比例與 P50/P90/P99 耗時，並自動輸出可稽核之 Go/No-Go 總報表。

#### Scenario: CPF-AC-031-L4 彙整三層證據並產出最終 Go/No-Go 報表

- **WHEN** 前置 Layer 1～3 報告皆存在，執行 `tests/test_layer4_go_no_go_gate.py`
- **THEN** 驗證所有硬門檻（100% 獨立驗證零違規、100% 不可行精準診斷）皆通過，並輸出包含收斂率、週目標缺口分析與分位數耗時之 `go-no-go-report.md` 與 `go-no-go-report.json`。

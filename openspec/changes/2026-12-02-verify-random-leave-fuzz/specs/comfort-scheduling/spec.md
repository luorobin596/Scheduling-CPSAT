# comfort-scheduling Specification（Delta：Layer 3 隨機休假模糊壓測）

## ADDED Requirements

### Requirement: CPF-REQ-031-L3 固定週目標之隨機休假模糊壓測驗證

後端驗證套件 SHALL 在固定週目標（1 AC / 2 晚 / 2 早）下，對小型、中型（含雙職固定班）與中大型三種診所原型執行批量確定性隨機休假模糊壓測（混用全天休、半日休、不均天數與未提交），驗證所有可行解 100% 通過獨立驗證且所有偶發無解皆安全拒絕附診斷。

#### Scenario: CPF-AC-031-L3 批量隨機休假壓測零違規且輸出統計證據

- **WHEN** 執行 `tests/test_layer3_random_leave_fuzz.py`（45 組隨機休假劇本）
- **THEN** 全部可行樣本獨立 `violations == []` 與 `score` 一致，全部無解樣本安全拒絕且具非空 `diagnostics`，並輸出 `layer3-report.json`。

# comfort-scheduling Specification（Delta：Layer 2 Pairwise 成對組合驗證）

## ADDED Requirements

### Requirement: CPF-REQ-031-L2 固定週目標之 Pairwise 成對參數組合驗證

後端驗證套件 SHALL 在固定週目標（1 AC / 2 晚 / 2 早）下，以確定性 Pairwise 成對覆蓋生成跨規模、職務結構、排休分布、營業班長與月份長度之多診所組合，驗證所有可行解 100% 通過獨立驗證與分數重算，並量化記錄 `proven_prefix >= 16` 達標率與週目標缺口。

#### Scenario: CPF-AC-031-L2 Pairwise 全數組合獨立驗證零違規且輸出證據

- **WHEN** 執行 `tests/test_layer2_pairwise_matrix.py` 覆蓋所有成對參數組合
- **THEN** 所有可行情境獨立 `violations == []` 且 `score` 重算一致，無解情境皆附具體診斷碼且不誤交付，並輸出 `layer2-report.json`。

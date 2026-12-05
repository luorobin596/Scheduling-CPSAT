# comfort-scheduling Specification（Delta：L04 精確比例離散度收斂強化）

## ADDED Requirements

### Requirement: CPF-REQ-029 精確比例離散度（L04）之數學等價收斂強化

運算核心 SHALL 在維持 19 層字典序與精確分數比較語義完全不變的前提下，於第 3 層（`normal_ratio_spread`）證完最優後，將已證實之最大達成率差值轉化為第 4 層（`normal_ratio_dispersion`）之精確隱含界，並於安全整數範圍內採用單目標精確整數編碼與緊緻平方約束，避免異質制度容量導致第 4 層長期停滯並餓死後續週目標層。

#### Scenario: CPF-AC-029 異質制度容量快速通過 L04 並收斂至 L16 以上

- **WHEN** 5 位以上正職因個人排休天數各不相同（如 0/5/7/9/12 天）而具備全相異制度容量，執行完整兩階段排班（預算 30 秒）
- **THEN** 運算核心快速證完 L04 並推進至 `proven_prefix >= 16`，所有 19 層分數與獨立 `score(metrics)` 重算完全一致，且獨立硬條件驗證零違規。

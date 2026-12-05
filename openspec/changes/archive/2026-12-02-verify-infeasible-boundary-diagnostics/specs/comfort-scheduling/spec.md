# comfort-scheduling Specification（Delta：Layer 1 不可行邊界驗證）

## ADDED Requirements

### Requirement: CPF-REQ-031-L1 多診所不可行邊界安全拒絕與診斷驗證

後端驗證套件 SHALL 驗證 7 類典型不可行診所設定均於短時間內安全拒絕、絕不交付合法班表，且回報預期之具體錯誤類型或結構化診斷碼（含日期與細節）。

#### Scenario: CPF-AC-031-L1 全部 7 類不可行邊界 100% 精準診斷

- **WHEN** 執行 `tests/test_layer1_infeasible_boundaries.py` 涵蓋週六過人、撞期短缺、不同人數不足、無代理人、指定班衝突、超週末固定休診與資格缺失等 7 類案例
- **THEN** 全部案例皆於耗時門檻內安全拒絕，診斷碼命中率達 100%，並輸出 `layer1-report.json`。

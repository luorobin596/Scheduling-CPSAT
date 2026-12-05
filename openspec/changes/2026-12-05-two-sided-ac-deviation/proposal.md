# Proposal

## Why

在 2027 年 1 月實際診所排班試排中，當舒適公平型設定為「AC 週目標 1 天、其他晚班 2 天、早班 2 天」時，正常班多次排出「該週全體五位正職皆為 2 天 AC」（`[2, 2, 2, 2, 2]`）。主因是現行 `CPF-REQ-018` 的第 9、10 層僅以單邊缺口 `d = max(0, 目標 − 實際)` 評分指定組合班（AC），對超標不計懲罰，導致全員 2 AC 與全員 1 AC 在 L09～L13 皆為 `0`；此外當少數人因 B 班容量或排休被迫出現 2 AC 時，L11 週內極差甚至會主動把其餘人一併拉高至 2 AC 以換取極差 `0`。

## What Changes

- 保留「指定組合班計入總晚班」（`CPF-REQ-013`、`CPF-REQ-014`）及既有的 **19 層**字典序向量結構，以維持總晚班天數公平性與既有歷史快照相容。
- 修改 `CPF-REQ-018` 的第 9、10 層語義：將指定組合班（AC）由單邊缺口 `max(0, 目標 − 實際)` 改為**雙向偏差 `|實際 − 目標|`**（第 9 層合計、第 10 層平方和），使少排與超標皆在進入 L11 極差比較前受控。
- 維持晚班（L07–L08）與早班（L14–L15）既有單邊缺口語義，並維持既有 19 層內部鍵名（`ac_deficit_sum`、`ac_deficit_squares`）以 100% 相容已保存的 SQLite 快照。
- 補齊獨立評分、CP-SAT 求解器與 2027-01 實際診所案例的回歸測試。

## Capabilities

### New Capabilities

（無新增能力；僅修正既有舒適公平型排班計分規則。）

### Modified Capabilities

- `comfort-scheduling`: 修改 `CPF-REQ-018` 第 9、10 層，將指定組合班的週目標評分從單邊缺口改為雙向偏差 `|實際 − 個人調整後目標|`（合計與平方和），杜絕無故全員超標與 L11 向上拉齊現象。

## Impact

- 規格：[openspec/specs/comfort-scheduling/spec.md](../../../specs/comfort-scheduling/spec.md)（`CPF-REQ-018`）
- 獨立評分：[src/scheduling/scoring.py](../../../../src/scheduling/scoring.py)（`score`）
- 求解器：[src/scheduling/solver.py](../../../../src/scheduling/solver.py)（`_ObjectiveBuilder`、`build_19_objectives`）
- 測試：[tests/test_scoring.py](../../../../tests/test_scoring.py)、[tests/test_solver_oracle.py](../../../../tests/test_solver_oracle.py) 及新增 2027-01 回歸測試
- 不變更 API 契約、資料庫 schema、既有 19 層鍵名、`Metrics` 結構與報告欄位格式。

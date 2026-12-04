# 依逐班人力推算每日不同正職下限

## Why

設定每班下限與個人每日班數後，系統可按當日實際開班推算必需的不同正職人數。週六早、午班允許同一位正職承接時，兩班各需一人的例行設定可推得一位，不受先前手填數字影響。

## What Changes

- 設定頁移除每日不同正職人數輸入。新版保存以 `null` 表示自動；API 省略欄位時亦採自動。
- 求解診斷與獨立驗證依有效開班、逐班人數、時段重疊與每人每日班數推算下限。共用時段以職務最低人數及其他開班職務的上限確認各職務至少應有的人數。
- 已保存的明示清單仍用於舊設定與既有工作快照。由設定頁保存可建立採自動推算的後續版本。

## Dependencies

- [合法正常班](../archive/2026-11-27-solve-legal-normal-month/proposal.md)與[職務需求輸入](../2026-12-04-compact-role-coverage/proposal.md)提供逐班硬條件、停開資訊及原始需求。

## Capabilities

- `comfort-scheduling` 的 `CPF-REQ-006`、`schedule-data` 的 `API-REQ-002`、`configuration-ui` 的 `UI-REQ-009`。

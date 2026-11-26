# 整月可行的正常班

## Why

就單一預排休方案已有合法性案例；整月執行仍需協調候選重選、代班與獨立檢查，才能把真正合法的選擇交給公平性求解。

## What Changes

- 從候選預排休組合建正常月模型，在共用時限內重選並保留診斷。
- 由原始輸入重算硬條件與有效人力，允許所有合法代班者進入後續比較。

## Capabilities

### New Capabilities

無。

### Modified Capabilities

- `comfort-scheduling` — CPF-REQ-009 增列代班候選因當日跨職務班數與時段限制而縮減的驗收。

## Impact

前置 change 為 expand-month-input。涵蓋 T13 重選與 T14–15；涉及 normal.py、validation.py 與日期、預排休資料。後續 optimize-month-fairness 採用此模型。

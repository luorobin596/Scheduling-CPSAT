# 正常班凍結與動態回補

## Why

合法正常班提供了公平性基準。交付整月結果還需要對系統預排休的缺額逐次回補，且使用者須能核對回補前後數值。

## What Changes

- 保存記憶體內經核對的正常快照，在允許職務逐組嘗試合法回補，每次更新排序。
- 交付可追溯的最終指派及缺額，同時保留正常班的分數與工時口徑。

## Capabilities

### New Capabilities

無。

### Modified Capabilities

- `comfort-scheduling` — CPF-REQ-025 增列低工時單節與較高工時雙節競逐同一剩餘名額的驗收。

## Impact

前置 change 為 optimize-month-fairness。承接 T17 與 T20 的運算資料部分、API-REQ-011。輸出為下一階段 SQLite 保存與報告可讀的同一次 normal／final 結果。

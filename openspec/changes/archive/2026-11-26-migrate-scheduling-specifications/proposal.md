# Proposal

## Why

原規格把排班行為、診所填值與工程提案分散記錄於多份文件。同一需求跨越求解、保存與畫面時，後續開發需要能辨認主責規格、原決策狀態以及可重現的驗收情境。

## What Changes

- 以七個能力承接首版規格、診所驗收資料與後續版本邊界，保留原需求及驗收編號。
- 將輸入、動作與可觀察結果寫成 OpenSpec 情境。工程設計、實驗證據及待議事項另標示狀態。
- 以根目錄 PLAN.md 安排後端運算、資料庫、輸入與接口、班表顯示、整合驗收五階段，沿用已有任務證據。

## Capabilities

### New Capabilities

- `comfort-scheduling` — 完整月正常排班、預排休、十九順位、回補及獨立驗證。
- `schedule-data` — 設定輸入、來源、SQLite 版本、結果快照與統計口徑。
- `scheduling-service` — 後端請求檢核、執行狀態、報告交付與寄送。
- `configuration-ui` — 管理者設定、月份意願、模式與發起排班。
- `schedule-view` — 指定版本的班表、歷史、報告及寄送操作。
- `clinic-acceptance-profile` — 將本診所已確認、待核對及待提供的輸入用於實例驗收。
- `release-scope` — 時數達標型的決策邊界、後續月份銜接與網站版本交付條件。

### Modified Capabilities

原 OpenSpec 正式規格目錄尚無能力。

## Impact

移交對象為規格、索引與交付計畫。應用程式、資料庫與 T01–T24 的驗收進度沿用現況；本次變更可封存的條件是文件逐項覆核完成。

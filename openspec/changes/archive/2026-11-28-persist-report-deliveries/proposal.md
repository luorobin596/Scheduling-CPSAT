# Proposal — 保存與結果同版的報告、PDF 與寄送紀錄

## Why

結果版本已可保存，報告及其後續寄送仍需要穩定的歸屬，才能在重啟後證明拿到哪一版產物。

## What Changes

- 為每個結果與範本版本保存報告資料、產物狀態、HTML 與 PDF。
- 將每次使用者寄送意圖、收件者與結果連回其報告，區分重試與再次寄送。

## Capabilities

### New Capabilities

無。

### Modified Capabilities

- `schedule-data` — API-REQ-003 加入重啟後針對歷史版讀取原附件與寄送紀錄的案例。

本次新增的情境是工程驗收提案。原需求的核准或確認狀態涵蓋既有內容，新增情境隨本 change 審閱。

## Impact

前置變更為 persist-run-versions。第二階段。完成 T20–23 的 SQLite 關聯與資料查核，支援 API-REQ-003／004／005／012。以預製報告及 PDF 位元組驗收，轉檔、網頁顯示與實際寄送在後續切片。

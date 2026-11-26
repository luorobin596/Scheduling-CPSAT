# 檢視與下載同版報告

## Why

正常班與回補後的工時採不同口徑。管理者下載的報告必須能與所選版本逐欄核對。

## What Changes

T20–21、T23 的報告部分。建立結構化報告、網頁、同版 PDF 與結果頁下載入口。

前置交付為 browse-version-schedules、persist-report-deliveries。

## Capabilities

### New Capabilities

本次沿用現有能力。

### Modified Capabilities

- `schedule-view` 的「UI-REQ-018」補入「報告生成期間已有新版排班」驗收情境。

本次新增的情境是工程驗收提案。原需求的核准或確認狀態涵蓋既有內容，新增情境隨本 change 審閱。

## Impact

從已驗證的 run 結果、輸入與既有報告儲存關聯取得資料，輸出 HTML 及 PDF。

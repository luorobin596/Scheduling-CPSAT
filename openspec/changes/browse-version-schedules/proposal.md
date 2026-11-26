# 瀏覽指定版本的月班表

## Why

同一月份重排後，管理者需要回看當次設定與班次，才能比較兩次排班結果。

## What Changes

T19、T23 的班表部分。串接同月版本列表與指定 run 的詳情，顯示該版的當月日期、職務、正兼職、來源與缺額。

前置交付為 execute-saved-month。

## Capabilities

### New Capabilities

本次沿用現有能力。

### Modified Capabilities

- `schedule-view` 的「UI-REQ-005」補入「切回舊版時還原當時的員工與職務顏色」驗收情境。

## Impact

現有 web/src/App.tsx 與設定頁可作為瀏覽器入口。接入按月列版本及 run 詳情的 API。

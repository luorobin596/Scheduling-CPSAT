# 依管理者選擇寄送指定報告

## Why

管理者可在重排後選舊版寄送，需要確認郵件正文、PDF 與畫面所選結果相符。

## What Changes

T22、T23 的寄送部分。接通結果頁收件信箱、寄送工作與處理狀態，使用受控郵件替身驗收。

前置交付為 render-version-reports、persist-report-deliveries。

## Capabilities

### New Capabilities

本次沿用現有能力。

### Modified Capabilities

- `scheduling-service` 的「API-REQ-005」補入「寄送途中中斷後回看舊版」驗收情境。

本次新增的情境是工程驗收提案。原需求的核准或確認狀態涵蓋既有內容，新增情境隨本 change 審閱。

## Impact

沿用已保存的報告及附件，接入結果頁、工作空間內寄送記錄與郵件轉接器。

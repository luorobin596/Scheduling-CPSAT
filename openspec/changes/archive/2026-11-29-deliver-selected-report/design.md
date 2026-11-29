# 依管理者選擇寄送指定報告

## Context

沿用已保存的報告及附件，接入結果頁、工作空間內寄送記錄與郵件轉接器。 前置為 render-version-reports、persist-report-deliveries。

## Goals / Non-Goals

以「寄送途中中斷後回看舊版」為交付例。受控替身可記錄收件人、正文與附件，正式 SMTP 憑證並非本次驗收前提。

## Decisions

按 reportId 取得凍結資料，在外部寄送前保存意圖，同次請求重試沿用識別鍵。依 D-API-07 的工程提案，送出前後分別追蹤狀態；確定失敗與結果不明分開顯示。

## Risks / Trade-offs

SMTP 回應與資料庫提交之間可能中斷。驗收必須把「已接受」與「無法確認」分開，並驗證讀取、下載與重啟不會觸發寄送。

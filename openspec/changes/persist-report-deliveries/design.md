# Design

## Context

前置變更 persist-run-versions 提供已驗證的正常／最終快照、結果 ID 與資料範圍。T20–23 的後續畫面、列印與寄送需要依 reportId 連回同一個結果。此處以兩份內容不同的人工 HTML、PDF 及已知寄送狀態驅動儲存層驗收。

## Goals / Non-Goals

本次交付報告、附件及寄送紀錄的 SQLite 生命週期。HTML 渲染、PDF 排版、瀏覽器下載與 SMTP 交付分別留給報告與整合階段。

## Decisions

- 沿 D-API-05／06 建立 reports 與 deliveries，外鍵帶工作空間；每個結果與 templateVersion 唯一對應報告，另版範本另存。保存不可變統計資料、HTML、PDF BLOB 與個別產物狀態。
- 將 reportId、收件者、狀態、錯誤及時間納入寄送紀錄；同一報告可有多個明確意圖。D-API-07 的冪等識別與寄送意圖同交易建立，回放後取得原紀錄。寄送中斷的結果可標 UNKNOWN。
- 產物和寄送狀態更新採短交易，查詢或更新均攜帶相同工作空間。工作求解完成狀態獨立於後續產物狀態。

## Risks / Trade-offs

PDF 存 SQLite 可避免外部檔案與資料列各自提交的問題。以可區別的位元組測錯版、重啟及讀取來源，以失敗寫入測部分提交；受控資料只證明關聯與保存，後續仍需渲染檢查中文、分頁及寄信結果。

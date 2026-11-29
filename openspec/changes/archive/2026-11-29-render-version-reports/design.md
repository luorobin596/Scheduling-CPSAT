# 檢視與下載同版報告

## Context

從已驗證的 run 結果、輸入與既有報告儲存關聯取得資料，輸出 HTML 及 PDF。 前置為 browse-version-schedules、persist-report-deliveries。

## Goals / Non-Goals

以「報告生成期間已有新版排班」為交付例。驗收使用兩版快照，本交付只需瀏覽器及 PDF 渲染。

## Decisions

按選定結果及範本版本凍結報告資料。正常單節與週班型採第一輪，週六實際分配採最終班。HTML 與 PDF 使用相同資料；依 D-API-10 提案渲染中文、背景與分頁。失敗可從固定快照重建。

## Risks / Trade-offs

若查詢「目前版本」，重試可能取到別次執行；測試須在甲版 PDF 失敗及重試之間建立乙版。

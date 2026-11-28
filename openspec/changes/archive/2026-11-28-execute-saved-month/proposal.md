# Proposal — 以已保存月份建立排班工作並查詢進度

## Why

已有可保存的月份與可用的求解器後，管理者需要能發起排班、在缺漏意願時選擇是否繼續，並辨認中途離開或服務重啟後的結果。

## What Changes

- 由後端核對指定設定版本與未填名單，接通確認或取消；同次意圖的網路重試回到原工作。
- 接通背景月求解、進度查詢、狀態回復與條件式發布；頁面可恢復查詢或辨認中斷。

## Capabilities

### New Capabilities

無。

### Modified Capabilities

- `scheduling-service` — API-REQ-009 加入缺漏確認已受理、回應遺失後再送的案例。

本次新增的情境是工程驗收提案。原需求的核准或確認狀態涵蓋既有內容，新增情境隨本 change 審閱。

## Impact

前置變更為 submit-month-settings、persist-run-versions。第三階段。完成 T10 的執行確認和 T18 的 API、背景工作與復原部分，支援 UI-REQ-015、API-REQ-007／009／012。以人工月份測試真實 HTTP 與工作接口，最終查詢交由班表頁使用。

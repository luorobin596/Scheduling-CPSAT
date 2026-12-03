# Tasks：新增獨立「人數建議對照表」頁面與可排保證驗證

## 1. 後端 SPA 路由與對照表共用定義
- [x] 1.1 建立單一資料來源 `web/src/staffingGuideData.json`（前後端與測試共用）並於 `src/scheduling/api.py` 補上 `/staffing-guide` SPA 路由。

## 2. 前端獨立頁面與導覽接入
- [x] 2.1 建立 `web/src/StaffingGuide.tsx`，呈現標準 N=2～6 建議人數對照表、適用前提與「依目前診所設定即時試算」區塊（支援 `?month=YYYY-MM`）。
- [x] 2.2 更新 `web/src/App.tsx` 接入 `/staffing-guide` 路由與頂部導覽列「人數建議」連結，`npm run build` 零錯誤通過。

## 3. 自動化可排保證與瀏覽器驗證
- [x] 3.1 建立並執行 `tests/test_staffing_guide_guarantee.py`（29/29 通過，耗時 61.61s）：表內全部 9 組 `(N, P)` 於 0 休假、臨界 `P-2` 同日全休與混合隨機休假皆 100% 合法可排、獨立驗證 0 違規；2 組超上限反向緊界測試正確觸發 `DAILY_CAPACITY_EXCEEDED_BY_STAFF`。
- [x] 3.2 建立並執行 `tests/browser/test_staffing_guide.py`（1/1 通過，耗時 2.28s）：驗證 `/staffing-guide` 導覽、重整、標準表格呈現與超限警告提示。

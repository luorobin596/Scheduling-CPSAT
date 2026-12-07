# Tasks：移除後端 Chromium PDF，改為前端瀏覽器列印／另存 PDF

## 1. 依賴與報告渲染瘦身
- [x] 1.1 更新 `pyproject.toml`：將 `playwright` 自正式 `dependencies` 移除（保留於 `dev` 供測試使用）。
- [x] 1.2 更新 `src/scheduling/reporting.py`：移除後端 Chromium PDF 渲染，為凍結 HTML 報告補齊系統中文字型堆疊、`@media print`（A4 landscape、`print-color-adjust: exact`、`.no-print`）、「列印／另存 PDF」按鈕與 `?print=1` 自動列印支援。
- [x] 1.3 更新 `src/scheduling/report_service.py` 與 `src/scheduling/api.py`：報告流程精簡為 `data` → `html`；`GET /api/reports/{report_id}/pdf` 回傳 `410 SERVER_PDF_REMOVED`。

## 2. 受控郵件寄送瘦身
- [x] 2.1 更新 `src/scheduling/mail.py` 與 `src/scheduling/delivery_service.py`：移除 PDF 附件要求，改以表格式 HTML 內文（＋純文字備援）寄送，就緒檢查改依 `data` 與 `html`。

## 3. 前端結果頁更新
- [x] 3.1 更新 `web/src/ScheduleView.tsx`：改為「列印／另存 PDF」入口（`/api/reports/{reportId}?print=1`），移除後端 PDF 狀態顯示與寄送「附 PDF」文案；執行 `npm run build` 驗證零錯誤。

## 4. 測試更新與回歸驗證
- [x] 4.1 更新 `tests/test_render_version_reports.py`、`tests/test_deliver_selected_report.py`、`tests/test_accept_local_clinic_flow.py` 與對應瀏覽器測試，驗證凍結 HTML 列印樣式、`410` 回應、純表格式 HTML 郵件寄送與重啟復原。
- [x] 4.2 執行完整前後端單元、整合與瀏覽器回歸測試確認全數通過。

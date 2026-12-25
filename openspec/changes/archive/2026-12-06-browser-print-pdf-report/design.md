# 設計說明：移除後端 Chromium PDF 並改為瀏覽器列印／另存 PDF（design.md）

## 1. 依賴瘦身（`pyproject.toml`）
- 將 `playwright==1.65.2` 自 `[project].dependencies` 移除。
- 保留 `pytest-playwright` 於 `[dependency-groups].dev`，確保開發與 CI 仍可執行瀏覽器端到端測試，但正式部署映像檔完全不需安裝 Chromium 與 `fonts-noto-cjk`。

## 2. 凍結 HTML 報告列印強化（`src/scheduling/reporting.py`）
- 移除 `render_pdf_from_html`（或 Chromium 呼叫實作）；`reporting.py` 維持零 OR-Tools／SQLite／FastAPI／Playwright 依賴。
- 於凍結 HTML 範本內建：
  1. **系統中文字型堆疊**：`font-family: "PingFang TC", "Microsoft JhengHei", "Noto Sans TC", sans-serif;`
  2. **橫式列印與保色 CSS**：
     ```css
     @page { size: A4 landscape; margin: 10mm; }
     @media print {
       body { -webkit-print-color-adjust: exact; print-color-adjust: exact; }
       .no-print { display: none !important; }
     }
     ```
  3. **操作列（`.no-print`）**：頂部放置「列印／另存 PDF」按鈕（呼叫 `window.print()`），並附小段 inline script：當網址帶 `?print=1` 時於 `window.addEventListener("load", ...)` 自動呼叫 `window.print()`。

## 3. 報告服務與 API 調整（`report_service.py`, `api.py`, `report_store.py`）
- `reports` 資料表維持既有欄位結構（不更動 `schema_v3.sql`，舊資料 100% 相容）。
- `ReportService` 僅執行 `data` 與 `html` 兩階段渲染，不再呼叫任何 PDF renderer；新建立的報告其 `pdf_state` 維持 `"PENDING"`（或標為不適用且 `pdf_bytes = NULL`），整體報告就緒條件改為 `data_state == "READY" and html_state == "READY"`。
- `GET /api/reports/{report_id}`：回傳凍結 HTML 報告（支援 `?print=1` 參數於前端開啟即列印）。
- `GET /api/reports/{report_id}/pdf`：回傳 `410 Gone`（`code: "SERVER_PDF_REMOVED"`），提示改用 `GET /api/reports/{report_id}?print=1` 透過瀏覽器列印／另存 PDF。
- `POST /api/runs/{run_id}/report` 與 `POST /api/reports/{report_id}/retry`：只針對 `data` 與 `html` 階段重試。

## 4. 受控郵件寄送調整（`delivery_service.py`, `mail.py`）
- `build_delivery_email` 移除 `pdf_bytes` 必填參數與 PDF MIME 附件，改以 `multipart/alternative`（純文字摘要＋完整表格式 HTML 內文，含正常／回補／總工時、週目標與缺額、對應版本編號）。
- `DeliveryService` 發起寄送前置條件改為「凍結報告 `data` 與 `html` 已就緒」，不再要求 `pdf_state == "READY"`。

## 5. 前端結果頁調整（`web/src/ScheduleView.tsx`）
- 將原本「下載 PDF」連結／按鈕替換為「**列印／另存 PDF**」（另開分頁連至 `/api/reports/{reportId}?print=1`）。
- 移除後端 PDF 狀態徽章（`PDF 準備中`／`PDF 失敗`），改以單一「網頁報告就緒／準備中／失敗」狀態呈現，失敗時可重試同版 HTML 報告。
- 寄送區塊文案改為「寄送表格式班表郵件（同版凍結報告）」，移除「附 PDF」字樣。

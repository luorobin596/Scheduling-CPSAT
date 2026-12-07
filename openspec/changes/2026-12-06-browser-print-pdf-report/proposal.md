# 移除後端 Chromium PDF 渲染，改為前端瀏覽器列印／另存 PDF

## Why

現行後端報告服務依賴 Playwright 無頭 Chromium 與 Linux 中文字型在伺服器端產出 PDF，導致：
1. 雲端容器映像檔龐大（約 1.5 GB），且單次渲染消耗 300～800 MB 記憶體，大幅墊高雲端主機規格與月營運成本。
2. 系統已產出與選定版本嚴格綁定之凍結 HTML 報告（Jinja2），改由使用者端瀏覽器內建列印功能（`window.print()`）另存 PDF，即可在**伺服器零 Chromium、零字型、零 PDF 儲存成本**下輸出同等品質之中文 PDF。

## What Changes

1. **移除正式環境後端 PDF 渲染與 Playwright 執行期依賴**：
   - 將 `playwright` 自 `pyproject.toml` 正式依賴移除（僅保留於 `dev` 供自動化瀏覽器測試）。
   - `reporting.py` 與 `report_service.py` 不再呼叫無頭 Chromium 產出 PDF；報告生命週期精簡為 `data` → `html` 兩階段。
   - 既有 SQLite `reports` 資料表保留 `pdf_state`／`pdf_bytes` 欄位維持向下相容（不需破壞性重建舊庫），但新報告不再產生伺服器端 PDF；`GET /api/reports/{report_id}/pdf` 回傳明確停用訊息（`410 GONE`）。
2. **強化凍結 HTML 報告之瀏覽器列印樣式（`reporting.py`）**：
   - 採用系統繁體中文字型堆疊（`PingFang TC`, `Microsoft JhengHei`, `Noto Sans TC`）。
   - 內建 `@media print` 橫式 A4 版面（`@page { size: A4 landscape; margin: 10mm; }`）與 `print-color-adjust: exact`，確保個人休假淺藍、系統預排休／回補淺綠、職務停開淺紅與小兒紅字完整列印。
   - 報告頂部提供「列印／另存 PDF」按鈕（列印時自動隱藏 `.no-print`），並支援 `?print=1` 自動觸發列印對話框。
3. **前端操作調整（`ScheduleView.tsx`）**：
   - 將「下載 PDF」改為「列印／另存 PDF」（開啟同版凍結 HTML 報告並觸發列印），不再顯示後端 PDF 準備或失敗狀態。
4. **受控郵件寄送瘦身（`delivery_service.py`, `mail.py`）**：
   - 維持表格式 HTML 郵件內文（附純文字備援）與版本可追溯性，**移除伺服器端 PDF 附件**；只要凍結 `data` 與 `html` 就緒即可發起寄送。

## Dependencies

- **前置條件（Prerequisites）**：
  - 已封存：[2026-11-29-render-version-reports](../archive/2026-11-29-render-version-reports/proposal.md)（凍結版報告框架）。
  - 已封存：[2026-11-29-deliver-selected-report](../archive/2026-11-29-deliver-selected-report/proposal.md)（受控寄送流程）。
- **被以下 change 依賴（Downstream Dependents）**：
  - 後續輕量化 Docker 容器化（`FUT-008`）與雲端部署方案（無需於容器安裝 Chromium 與中文字型）。

## Out of Scope

- 不修改任何排班演算法、19 層最佳化、動態回補或設定契約。
- 不修改 SQLite schema 版本（保留 `reports` 既有欄位向下相容）。
- 不含本次容器化（`Dockerfile`）與 PostgreSQL 遷移實作（另開獨立 change）。

## Capabilities

### Modified Capabilities

- `schedule-view`：更新 `UI-REQ-018`、`UI-REQ-019`（改由瀏覽器列印／另存 PDF，寄送改為純表格式 HTML 內文）。
- `scheduling-service`：移除後端 PDF 渲染狀態與 PDF 附件組裝。
- `schedule-data`：更新報告產物契約（凍結 `data` 與 `html`，新報告不產出 `pdf_bytes`）。
- `clinic-acceptance-profile`：更新端到端追溯驗收口徑（設定 → 班表 → 凍結 HTML／瀏覽器列印樣式 → HTML 表格郵件）。
- `release-scope`：將伺服器端 PDF 渲染與 PDF 郵件附件列為未來選配擴充（`FUT-009`）。

## Impact

- 依賴：`pyproject.toml`（移除正式環境 `playwright`）
- 後端：`src/scheduling/reporting.py`、`src/scheduling/report_service.py`、`src/scheduling/delivery_service.py`、`src/scheduling/mail.py`、`src/scheduling/api.py`
- 前端：`web/src/ScheduleView.tsx`
- 測試：`tests/test_render_version_reports.py`、`tests/test_deliver_selected_report.py`、`tests/test_accept_local_clinic_flow.py`、`tests/browser/` 對應測試

# scheduling-service Specification（Delta：移除後端 PDF 渲染與附件）

## MODIFIED Requirements

### Requirement: API-REQ-011 求解、凍結 HTML 報告與寄送狀態分離

服務 SHALL 分別提供求解狀態、凍結報告（`data` 與 `html`）狀態與寄送狀態，並讓各項交付連回同一次輸入及選定結果；正式執行環境 SHALL 不依賴 Playwright 或無頭 Chromium 渲染 PDF，`GET /api/reports/{report_id}/pdf` 回傳 `410 GONE`（`SERVER_PDF_REMOVED`）指引改用凍結 HTML 報告列印。

#### Scenario: API-AC-011 報告僅執行 data 與 html 兩階段並拒絕後端 PDF 端點

- **WHEN** 排班工作發布合法班表並觸發同版報告渲染，隨後呼叫 `GET /api/reports/{report_id}` 與 `GET /api/reports/{report_id}/pdf`
- **THEN** `GET /api/reports/{report_id}` 回傳含 `@media print` 橫式列印樣式之凍結 HTML；`GET /api/reports/{report_id}/pdf` 回傳 `410` 且 `error.code == "SERVER_PDF_REMOVED"`。

### Requirement: API-REQ-012 受控表格式郵件寄送

服務 SHALL 在使用者選定已就緒（`data` 與 `html` 皆 `READY`）之凍結報告、提供收件信箱並發起寄送時，用該結果製作表格式 HTML 內文（含純文字備援），不夾帶伺服器端 PDF 附件，並保存可查詢的寄送結果。

#### Scenario: API-AC-012 報告 HTML 就緒即可發起無 PDF 附件寄送

- **WHEN** 凍結報告之 `data` 與 `html` 狀態皆為 `READY`（無伺服器端 `pdf_bytes`），使用者附帶 `Idempotency-Key` 發起寄送
- **THEN** 服務送出含表格式 HTML 內文之郵件（無 PDF 附件）並保存寄送狀態；重放同一冪等鍵不重複寄信。

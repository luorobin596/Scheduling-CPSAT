# Spec Delta

## MODIFIED Requirements

### Requirement: API-REQ-012 可分辨計算與交付的結果（已確認範圍）

服務 SHALL 分別提供求解狀態、凍結報告（`data` 與 `html`）狀態與寄送狀態，並讓各項交付連回同一次輸入及選定結果。只有經獨立驗證的合法班表可交付；軟目標未達須可說明。正式執行環境 SHALL 不依賴 Playwright 或無頭 Chromium 渲染 PDF，`GET /api/reports/{report_id}/pdf` 回傳 `410 Gone`（`SERVER_PDF_REMOVED`）指引改用凍結 HTML 報告列印。

#### Scenario: API-AC-012 可行解完成後郵件失敗

- **WHEN** 求解在限時內得到可行但未證明最優的正常班，完成回補及驗證後交付，而該版本寄送失敗
- **THEN** 班表與既有凍結 HTML 報告仍可依原版本查閱與瀏覽器列印，求解標為可行並保留停止原因；寄送另列失敗
- **AND** 報告列出未達或超過軟目標在人員、週次、目標、實際值與差額上的明細，以及個人工時達成率

#### Scenario: 尚無經驗證結果

- **WHEN** 求解超時仍未找到合法解、已證明無解、輸入有誤、模型有誤或驗證失敗
- **THEN** 依實際原因回報相應狀態，沒有可供採用的成功班表；已證明最優與僅有合法解的結果亦可辨別

#### Scenario: 報告僅執行 data 與 html 兩階段並拒絕後端 PDF 端點

- **WHEN** 排班工作發布合法班表並觸發同版報告渲染，隨後呼叫 `GET /api/reports/{report_id}` 與 `GET /api/reports/{report_id}/pdf`
- **THEN** `GET /api/reports/{report_id}` 回傳含 `@media print` 橫式列印樣式之凍結 HTML；`GET /api/reports/{report_id}/pdf` 回傳 `410` 且 `error.code == "SERVER_PDF_REMOVED"`。

### Requirement: API-REQ-005 將選定版本寄往本次指定信箱（已核准）

服務 SHALL 在已登入使用者選定所屬工作空間且已就緒（`data` 與 `html` 皆 `READY`）的凍結報告、提供收件信箱並發起寄送時，用該結果製作表格式 HTML 內文（含純文字備援、不夾帶伺服器端 PDF 附件）並保存可查詢的寄送結果。未登入訪客之暫存報告 MUST NOT 建立資料庫寄送紀錄，並回傳需登入之拒絕回應。

#### Scenario: API-AC-005 歷史版本是這封信的來源

- **WHEN** 已登入帳號同月已有甲、乙兩版，管理者開啟甲版，指定收件者並寄送
- **THEN** 內文表格與甲版網頁引用相同報告（無伺服器端 PDF 附件），寄送記錄可查得該版本、收件人及處理結果
- **AND** 單純檢視或列印任一版本均不建立寄送意圖

#### Scenario: 寄送途中中斷後回看舊版

- **WHEN** 已登入管理者選擇舊版寄送，郵件可能已獲 SMTP 接受但應用在保存確認前中斷，之後重新開啟該版
- **THEN** 可查看同一次意圖及其結果不明狀態；重開或重試查詢不會自動再寄。管理者再次明確寄送才建立另一個意圖，內容仍為所選版本。

#### Scenario: 未登入訪客發起寄送遭拒

- **WHEN** 未登入訪客嘗試對暫存報告呼叫郵件寄送端點
- **THEN** 服務拒絕該請求（401 Unauthorized 或 403 Forbidden）且不寫入任何寄送紀錄，不影響訪客檢視網頁報告與列印／另存 PDF。

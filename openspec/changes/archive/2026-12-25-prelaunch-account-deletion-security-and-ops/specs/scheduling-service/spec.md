# Spec Delta

## MODIFIED Requirements

### Requirement: API-REQ-005 將選定版本寄往本次指定信箱（已核准）

服務 SHALL 透過功能開關（預設關閉）控管郵件寄送能力。當開關關閉時，服務 MUST 不啟動背景寄送執行緒，且全部郵件寄送與查詢端點（`POST /api/reports/{reportId}/deliveries`、`GET /api/reports/{reportId}/deliveries`、`GET /api/deliveries/{deliveryId}`）MUST 於第一順位確定性回傳 `403 Forbidden`（`FEATURE_DISABLED`）且不建立寄送紀錄。當開關啟用時，依序驗證登入工作階段（未登入回 `401 AUTH_REQUIRED`）與工作空間歸屬後製作表格式 HTML 內文並保存寄送結果。

#### Scenario: API-AC-005 歷史版本是這封信的來源

- **WHEN** 郵件寄送功能開關啟用且已登入帳號同月已有甲、乙兩版，管理者開啟甲版，指定收件者並寄送
- **THEN** 內文表格與甲版網頁引用相同報告（無伺服器端 PDF 附件），寄送記錄可查得該版本、收件人及處理結果
- **AND** 單純檢視或列印任一版本均不建立寄送意圖

#### Scenario: 寄送途中中斷後回看舊版

- **WHEN** 郵件寄送功能開關啟用且已登入管理者選擇舊版寄送，郵件可能已獲 SMTP 接受但應用在保存確認前中斷，之後重新開啟該版
- **THEN** 可查看同一次意圖及其結果不明狀態；重開或重試查詢不會自動再寄。管理者再次明確寄送才建立另一個意圖，內容仍為所選版本。

#### Scenario: 預設關閉郵件寄送時全部寄送與查詢端點確定性回傳 403

- **WHEN** 服務採預設關閉郵件寄送設定，已登入或未登入呼叫方呼叫 `POST /api/reports/{reportId}/deliveries`、`GET /api/reports/{reportId}/deliveries` 或 `GET /api/deliveries/{deliveryId}`
- **THEN** 服務不啟動背景寄送執行緒，且三個端點一律確定性回傳 `403 Forbidden`（`FEATURE_DISABLED`）、不寫入寄送紀錄，網頁報告與列印／另存 PDF 維持正常可用。

#### Scenario: 未登入訪客發起寄送遭拒

- **WHEN** 郵件寄送功能開關啟用時，未登入訪客嘗試對暫存報告呼叫郵件寄送端點
- **THEN** 服務確定性拒絕該請求（`401 Unauthorized`，`AUTH_REQUIRED`）且不寫入任何寄送紀錄，不影響訪客檢視網頁報告與列印／另存 PDF。

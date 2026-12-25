# Spec Delta

## MODIFIED Requirements

### Requirement: API-REQ-005 將選定版本寄往本次指定信箱（已核准）

服務 SHALL 透過功能開關控管郵件寄送能力，第一版對外上線預設關閉。當郵件寄送開關關閉時，發起寄送端點 MUST 回傳 `503 Service Unavailable`（`FEATURE_DISABLED`）且不建立寄送紀錄，並於公開狀態資訊標示郵件功能未開放。當開關啟用且已登入使用者選定所屬工作空間報告並發起寄送時，服務 SHALL 製作表格式內文並保存可查詢的寄送結果；未登入訪客發起寄送仍 MUST 拒絕。

#### Scenario: API-AC-005 歷史版本是這封信的來源

- **WHEN** 郵件寄送功能開關啟用且已登入帳號同月已有甲、乙兩版，管理者開啟甲版，指定收件者並寄送
- **THEN** 內文表格與甲版網頁引用相同報告，寄送記錄可查得該版本、收件人及處理結果
- **AND** 單純檢視或列印任一版本均不建立寄送意圖

#### Scenario: 寄送途中中斷後回看舊版

- **WHEN** 郵件寄送功能開關啟用且已登入管理者選擇舊版寄送，郵件可能已獲 SMTP 接受但應用在保存確認前中斷，之後重新開啟該版
- **THEN** 可查看同一次意圖及其結果不明狀態；重開或重試查詢不會自動再寄。管理者再次明確寄送才建立另一個意圖，內容仍為所選版本。

#### Scenario: 預設關閉郵件寄送時拒絕發起寄送

- **WHEN** 服務採預設關閉郵件寄送設定，已登入使用者呼叫 `POST /api/reports/{reportId}/deliveries`
- **THEN** 服務回傳 `503 Service Unavailable`（`FEATURE_DISABLED`）且不寫入任何寄送紀錄，網頁報告與列印／另存 PDF 維持正常可用。

#### Scenario: 未登入訪客發起寄送遭拒

- **WHEN** 未登入訪客嘗試對暫存報告呼叫郵件寄送端點
- **THEN** 服務拒絕該請求（401 Unauthorized、403 Forbidden 或 503 FEATURE_DISABLED）且不寫入任何寄送紀錄，不影響訪客檢視網頁報告與列印／另存 PDF。

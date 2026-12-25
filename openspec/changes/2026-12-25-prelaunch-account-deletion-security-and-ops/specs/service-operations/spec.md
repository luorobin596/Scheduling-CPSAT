# Spec Delta

## Purpose

定義網站上線必備的安全防護與維運基礎能力，包含全站安全標頭與內容安全政策、寫入請求同源保護、受信任代理標頭、服務健康探針、去識別結構化日誌、前端容錯邊界與持續整合依賴安全稽核。

## ADDED Requirements

### Requirement: OPS-REQ-001 全站安全標頭與內容安全政策

系統 SHALL 於所有 HTTP 回應加上基本安全標頭（`X-Content-Type-Options: nosniff`、`X-Frame-Options: DENY`、`Referrer-Policy: strict-origin-when-cross-origin`、`Permissions-Policy`），並於 HTTPS 環境加上 `Strict-Transport-Security`。主站網頁回應 SHALL 套用同源優先之 `Content-Security-Policy`；凍結網頁報告端點 SHALL 維持其既有的嚴格雜湊 CSP。

#### Scenario: 主站頁面與 API 回應攜帶完整安全標頭

- **WHEN** 瀏覽器請求網站首頁或任意 `/api/*` 端點
- **THEN** 回應標頭包含 `X-Content-Type-Options: nosniff`、`X-Frame-Options: DENY`、`Referrer-Policy: strict-origin-when-cross-origin` 與主站 CSP，且在 HTTPS（或受信任代理轉送 `X-Forwarded-Proto: https`）下附加 `Strict-Transport-Security`。

#### Scenario: 凍結報告保留專屬嚴格 CSP

- **WHEN** 使用者開啟 `/api/reports/{reportId}` 取得凍結網頁報告
- **THEN** 回應保留既有含列印腳本 SHA-256 雜湊之報告專屬 CSP，不被主站共用標頭覆寫降低強度。

### Requirement: OPS-REQ-002 狀態變更端點同源驗證與受信任代理標頭

系統 SHALL 對所有改變狀態之 HTTP API（`POST`、`PUT`、`PATCH`、`DELETE`）檢查 `Origin` 或 `Referer` 標頭，拒絕來自非允許來源的跨站請求；並 SHALL 僅在設定受信任代理清單時信任 `X-Forwarded-Proto` 與 `X-Forwarded-Host` 標頭以正確組裝對外協定與主機。

#### Scenario: 跨站寫入請求遭同源防護拒絕

- **WHEN** 第三方網站對已登入狀態下的 `PUT /api/clinic-settings` 或 `DELETE /api/auth/account` 發起帶有非白名單 `Origin: https://evil.example` 的請求
- **THEN** 系統拒絕該請求並回傳 `403 Forbidden`（錯誤碼 `ORIGIN_FORBIDDEN`），不執行任何狀態變更。

#### Scenario: 受信任反向代理轉送 HTTPS 協定

- **WHEN** 服務設定受信任代理且收到來自代理之 `X-Forwarded-Proto: https` 與 `X-Forwarded-Host: schedule.example.com`
- **THEN** 系統據此判定連線為 HTTPS、設定安全標頭與同源來源比對，不因容器內為 HTTP 而誤拒同源請求或降級安全屬性。

### Requirement: OPS-REQ-003 服務存活與就緒健康探針

系統 SHALL 提供無須登入之 `GET /healthz`（存活探針）與 `GET /readyz`（就緒探針）端點，供部署平台與反向代理檢查程序存活、資料庫連線與背景排班協調器狀態。

#### Scenario: 正常運行時健康與就緒探針皆回傳成功

- **WHEN** 資料庫可正常讀寫且背景排班執行器處於運作狀態，平台呼叫 `GET /healthz` 與 `GET /readyz`
- **THEN** 兩者皆回傳 `200 OK` 與 JSON 狀態摘要，且不需任何工作階段 Cookie 或訪客識別。

#### Scenario: 資料庫或排班執行器異常時就緒探針回傳未就緒

- **WHEN** 資料庫連線失敗或背景排班執行器尚未啟動／已停止，平台呼叫 `GET /readyz`
- **THEN** 端點回傳 `503 Service Unavailable` 並指出未就緒子系統，協助平台暫停導入流量或自動重啟。

### Requirement: OPS-REQ-004 去識別結構化請求日誌與前端容錯邊界

後端 SHALL 為每個 HTTP 請求輸出結構化 JSON 日誌（包含 `request_id`、`method`、`path`、`status`、`latency_ms`、`auth_mode` 與工作空間識別），且 MUST NOT 記錄 Cookie、OAuth 權杖、員工姓名或排休明細。前端應用程式根節點 SHALL 包裹容錯邊界，捕捉未預期渲染例外並呈現可復原之中文錯誤畫面。

#### Scenario: 請求日誌包含追蹤欄位且不外洩敏感資料

- **WHEN** 已登入或訪客使用者呼叫設定儲存、登入或排班端點
- **THEN** 伺服器產出含 `request_id` 與處理耗時的結構化日誌，並於回應標頭回傳 `X-Request-Id`；日誌內容不含工作階段 Cookie、授權碼、員工姓名或個人排休日期。

#### Scenario: 前端發生未預期渲染錯誤顯示友善復原頁

- **WHEN** 前端元件樹在執行期拋出未捕捉例外
- **THEN** 畫面不呈現全白當機頁，改由容錯邊界顯示中文錯誤說明與「重新整理頁面」復原操作按鈕。

### Requirement: OPS-REQ-005 持續整合套件依賴安全稽核

專案 CI 流程 SHALL 自動對前端與後端鎖定依賴執行安全漏洞稽核（涵蓋 `High` 與 `Critical` 嚴重度）並啟用定期依賴安全檢查，於合併至主分支前及早揭露高風險套件漏洞。

#### Scenario: Pull Request 與排程自動執行前後端漏洞掃描

- **WHEN** 開發者發起對 `main` 的 Pull Request 或到達每週排程時間
- **THEN** CI 工作流程自動執行前端與後端套件安全稽核，高風險漏洞將使稽核步驟失敗以阻擋不安全依賴直接合入。

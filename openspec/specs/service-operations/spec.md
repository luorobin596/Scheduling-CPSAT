# service-operations Specification

## Purpose

定義後端上線必備的安全防護與維運基礎能力，包含全站安全標頭與報告內容安全政策補全、Fail-Closed 寫入同源保護與受信任代理信任鏈、零喚醒休眠資料庫之服務健康探針、去識別結構化日誌與可選錯誤追蹤，以及持續整合套件依賴安全稽核。

## Requirements

### Requirement: OPS-REQ-001 全站安全標頭、內容安全政策與靜態長快取

系統 SHALL 於所有 HTTP 回應加上基本安全標頭（`X-Content-Type-Options: nosniff`、`X-Frame-Options: DENY`、`Referrer-Policy: strict-origin-when-cross-origin`、`Permissions-Policy`），並於 HTTPS 環境加上 `Strict-Transport-Security`。主站網頁回應 SHALL 套用同源優先之 `Content-Security-Policy` 並對含雜湊檔名之靜態資產設定長快取標頭；凍結網頁報告端點 SHALL 維持其專屬 CSP 並補齊 `frame-ancestors 'none'`、`base-uri 'none'` 與 `form-action 'none'`。

#### Scenario: 主站頁面、靜態資產與 API 回應攜帶完整安全標頭

- **WHEN** 瀏覽器請求網站首頁、`/assets/*` 靜態資產或任意 `/api/*` 端點
- **THEN** 回應標頭包含 `X-Content-Type-Options: nosniff`、`X-Frame-Options: DENY`、`Referrer-Policy: strict-origin-when-cross-origin` 與主站 CSP，靜態資產附帶 `Cache-Control: public, max-age=31536000, immutable`，且在 HTTPS（或受信任代理轉送 `X-Forwarded-Proto: https`）下附加 `Strict-Transport-Security`。

#### Scenario: 凍結報告保留專屬嚴格 CSP 並防範框嵌與表單劫持

- **WHEN** 使用者開啟 `/api/reports/{reportId}` 取得凍結網頁報告
- **THEN** 回應保留報告專屬 CSP（包含 `frame-ancestors 'none'`、`base-uri 'none'`、`form-action 'none'`），不被主站共用標頭覆寫降低強度。

### Requirement: OPS-REQ-002 狀態變更端點 Fail-Closed 同源驗證與受信任代理鏈

系統 SHALL 對帶有工作階段 Cookie 之所有改變狀態 HTTP API（`POST`、`PUT`、`PATCH`、`DELETE`）實施 Fail-Closed 同源檢查：拒絕 `Origin: null`、`Sec-Fetch-Site` 非 `same-origin`、以及缺乏有效同源 `Origin`／`Referer` 之請求並回傳 `403 ORIGIN_FORBIDDEN`。受信任反向代理標頭解析 SHALL 僅信任明確設定之 CIDR 清單（正式環境禁止通配符 `*`），由 `X-Forwarded-For` 右向左剝除受信任代理取得真實客戶端 IP，且對外重導與 OAuth 回呼使用靜態設定之公開來源，不信任動態 `X-Forwarded-Host`。

#### Scenario: 跨站或無來源標頭之帶 Cookie 寫入請求遭 Fail-Closed 拒絕

- **WHEN** 請求攜帶已登入工作階段 Cookie 呼叫 `PUT /api/clinic-settings` 或 `DELETE /api/auth/account`，但帶有 `Origin: https://evil.example`、`Origin: null`、`Sec-Fetch-Site: cross-site` 或缺少 `Origin`/`Referer`
- **THEN** 系統一律拒絕該請求並回傳 `403 Forbidden`（`ORIGIN_FORBIDDEN`），不執行任何狀態變更。

#### Scenario: 受信任反向代理以 CIDR 驗證並右向左解析真實客戶端 IP

- **WHEN** 服務設定明確 CIDR 受信任代理清單，收到來自該代理之 `X-Forwarded-Proto: https` 與 `X-Forwarded-For: 203.0.113.9, 198.51.100.2, 10.0.0.5`（其中 `10.0.0.5` 為受信任代理）
- **THEN** 系統判定連線為 HTTPS，並右向左剝除受信任代理取得 `198.51.100.2`（而非可由攻擊者偽造的最左項目）；未設定 `SCHEDULING_TRUST_CF_HEADER=1` 時忽略 `CF-Connecting-IP`，且禁止將受信任代理清單設為 `*`。

### Requirement: OPS-REQ-003 零喚醒休眠資料庫之服務存活與就緒探針

系統 SHALL 提供無須登入之 `GET /healthz`（Liveness，零資料庫查詢，供容器與外部監控定時探活）與 `GET /readyz`（Readiness，預設僅檢查背景執行器存活不打資料庫，僅於發布冒煙或帶 `?deep=1` 主動檢核時執行資料庫連線驗證），避免高頻探針持續喚醒自動休眠之託管資料庫。

#### Scenario: 定時存活探針不觸發資料庫查詢

- **WHEN** 容器平台或外部監控每 5 分鐘呼叫 `GET /healthz`（或預設不帶參數之 `GET /readyz`）
- **THEN** 服務不執行任何資料庫查詢，正常時回傳 `200 OK` 與狀態摘要，不消耗休眠資料庫之運算額度。

#### Scenario: 發布冒煙以深度就緒探針驗證資料庫與排班執行器

- **WHEN** 發布腳本呼叫 `GET /readyz?deep=1`
- **THEN** 資料庫可連線且背景排班執行器運作中時回傳 `200 OK`；任一子系統異常時回傳 `503 Service Unavailable` 並指明異常項目。

### Requirement: OPS-REQ-004 去識別結構化請求日誌與脫敏錯誤追蹤

後端 SHALL 為每個 HTTP 請求輸出單行結構化 JSON 日誌，包含經嚴格白名單驗證之 `request_id`（`^[A-Za-z0-9._-]{1,64}$`，不符時改由系統產生）、`method`、路由樣板（`route`，不含 query string）、`status`、`latency_ms`、`auth_mode` 與工作空間識別，且 MUST NOT 記錄 query string、Cookie、OAuth 權杖、員工姓名或排休明細。可選錯誤追蹤整合啟用時 MUST 關閉 PII 與區域變數上報並經脫敏過濾。

#### Scenario: 請求日誌僅記路由樣板且過濾非法請求編號與敏感欄位

- **WHEN** 呼叫方以合法或含換行／非法字元之 `X-Request-Id` 呼叫含 query string 之 `/api/auth/google/callback?code=secret&state=xyz` 或排班端點
- **THEN** 合法 `X-Request-Id` 予以沿用、非法值則替換為系統 UUID 並回傳於 `X-Request-Id` 標頭；日誌僅記錄路由樣板不含 `code`/`state`/Cookie/員工姓名/排休明細。

### Requirement: OPS-REQ-005 持續整合套件依賴安全稽核

專案 CI 流程 SHALL 於 Pull Request 自動對前端正式依賴（`--omit=dev`）與後端鎖定正式依賴（不含開發依賴）執行 `High`／`Critical` 安全漏洞阻擋掃描，並另設每週獨立排程工作流程執行含開發依賴之全量稽核與定期依賴更新檢查。

#### Scenario: Pull Request 與每週排程分別執行正式依賴阻擋與全量掃描

- **WHEN** 開發者發起對 `main` 的 Pull Request，或到達每週安全掃描排程
- **THEN** PR 流程以正式依賴清單驗證無 `High`/`Critical` 漏洞始可通過，每週獨立排程則執行含開發依賴之全量掃描並產出稽核結果。

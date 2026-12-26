# user-auth Specification

## Purpose

提供 Google OAuth 2.0 帳號登入與登出、伺服器端工作階段與單一診所工作空間歸屬隔離，以及未登入訪客之分頁級記憶體暫存工作階段與關頁清除機制。

## Requirements

### Requirement: AUTH-REQ-001 Google OAuth 2.0 登入與登出

系統 SHALL 支援使用 Google 帳號透過 OAuth 2.0 Authorization Code 與 PKCE 流程登入，並將短期 OAuth 交易狀態（`state`、`code_verifier`、`return_to`）以簽章加密之 `HttpOnly; SameSite=Lax`（HTTPS 下加 `Secure`）瀏覽器 Cookie 綁定發起者瀏覽器，防範 Login CSRF 並避免伺服器記憶體狀態遭灌水。登入成功後 SHALL 建立工作階段 Cookie；登出時 SHALL 立即撤銷伺服器端工作階段並以相符安全屬性清除 Cookie。

#### Scenario: 使用 Google 帳號完成登入

- **WHEN** 使用者發起 Google 登入並於同一瀏覽器通過 Google 授權回呼，URL `state` 與短期簽章加密 Cookie 內之 `state` 及 PKCE 驗證均通過
- **THEN** 系統立即清除短期 OAuth Cookie，建立或取得該 Google 帳號唯一對應的診所工作空間與伺服器端工作階段，設定 `HttpOnly` Cookie 並導回排班設定頁，且使用者查詢登入狀態可取得已登入資訊與帳號識別。

#### Scenario: 拒絕偽造或過期的 OAuth 回呼

- **WHEN** OAuth 回呼遺失 `state`、遺失對應短期交易 Cookie、URL `state` 與 Cookie `state` 不符（含跨瀏覽器 Login CSRF）、交易已過期、授權碼無效或遭重放
- **THEN** 系統拒絕建立工作階段與 Cookie，清除殘留交易 Cookie 並回傳驗證失敗訊息或導回未登入狀態，不寫入使用者資料。

#### Scenario: 登出立即撤銷工作階段

- **WHEN** 已登入使用者點擊登出或呼叫登出端點
- **THEN** 伺服器端工作階段立即失效並以完整 `HttpOnly; SameSite=Lax`（HTTPS 含 `Secure`）屬性清除 Cookie；後續以舊 Cookie 存取已登入資料端點回傳未授權，前端切回未登入訪客狀態。

### Requirement: AUTH-REQ-002 帳號與診所工作空間 1:1 隔離

系統 SHALL 為每位首次登入的 Google 帳號建立唯一一個 `ACCOUNT` 類型診所工作空間，且所有資料庫讀取、覆寫與排班版本查詢 MUST 僅限目前有效工作階段所屬之工作空間。

#### Scenario: 跨帳號存取遭隔離拒絕

- **WHEN** 帳號甲與帳號乙分別擁有各自的診所設定、當月排休與排班版本，帳號乙嘗試以帳號甲的 `runId`、`reportId` 或 `deliveryId` 存取資料
- **THEN** 系統拒絕存取（回傳 404 Not Found），不洩漏帳號甲之任何設定、排休、班表或報告。

#### Scenario: 同一帳號跨裝置再次登入還原工作空間

- **WHEN** 帳號甲登出後重新以同一 Google 帳號登入
- **THEN** 系統依 Google 穩定帳號識別（`sub`）對應回同一個診所工作空間，完整讀回先前保存的診所設定、各月排休與歷史排班版本。

### Requirement: AUTH-REQ-003 未登入訪客分頁暫存工作階段與關頁清除

系統 SHALL 在未登入狀態下以瀏覽器分頁專屬之暫存工作階段識別提供排班與檢視功能，且 MUST NOT 將訪客之診所設定、當月排休、排班版本或報告寫入持久化資料庫。關閉該瀏覽器分頁後，訪客工作階段資料 SHALL 立即清除並於閒置逾時後自動回收。

#### Scenario: 訪客同分頁內完成排班並檢視報告

- **WHEN** 未登入訪客於單一瀏覽器分頁填寫設定與排休、發起排班並切換檢視月班表與網頁報告
- **THEN** 系統以該分頁暫存工作階段在伺服器記憶體內完成求解與報告產生，訪客可檢視完整班表與報告並列印／另存 PDF，且資料庫不新增任何該訪客的設定、排休、工作或報告紀錄。

#### Scenario: 訪客關閉網頁後重新開啟無法還原

- **WHEN** 訪客完成排班並檢視班表與報告後關閉瀏覽器分頁，再重新開啟網站
- **THEN** 先前的診所設定、當月排休、暫存排班版本與報告全部清除，無法由前端或重新連線還原；不同訪客分頁之間亦無法以 `runId` 或 `reportId` 互相存取。

### Requirement: AUTH-REQ-004 帳號與工作空間資料永久刪除

系統 SHALL 提供已登入使用者永久刪除自己帳號與所屬診所工作空間全部資料之能力（`DELETE /api/auth/account`）。刪除時 SHALL 於單一資料庫交易內先鎖定驗證該帳號之 `ACCOUNT` 工作空間、立即刪除所有 `auth_sessions` 阻斷並發寫入、查出活躍求解工作後依子至父硬刪全部 13 張關聯表紀錄；交易提交後立即中止執行中之求解子行程、取消待寄佇列並清除 Cookie。

#### Scenario: 已登入使用者刪除帳號徹底清除所有資料並中止進行中求解

- **WHEN** 已登入帳號甲在已保存診所設定、多個月份排休、多個歷史排班版本且尚有一筆進行中求解時，呼叫帳號刪除端點
- **THEN** 系統於單一交易立即撤銷帳號甲所有工作階段並徹底刪除其使用者、工作空間、診所設定、各月排休、排班工作、結果與報告，提交後立即中止進行中求解子行程並清除 Cookie；帳號乙與 `LOCAL` 工作空間資料完全不受影響。

#### Scenario: 刪除帳號後舊工作階段失效且重新登入為全新空白帳號

- **WHEN** 帳號甲刪除帳號後，先嘗試以舊 Cookie 存取已登入 API，再重新使用同一 Google 帳號登入
- **THEN** 舊 Cookie 立即遭拒（`401 Unauthorized`）；重新登入後系統建立全新的空白工作空間，讀不到先前已刪除的診所設定、排休或任何歷史班表。

#### Scenario: 未登入狀態呼叫刪除帳號遭拒

- **WHEN** 未登入訪客直接呼叫 `DELETE /api/auth/account`
- **THEN** 系統回傳 `401 Unauthorized`（`AUTH_REQUIRED`），不修改任何既有帳號資料。

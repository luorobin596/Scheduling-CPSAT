# Spec Delta

## MODIFIED Requirements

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

## ADDED Requirements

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

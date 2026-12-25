# Spec Delta

## ADDED Requirements

### Requirement: UI-REQ-027 設定頁限流忙線回饋、訪客降載公告與轉登入草稿承接

設定頁 SHALL 完整處理排班發起時之 `429 RATE_LIMITED`、`503 SERVICE_BUSY`、`503 GUEST_SCHEDULING_DISABLED` 與 `413 CONTENT_TOO_LARGE` 回應，顯示友善中文警示（附建議稍候秒數）且完整保留已填寫草稿；當 `features.guestSchedulingEnabled` 為 `false` 時，未登入模式 SHALL 於設定頁頂部提早顯示暫停訪客排班公告。未登入訪客於填寫設定草稿後登入全新空白帳號時，設定頁 SHALL 自動承接同分頁 `sessionStorage` 草稿至編輯區並提示保存。

#### Scenario: 遭遇限流、忙線或訪客降載時顯示中文提示並保留草稿

- **WHEN** 使用者在設定頁填寫設定並點擊「開始排班」，後端回傳 `429 RATE_LIMITED`、`503 SERVICE_BUSY`（附 `Retry-After: 30`）或 `413 CONTENT_TOO_LARGE`；或系統關閉訪客排班時未登入訪客開啟 `/settings`
- **THEN** 設定頁顯示對應中文提示與建議稍候時間、保留所有已填欄位不遺失；系統關閉訪客排班時未登入設定頁於頂部提早顯示公告橫幅並引導登入。

#### Scenario: 訪客填妥草稿後首次登入空白帳號自動承接草稿

- **WHEN** 未登入訪客在設定頁填妥診所設定與排休（存於同分頁 `sessionStorage`），隨後點擊登入並完成首次 Google 帳號註冊（資料庫尚無診所設定）導回 `/settings`
- **THEN** 設定頁自動帶入該份 `sessionStorage` 草稿並顯示已承接提示，使用者可直接按「完成編輯」或「開始排班」保存至帳號，不須全部重填。

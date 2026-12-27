# Spec Delta

## ADDED Requirements

### Requirement: UI-REQ-028 資料庫配額超限回饋、訪客 Turnstile 驗證與同步結果分頁暫存

設定頁 SHALL 維持精簡介面，平時不常駐顯示帳號剩餘額度計數；於收到 `429 QUOTA_EXCEEDED`、`503 SYSTEM_DAILY_QUOTA_REACHED` 或 `403 TURNSTILE_VERIFICATION_FAILED` 時，MUST 顯示清楚中文警示並完整保留已填寫草稿。當 `/api/auth/me` 提供 `features.turnstileSiteKey` 時，未登入設定頁 SHALL 呈現 Cloudflare Turnstile 驗證元件；於同步訪客模式收到 `{runView, reportHtml}` 後 SHALL 存入瀏覽器分頁 `sessionStorage` 供班表頁檢視與 `blob:` 列印，關閉分頁或登出時清除。

#### Scenario: 觸發診所配額或全站每日熔斷時顯示中文警示並保留草稿

- **WHEN** 使用者於設定頁點擊「開始排班」，後端回傳 `429 QUOTA_EXCEEDED`、`503 SYSTEM_DAILY_QUOTA_REACHED` 或 `403 TURNSTILE_VERIFICATION_FAILED`
- **THEN** 畫面顯示對應中文警示說明（含配額重置或重新驗證指引），所有已填診所設定與排休欄位完整保留不遺失，且平時正常載入頁面不顯示常駐額度計數條。

#### Scenario: 雲端同步訪客完成 Turnstile 驗證後直接於分頁暫存檢視與列印班表

- **WHEN** 未登入訪客在啟用同步訪客與 Turnstile 之設定頁完成人機驗證並點擊「開始排班」，收到 `200 OK` 同步結果 `{runView, reportHtml}`
- **THEN** 前端將該次班表與報告 HTML 存入當前分頁 `sessionStorage`（不依賴伺服器記憶體）並導向班表頁，訪客可立即檢視完整班表與透過 `blob:` 列印 PDF；關閉分頁重新開啟或登出後該紀錄已清空。

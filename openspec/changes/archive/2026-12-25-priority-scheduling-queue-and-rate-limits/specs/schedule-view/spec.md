# Spec Delta

## ADDED Requirements

### Requirement: UI-REQ-025 排班進度頁忙線動態動畫、輪詢退避與訪客轉登入導向

排班進度頁（`/runs/{runId}`）於工作處於 `QUEUED` 時 SHALL 顯示「伺服器忙線等待中」動態 `...` 動畫（遵守 `prefers-reduced-motion`）與前方尚有 `queueAhead`（0-indexed）筆待排程；未登入訪客排隊時 SHALL 加註「已登入診所優先，順位可能調整」。進度與報告輪詢 SHALL 採節制頻率（`QUEUED: 2000ms`、`RUNNING: 1200ms`、報告 `1500ms`）並於遭遇 `429`/`503` 時依 `Retry-After` 退避；於 `/runs/*` 點擊「使用 Google 帳號登入」時 SHALL 固定導回 `/settings` 而非無法讀取之原訪客進度頁。

#### Scenario: 訪客排隊中顯示動態動畫與 0-indexed 前方筆數並遇 429 退避

- **WHEN** 未登入訪客進入 `/runs/{runId}`，後端回傳 `jobState = "QUEUED"`、`queueAhead = 2`、`queueTier = "GUEST"`，且下一次輪詢收到 `429`（`Retry-After: 5`）
- **THEN** 畫面顯示動態 `...` 等待動畫、前方尚有 2 筆與「已登入診所優先，順位可能調整」提示；收到 `429` 後至少等待 5 秒再重試輪詢，進入 `RUNNING` 後自動切換為計算中狀態。

#### Scenario: 訪客於排班進度頁點擊登入改導回設定頁

- **WHEN** 未登入訪客停留於 `/runs/{guestRunId}` 並點擊頁首「使用 Google 帳號登入」完成授權
- **THEN** 登入回呼導向 `/settings` 而非 `/runs/{guestRunId}`，避免登入後出現 404 錯誤頁。

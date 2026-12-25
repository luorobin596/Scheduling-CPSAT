# Spec Delta

## ADDED Requirements

### Requirement: UI-REQ-025 忙線等待動態動畫、預計等待時間與限流提示

排班進度頁（`/runs/{runId}`）在工作處於 `QUEUED` 且伺服器忙線排隊時，SHALL 顯示清晰的等待中動態動畫（例如 `...` 跳動或進度動態效果，且尊重 `prefers-reduced-motion`）、前方排隊筆數與預計等待時間；未登入訪客排隊時 SHALL 額外提示登入 Google 帳號可享優先運算。設定頁發起排班遇 `429 RATE_LIMITED` 或 `503 SERVICE_BUSY` 時，SHALL 顯示含建議稍候秒數之中文提示且保留草稿不遺失。

#### Scenario: 訪客排隊中顯示動態等待動畫與預計等待時間

- **WHEN** 未登入訪客發起排班後進入 `/runs/{runId}`，且後端回傳 `jobState = "QUEUED"`、`queuePosition = 2`、`estimatedWaitSeconds = 45`、`queueTier = "GUEST"`
- **THEN** 畫面顯示「伺服器忙線等待中」搭配動態 `...` 等待動畫、前方排隊 2 筆、預計等待約 45 秒，以及登入 Google 帳號可享優先排程的提示；進入 `RUNNING` 後自動切換為計算中進度顯示。

#### Scenario: 遭遇速率限制或伺服器滿載時顯示中文回饋並保留草稿

- **WHEN** 使用者在設定頁點擊「開始排班」時後端回傳 `429` 或 `503`（附 `Retry-After: 30`）
- **THEN** 設定頁顯示友善中文警示並告知約 30 秒後再試，頁面已填寫之設定與排休草稿完整保留，不跳轉空白頁。

# Tasks

## 1. 多槽位登入優先調度與預估等待時間（`API-REQ-016`）

- [ ] 1.1 擴充 `src/scheduling/runner.py` 支援 `SCHEDULING_SOLVER_SLOTS`（`W` 槽並行子行程）、已登入嚴格優先認領與 `W ≥ 2` 時恆保留至少 1 槽給登入者之訪客上限（`guest_cap`），並追蹤最近 20 筆移動平均求解耗時與執行中槽位預估剩餘時間以計算 `queuePosition`、`estimatedWaitSeconds`、`queueTier`；於 `tests/test_priority_queue_and_rate_limit.py` 新增單元測試驗證登入優先、保留槽位與等待估算（`uv run pytest tests/test_priority_queue_and_rate_limit.py -k priority`）。
- [ ] 1.2 於 `src/scheduling/repository.py`、`src/scheduling/ephemeral.py` 與 `src/scheduling/api.py` 補上佇列深度查詢與上限保護（登入上限 50／訪客上限 20，超限回 `503 SERVICE_BUSY` + `Retry-After`）、`GUEST_SCHEDULING_ENABLED` 緊急降載開關，以及於 `GET /api/runs/{runId}` 輸出 `queuePosition`、`estimatedWaitSeconds`、`queueTier`；新增 API 測試驗證滿載回 `503`、關閉訪客開關不影響已登入排班與 `QUEUED` 回應欄位（`uv run pytest tests/test_priority_queue_and_rate_limit.py -k queue_api`）。

## 2. 分層速率限制與資源封頂保護（`API-REQ-017`）

- [ ] 2.1 新增 `src/scheduling/rate_limit.py` 實作 `RateLimiter` Protocol 與執行緒安全之 `InMemorySlidingWindowRateLimiter`（預留未來 6.5 抽換 Redis），於 `src/scheduling/api.py` 整合已登入排班（依 `user_id`）、訪客排班（依受信任代理後之來源 IP ＋同 IP 同時 1 筆活躍）、OAuth（依來源 IP）與一般 API 滑動視窗限流（回傳 `429 RATE_LIMITED` + `Retry-After`，門檻支援環境變數覆寫），並加入 512 KB 請求體上限（`413`）與登入／訪客 `budgetMs` 伺服器強制封頂；於 `tests/test_priority_queue_and_rate_limit.py` 驗證更換 `X-Guest-Session-Id` 仍受 IP 限流、跨帳號互不影響、`413` 與 `budgetMs` 封頂（`uv run pytest tests/test_priority_queue_and_rate_limit.py`）。

## 3. 前端忙線等待動態動畫與限流中文回饋（`UI-REQ-025`）

- [ ] 3.1 更新 `web/src/runs.ts`、`web/src/RunStatus.tsx`、`web/src/Settings.tsx` 與 `web/src/style.css`：於 `QUEUED` 排隊狀態顯示動態 `...` 等待動畫（支援 `prefers-reduced-motion`）、前方排隊筆數、預計等待秒數／分秒格式與訪客登入優先提示；於設定頁發起排班遭遇 `429` 或 `503` 時顯示含建議稍候秒數之中文警示且保留原草稿不跳轉（`npm --prefix web run build`）。
- [ ] 3.2 新增 Playwright 瀏覽器測試覆蓋訪客排隊忙線動畫與預計等待時間呈現、轉入 `RUNNING` 後自動切換、以及 `429`/`503` 保留草稿與中文回饋（`npm --prefix web run build && uv run pytest tests/browser/test_browser_auth_and_split_storage.py tests/browser/test_execute_saved_month.py -q`）。

## 4. 文件同步與全套回歸

- [ ] 4.1 同步更新 `ARCHITECTURE.md` 與 `DESIGN.md`（新增多槽位登入優先調度、排隊等待預估與分層限流環境變數說明），執行完整建置與非 fuzz 測試套件驗證零回歸（`npm --prefix web run build && uv run pytest -m "not staffing_certified and not staffing_fuzz" -q`）。

## Workflow follow-up

- 待全部任務完成、測試通過並經使用者確認後，歸檔 `2026-12-25-priority-scheduling-queue-and-rate-limits` 並同步主規格，開立 PR 合併回 `main`。

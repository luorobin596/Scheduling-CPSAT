# Proposal

## Why

網站對外公開後（初期 5～20 間診所並同時開放未登入訪客體驗），OR-Tools CP-SAT 求解屬於高 CPU 運算；目前 [`RunExecutor`](../../../src/scheduling/runner.py) 僅採單槽執行、無未登入訪客的保留槽位保護，也缺乏來源 IP／帳號級速率限制與請求大小／求解時間上限。一旦多名訪客同時觸發排班或遭惡意來源頻繁洗單，將導致已登入診所排班卡頓，且前端在排隊期間無法向使用者清楚回報忙線等待狀態與預計等待時間。

## What Changes

- **登入優先資源池與訪客剩餘資源調度**：
  - 擴充 [`RunExecutor`](../../../src/scheduling/runner.py) 支援可配置之並行 CP-SAT 求解槽位數 `W`（環境變數 `SCHEDULING_SOLVER_SLOTS`，5～20 間初期 2 vCPU 預設 1 槽或 4 vCPU 開 2–3 槽）。
  - **已登入帳號嚴格優先**：可使用全部 `W` 個求解槽位；未登入訪客僅於「已登入佇列為空」且「同時執行中之訪客數 ≤ max(1, W - 1)（`W ≥ 2` 時恆保留至少 1 槽給隨時進來的登入者）」時認領。
  - 設定佇列上限（例如登入佇列上限 50 筆、訪客佇列上限 20 筆），超出時回傳 `503 SERVICE_BUSY` 並附 `Retry-After`；新增緊急降載開關 `GUEST_SCHEDULING_ENABLED`（預設 `1`，切 `0` 可一鍵暫停未登入訪客排班以保住已登入診所）。
- **忙線等待進度與預計等待時間（後端＋前端）**：
  - `GET /api/runs/{runId}` 於 `QUEUED` 狀態新增 `queuePosition`（前方排隊數）、`estimatedWaitSeconds`（依近期完成任務移動平均耗時與目前執行中剩餘時間動態推算）與 `queueTier`（`AUTHENTICATED` / `GUEST`）。
  - 前端 [`RunStatus.tsx`](../../../web/src/RunStatus.tsx) 在 `QUEUED` 狀態呈現柔和的動態等待動畫（`...` 動態點點）與「伺服器忙線中，前方尚有 X 筆，預計等待約 Y 秒」；訪客另提示登入 Google 帳號可享優先運算與自動保存。
- **分層速率限制與資源封頂保護**：
  - 新增抽象 `RateLimiter` 介面與單機滑動視窗實作（為後續 6.5 階段切換 Redis 跨副本限流預留介面），覆蓋已登入排班（依 `user_id`）、訪客排班（依來源 IP＋單分頁同時上限）、OAuth 端點（依來源 IP）與一般讀寫 API，超限一律回傳 `429 TOO_MANY_REQUESTS` 與 `Retry-After`（門檻皆可透過環境變數微調）。
  - 新增請求體大小上限（預設 512 KB，超限回 `413`）與強制封頂 `budgetMs`（例如已登入上限 60 秒、訪客上限 30 秒），防止前端傳入異常大數值佔死 Worker。
- **明確不納入本變更**：
  - 帳號刪除、安全標頭、健康探針與 CI 安全掃描由 Change A（`2026-12-25-prelaunch-account-deletion-security-and-ops`）處理。
  - Neon PostgreSQL 遷移、獨立 Worker 容器化與發布回滾手冊由 Change C（`2026-12-25-neon-postgres-and-cloud-container-deployment`）處理。

## Capabilities

### New Capabilities

（無，沿用既有能力邊界。）

### Modified Capabilities

- `scheduling-service`: 新增 `API-REQ-016`（登入優先運算調度、剩餘資源保留、佇列位置／預估等待時間與緊急降載開關）與 `API-REQ-017`（分層速率限制、請求體與求解預算封頂）。
- `schedule-view`: 新增 `UI-REQ-025`（排班進度頁忙線等待動態動畫、預計等待時間顯示，以及 `429`/`503` 限流與忙線友善提示）。

## Impact

- **後端程式**：新增 `src/scheduling/rate_limit.py`；修改 `src/scheduling/runner.py`、`src/scheduling/repository.py`、`src/scheduling/ephemeral.py`、`src/scheduling/api.py`。
- **前端程式**：修改 `web/src/runs.ts`、`web/src/RunStatus.tsx`、`web/src/Settings.tsx`、`web/src/style.css`。
- **測試與文件**：新增 `tests/test_priority_queue_and_rate_limit.py` 與 Playwright 測試驗證排隊動畫／預估等待時間／超限中文提示；同步更新 `ARCHITECTURE.md` 與 `DESIGN.md`。

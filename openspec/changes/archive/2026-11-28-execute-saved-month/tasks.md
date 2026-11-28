# Tasks

## 1. T10 依設定核對缺漏

- [x] 1.1 以前後端共同人工案例驗證未填兩人時顯示完整名單、取消返回補填且不建立 run；確認後按原常態、無額外排休執行。
  - 證據：`tests/test_execute_saved_month.py::test_missing_requests_confirmation_stale_and_idempotent_replay`、`tests/browser/test_execute_saved_month.py::test_missing_requests_cancel_confirm_and_lost_response_replay_in_browser`（兩位未填正職 `王小明`／`林美華` 回 `409 MISSING_REQUESTS_CONFIRMATION_REQUIRED` 與月份／名單；按「返回補填」或 `Escape` 關閉並回焦 `#section-requests`，不建任何 run；確認後以常態可用、無額外個人排休完成真實月求解）。
- [x] 1.2 對過期／不符名單回傳待核對結果，保存當次確認但不改 submissionState；模擬回應遺失及同 key 重送，只取得一個 runId。
  - 證據：`tests/test_execute_saved_month.py::test_missing_requests_confirmation_stale_and_idempotent_replay`（不符／部分名單回 `409` 且不建 run／不消耗 key；確認後保存 `missingRequestsConfirmation`、原設定維持 `NOT_SUBMITTED`；同 payload + 同 `Idempotency-Key` 重送回傳相同 `runId` 且僅有一筆 run；不同 payload 同 key 回 `409 IDEMPOTENCY_CONFLICT`）與 `tests/browser/test_execute_saved_month.py::test_missing_requests_cancel_confirm_and_lost_response_replay_in_browser`（瀏覽器真實攔截已提交後斷線，以相同 `Idempotency-Key` 重試取得同一工作）。

## 2. T18 工作執行與復原

- [x] 2.1 接通 POST 與 GET 工作接口、佇列、條件認領及獨立求解行程，以已保存快照呼叫月求解器；保存證明狀態、停止原因及經驗證的結果。
  - 證據：`src/scheduling/api.py`（`POST /api/runs`、`GET /api/runs`、`GET /api/runs/{runId}`、`HOURS_TARGET` 回 `422 MODE_NOT_AVAILABLE`、`CreateRun` 嚴格型別與 `RunView`）、`src/scheduling/runner.py`（`RunExecutor` 條件認領、獨立驗證發布與錯誤隔離）、`src/scheduling/worker.py`（純 `spawn` 計算子行程）、`src/scheduling/repository.py`（`claim_run`、`claim_next_queued_run`、`update_run_progress`、`recover_runs_on_startup`）；`tests/test_execute_saved_month.py` 9 項全數通過，並以獨立子行程驗證雙向 `D-API-01` 模組隔離（父行程無 `ortools`，`worker.py` 無 `sqlite3`/`fastapi`）。
- [x] 2.2 從瀏覽器發起、查詢、離開後繼續查詢，驗證暫時網路錯誤可重試，終態停止查詢並分別顯示可行、最優、無解或限時未得解。
  - 證據：`web/src/Settings.tsx`、`web/src/RunStatus.tsx`、`web/src/runs.ts`、`web/src/App.tsx`；`npm --prefix web run build`（`tsc --noEmit && vite build` 0 錯誤，2.08s）；`tests/browser` 23/23 全數通過（44.15s），涵蓋發起、輪詢至終態停止、離開回設定頁再由近期工作返回續查、暫時斷線自動重試與 `立即重試` 不清畫面、無效 `runId` 422 立即停輪詢、以及 `OPTIMAL`/`FEASIBLE`/`INFEASIBLE`/`NO_SOLUTION_FOUND`/`INTERRUPTED` 清楚區分呈現。
- [x] 2.3 演練 QUEUED／RUNNING 重啟及工作行程退出，核對重新入列、INTERRUPTED／FAILED 與檢查點尚未發布；以人工合法月份走完整輸入至 RunView，記錄 API-REQ-009／012、UI-REQ-015 與 T18 證據。
  - 證據：`tests/test_execute_saved_month.py::test_restart_recovery_marks_running_interrupted_and_requeues_queued`（重啟後 `RUNNING` 轉 `INTERRUPTED` 並保留 `hasNormalCheckpoint=True`、`hasFinalSolution=False`、`solution=None`；`QUEUED` 自動重排並完成發布）、`test_worker_crash_after_normal_checkpoint_marks_failed_and_keeps_unpublished`（子行程異常退出標 `FAILED`/`WORKER_EXITED` 並保持未發布）、`test_independent_verification_rejects_tampered_worker_snapshot`（竄改正常／最終快照或檢查點不符時獨立驗證拒絕並轉 `FAILED`/`VALIDATION_FAILED`）、`test_elapsed_ms_advances_while_running_and_stage_not_stuck_on_verifying`；並通過 `test_run_versions.py`、`test_report_deliveries.py`、`test_extra_shifts.py`（31/31）與 `test_configuration.py`（6/6）回歸及獨立 `code-reviewer` 覆核。

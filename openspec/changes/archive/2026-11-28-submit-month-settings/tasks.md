# Tasks

## 1. T10–11 月份草稿與後端契約

- [x] 1.1 以瀏覽器覆蓋月休診、部分／全天排休、清除與未提交；對照後端顯示推導班與衝突定位，改正後可保存。
- [x] 1.2 完成週目標與映射的送出及讀回；用 AC=1、其他晚班=2 驗證總晚班=3，確認無法提交固定政策變更或執行時數達標型。

## 2. T04–09 操作回歸與整份提交

- [x] 2.1 在營業、職務、員工與固定週模板操作後一次提交完整設定；重新讀回 configurationId、員工正式編號、草稿內容、原始提交狀態與有效預設。
- [x] 2.2 用同月兩份草稿測儲存競爭、欄位錯誤及同 key 重試，確認失敗可修正、讀回無混版；記錄 UI-REQ-008 情境、瀏覽器回歸與前端建置證據。

## 3.1 驗收證據（T10–11、T04–09 回歸與 UI-REQ-008）

- **月份排休、休診與衝突定位（Task 1.1）**：更新 `web/src/MonthlyRequests.tsx` 與 `web/src/configuration.ts`，標示特殊全院休診「額外給假」、提供每筆與休診重疊日期的直接清除按鈕（解決特殊休診覆蓋既有個人排休之操作鎖死）、補齊部分排休真子集檢核、正職提交狀態總覽、依開始時間排序與人／日／班衝突定位。由 `tests/browser/test_submit_month_settings.py::test_monthly_requests_closure_partial_conflict_fix_and_unsubmitted` 驗收重載後 DOM 與 `GET /api/configuration` 契約一致。
- **週目標、班型映射與模式鎖定（Task 1.2）**：更新 `web/src/ModeSettings.tsx` 與 `inferShiftSlotRoles`（修補微調取消單一 `[B]` 後午班代表被重置的問題、防護 `NaN` 顯示、補齊標題層級與 `<fieldset>` 無障礙語義）。由 `test_weekly_targets_mapping_roundtrip_and_fixed_policy_and_mode_locks` 驗收 AC=1／其他晚班=2 → 總晚班=3、唯讀固定預設，以及直接 API 竄改 `effectivePolicy` 或提交 `HOURS_TARGET` 皆回 `422`（`MODE_NOT_AVAILABLE`）。
- **跨段整份提交、兩份草稿衝突與同 key 重播（Tasks 2.1–2.2 / UI-REQ-008）**：更新 `web/src/Settings.tsx`（以 `reloadToken` 統一 `AbortController` 生命週期、重載失敗不清空畫面、安全解析非標準錯誤回應、去重狀態訊息、`409 IDEMPOTENCY_CONFLICT` 重置請求鍵、`409 CONFIGURATION_CONFLICT` 保留草稿並提供「重新載入最新版」、錯誤摘要聚焦與 `scroll-margin-top`）。由 `test_full_single_submit_across_all_sections_restores_id_numbers_and_policy` 與 `test_two_drafts_conflict_keeps_beta_input_and_same_key_retry_replays` 驗收同月兩份草稿衝突保留乙草稿且不混版，及真實後端 commit 後斷線重試以同 key 重播同一 `configurationId`。
- **建置與測試結果**：
  - 前端建置：`npm --prefix web run build`（`tsc --noEmit && vite build`）→ 零型別錯誤，2.26s 建置完成（`dist/assets/index-BVGea2Z4.js` 265.28 kB / `index-CzE-ObHi.css` 1.75 kB）。
  - 瀏覽器回歸：`.venv/bin/python -m pytest tests/browser -v` → **20 passed in 30.82s**（涵蓋 T05–11 全數瀏覽器測試與 4 項 3.1 新測試）。
  - 後端設定回歸：`.venv/bin/python -m pytest tests/test_configuration.py tests/test_contracts.py tests/test_calendar.py tests/test_rest.py -q` → **40 passed in 1.91s**。
  - OpenSpec 驗證：`openspec validate submit-month-settings --json` → `valid: true`；已完成獨立 `code-reviewer` 五軸與無障礙審查並修補全數 Critical／Required／Optional／Nit 項目。

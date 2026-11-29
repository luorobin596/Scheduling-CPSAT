# Tasks

## 1. 實作與驗收

- [x] 1.1 建立同月兩版人工結果（姓名、顏色、停開或缺額不同），經工作空間限定的列表及詳情 API 驗證可分別取回；跨範圍查詢拒絕。
  - 證據：`src/scheduling/api.py`（`GET /api/runs/{runId}` 回傳不可變 `inputSnapshot` 與已發布 `solution`、`GET /api/runs` 支援 `publishedOnly`、新增 `/schedules` 與 `/schedules/{run_id}` SPA 路由）；`tests/test_browse_version_schedules.py::test_two_versions_restore_historical_snapshots_after_restart_and_reject_cross_workspace` 驗證同月甲／乙兩版（姓名、職務字色、固定職務停開、兼職缺額不同）及失敗丙版可各自精確讀回，且跨工作空間（含偽造 `workspaceId`／`X-Workspace-Id`）一律隔離與回傳 `404 RUN_NOT_FOUND`。
- [x] 1.2 接上月份、版本選取與結果頁，驗證重新啟動後仍可切回舊版，錯誤或無最終結果的工作呈現其狀態。
  - 證據：`web/src/App.tsx`（追蹤 `pathname + search` 同步瀏覽器上下頁與 `/schedules/:runId` 路由）、`web/src/ScheduleView.tsx`（月份選擇、分頁版本列表、跨版切換防舊版閃爍、未發布／失敗工作呈現狀態與檢查點診斷提示）、`web/src/RunStatus.tsx`（已發布工作直連月班表）；`tests/test_browse_version_schedules.py` 驗證重啟後切回甲版仍還原舊姓名與快照；`tests/browser/test_version_schedules.py` 驗證兩版來回切換、重載保留、失敗版本呈現錯誤狀態及瀏覽器上一頁切換月份。
- [x] 1.3 以瀏覽器檢查窄畫面雙向捲動與固定欄頭、同格兩職務字色、全天 OFF／單節「-」、兼職空欄及剩餘名額，並核對當月首尾日。
  - 證據：`web/src/scheduleModel.ts`（預設黑字、僅 `presentation.roleTextColors` 指定職務如小兒套用紅字；依 `comfortPolicy.patternMapping` 推導 `AC` 班型碼；區分個人淺藍、系統預排休／回補淺綠、職務停開淺紅、週日／休診灰底；嚴格過濾當月 `inMonth` 首尾日並另列完整週班型統計）與 `web/src/style.css`（無雙重格線、固定兩列淺藍表頭與左側日期／星期欄、FT／PT 粗分隔線）；`npm --prefix web run build` 0 錯誤（2.24s），`tests/browser` **25/25 全數通過**（50.59s），含 `480x520` 窄畫面捲動到底部右下角之精確像素對齊驗證與獨立 `code-reviewer` 覆核。

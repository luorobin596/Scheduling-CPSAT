# Tasks

## 1. 實作與驗收

- [x] 1.1 以人工月份走完保存、建立工作、獨立驗證、回看與下載，再演練工作中斷、報告失敗、寄送不明及重啟後舊版讀回。
  - **人工回歸案例證據**（`tests/test_accept_local_clinic_flow.py::test_task_1_1_artificial_month_full_flow_and_fault_recovery_drills`，月份 `2026-11`）：
    - 完整走完 `PUT /api/configuration` → `POST /api/runs`（真實子程序 CP-SAT 求解）→ 獨立純 Python `verify_final_snapshot`（0 違規）→ 自動產出 HTML 與真實 CJK PDF → 受控 loopback SMTP 寄送（HTML 表格本文含 `resultId` 且 PDF 附件逐位元組等於下載檔）。
    - 異常演練：worker 於正常快照後異常退出 → `FAILED` 且保留正常快照、未發布最終結果；PDF 渲染失敗 → `htmlState=READY, pdfState=FAILED`，透過 `POST /api/reports/{id}/retry` 從凍結快照重建 `READY` 且不建立新工作；SMTP 於 `DATA` 後斷線 → `UNKNOWN` 且零自動重寄；模擬硬重啟後殘留 `RUNNING` 轉 `INTERRUPTED`、殘留 `SENDING` 轉 `UNKNOWN`、殘留 `QUEUED` 轉 `FAILED`（零自動重寄），已發布歷史版之班表、HTML、PDF 與寄送紀錄皆完整可讀。
- [x] 1.2 依[診所參數表](../../../../docs/clinic-profile.md)核對實際月份、常態人員與固定模板，使用核准值在本機端到端驗收；逐項記錄硬條件、缺額、正常／最終工時與軟目標原因。
  - **實際診所參數與 2026-12 雙情境端到端證據**（`docs/clinic-profile.md` 對話確認值：5 位正職 `FT001`–`FT005`、0 兼職，全時段常態可用，骨科＋小兒獨立計數，小兒固定班 週一 C `FT003`／週三 C `FT002`／週四 B `FT002`／週四 C `FT003` 允許互代，週目標適用週一～五 `1 AC / 2 其他晚 / 2 早`，預算 `60000ms`；實作於 `tests/test_accept_local_clinic_flow.py::test_task_1_2_and_1_3_clinic_2026_12_dual_scenarios_end_to_end_traceability`）：
    - **本輪演算法修正**：
      1. `src/scheduling/solver.py`：當 `max_shifts == 2` 時以等價線性恆等式 `total_today + inv == 2` 取代半重化 `only_enforce_if`，使雙情境證明深度由 `2/19` 提升至 `17/19` OPTIMAL 且正常班週軟目標差額全數歸零（`0` 筆）。
      2. 依對話核准採用方案 A（`openspec/changes/accept-local-clinic-flow/specs/comfort-scheduling/spec.md`、`src/scheduling/backfill.py`、`src/scheduling/validation.py`）：適用星期預排休回補不得超過模式週目標上限（晚 `<=3`、AC `<=1`、早 `<=2`），獨立驗證器新增 `BACKFILL_EXCEEDS_WEEKLY_TARGET` 檢核，並新增 6 項單元測試於 `tests/test_extra_shifts.py`（14/14 通過，涵蓋 `-deficit_gain`、AC／早班獨立上限、虛擬週計入與已超標不增長）。
    - **情境一（2026-12 無特殊全院休診，`closedDates=[]`，`seed=20261201`）**：
      - 求解與驗證：`COMPLETED / SOLVED`，`provenPrefix = 17/19`（`TIME_LIMIT_REACHED`），硬條件獨立驗證 `0` 違規；小兒 19/19 全開（`roleClosures = 0`），`2026-12-31`（四，`FT002` 全休）由 `FT003` 合法代班午診小兒（`SUBSTITUTE`）並兼任固定晚診小兒（`FIXED`）。
      - 工時、達成率、單班與週六：
        - `FT001`：容量 188h、正常 180h（180/188，95.7%）、回補 +0h、最終 180h；非自願單班 2/2、自願單班 1（`12/19` 週六 B off 僅上 A）；週六 3 班／1 對。
        - `FT002`：容量 184h、正常 176h（176/184，95.7%）、回補 +0h、最終 176h；預排休 `12/11`、`12/18` 因僅剩 C 缺額且 W2/W3 晚班已滿 3/3 保留休；非自願單班 2/2；週六 5 班／2 對。
        - `FT003`：容量 184h、正常 176h（176/184，95.7%）、回補 +4h（`12/29` A 骨科）、最終 180h；`12/23` 因僅剩 C 缺額保留休；非自願單班 2/3；週六 4 班／1 對。
        - `FT004`：容量 184h、正常 176h（176/184，95.7%）、回補 +0h、最終 176h；非自願單班 2/2；週六 4 班／2 對。
        - `FT005`：容量 184h、正常 176h（176/184，95.7%）、回補 +0h、最終 176h（`12/19` 預排休留休）；非自願單班 2/2；週六 4 班／2 對。
      - 軟目標與缺額：正常班 `L01–L02=0`、`L03=1/1081`、`L05=1`、`L07–L15=0`（0 筆軟目標差額），最終班全員 5 週 0 筆週目標超標；骨科剩餘缺額 19 班次（合計缺 24 人次）。
    - **情境二（2026-12 全院 `2026-12-25` 週五特殊休診，`closedDates=["2026-12-25"]`，`seed=20261225`）**：
      - 求解與驗證：`COMPLETED / SOLVED`，`provenPrefix = 17/19`（`TIME_LIMIT_REACHED`），硬條件獨立驗證 `0` 違規；`2026-12-25` 0 排班、0 缺額、`specialClosed=True` 且啟動 `SPECIAL_CLOSURE_SHORT_WEEK`（CPF-REQ-016），全員容量同步減 8h；`2026-12-31` 小兒代班仍成立（`roleClosures = 0`）。
      - 工時、達成率、單班與週六：
        - `FT001`：容量 180h、正常 168h（168/180，93.3%）、回補 +0h、最終 168h；非自願單班 3/3、自願單班 1；週六 3 班／1 對。
        - `FT002`：容量 176h、正常 164h（164/176，93.2%）、回補 +4h（`12/05` 週六 A）、最終 168h（`12/11` 保留預排休）；非自願單班 3/4；週六 5 班／2 對。
        - `FT003`：容量 176h、正常 164h（164/176，93.2%）、回補 +12h（`12/30` 雙班 AB + `12/26` 週六 A）、最終 176h；非自願單班 3/4；週六 4 班／1 對。
        - `FT004`：容量 176h、正常 164h（164/176，93.2%）、回補 +0h、最終 164h；非自願單班 3/3；週六 3 班／1 對。
        - `FT005`：容量 176h、正常 164h（164/176，93.2%）、回補 +8h（`12/31` 雙班 AB，避開 BC/AC 避免第 4 晚）、最終 172h；非自願單班 3/3；週六 5 班／2 對。
      - 軟目標與缺額：正常班 `L01–L02=0`、`L03=1/660`、`L05=2`、`L07–L15=0`（0 筆軟目標差額），最終班全員 5 週 0 筆週目標超標；骨科剩餘缺額 18 班次（合計缺 25 人次，`12/25` 為 0 缺額）。
- [x] 1.3 核對同次輸入、選定班表、PDF、受控寄送附件的版本，執行 uv run --locked python -m pytest tests -q 及 npm --prefix web run build，在本 change 記錄 T24 的驗收證據。
  - **跨層版本追溯證據**（`tests/test_accept_local_clinic_flow.py`）：
    - 同月份 `2026-12` 兩版本（情境一無特殊休診、情境二 `12/25` 特殊休診）並存於 `GET /api/runs?month=2026-12&publishedOnly=true`（`total == 2`），各自保有不可變之 `configurationId`、`runId`、`resultId`、`reportId`。
    - 雙版本 HTML 報告、多頁 CJK PDF（含小兒紅字 `#cc0000`、個人底色 `#cfe2f3`、預排休／回補底色 `#d9ead3`、情境二休診底色 `#d9d9d9`）與受控本機 SMTP 寄送之 HTML 本文與 PDF 附件皆逐位元組一致且於重啟後維持完整可追溯。
  - **建置、規格與全量測試驗證（T24）**：
    - `npm --prefix web run build` → 通過（`tsc --noEmit && vite build`，`✓ built in 2.55s`）。
    - `openspec validate accept-local-clinic-flow --strict` → 通過（`Change 'accept-local-clinic-flow' is valid`）。
    - `uv run --locked python -m pytest tests -q` → **211 passed, 0 failed**（含全數 182 項後端／求解／回補／驗證／儲存／API／報告／寄送／T24 雙情境測試與 29 項 Playwright 瀏覽器測試；另修正 `src/scheduling/report_store.py` 同微秒寄送排序 `d.rowid ASC`、`tests/conftest.py` 測試排序避免 Playwright event loop 干擾 `asyncio.run()` 及 `tests/browser/conftest.py` 使用 Playwright 內建 `chromium_headless_shell`）。

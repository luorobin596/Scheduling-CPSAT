# 實作與獨立驗收

## 1. 新增回補指派（T17）

- [x] 1.1 以純後端輸入建構正常快照及系統預排休，納入較高工時雙節與較低工時單節競逐、每次回補後順序逆轉及完全同分可重現的案例（CPF-REQ-025）。
- [x] 1.2 依職務、時段、本人預排休及合法剩餘需求找候選，逐次更新工時、人力與剩餘候選；拒絕本人排休、重疊、超過上限與不允許的職務（CPF-REQ-024）。

## 2. 驗證最終結果（T17、T20 運算部分）

- [x] 2.1 以獨立驗證器查核正常與最終指派、正常容量／工時／十九分量不變、各人最終工時等於正常加回補、每筆新增指派可追溯（CPF-REQ-026、API-REQ-011）。
- [x] 2.2 從本月完整正常結果驗收部分回補、全天 OFF 與限時停止；核對正常／最終週六與單節統計的口徑及待補名額。
- [x] 2.3 執行 uv run --locked python -m pytest tests/test_extra_shifts.py tests/test_hard_constraints.py tests/test_scoring.py -q，其中 test_extra_shifts.py 為此切片新增的獨立驗收；在 T17 與 T20 記錄人工預期及結果。

## T17 與 T20（運算部分）驗收證據

- **實作範圍**：
  - `src/scheduling/backfill.py`：新增 `backfill_normal_snapshot()`、`apply_month_backfill()`、`solve_full_month()`，以及不可變快照與追蹤型別（`NormalSnapshot`、`FinalSnapshot`、`TracedAssignment`、`PreRestTrace`、`RemainingShortfall`、`StageStaffSummary`、`BackfillStep`、`BackfillResult`、`MonthScheduleResult`）。實作正常快照凍結、雙節優先於單節、依當前總工時動態排序並逐次更新、`blake2b` 可重現同分決勝、`INDEPENDENT`/`SHARED` 目標缺額與職務上限控管、自動推導職務停開紀錄及兩階段一致檢核。
  - `src/scheduling/validation.py`：新增零 CP-SAT 依賴之 `final_violations()`，獨立驗證正常快照合法性與 19 分量／週目標／職務停開、正常指派未遭改動、每筆回補皆落於合法開放班格／允許職務／本人 `SYSTEM_PRE_REST` 且不超目標與每日重疊／節數上限，以及最終工時、正式達成率、正常／最終單節、週六配對、剩餘缺額、預排休追蹤、輪次紀錄與指派來源完全一致。
  - `ARCHITECTURE.md`：同步更新階段 1 現況架構圖、資料邊界說明與目錄樹。
- **人工預期與實測對照（`tests/test_extra_shifts.py`）**：
  - **T17 雙節優先勝低工時單節（`CPF-REQ-025`）**：同預排休日 `2026-11-02` 缺骨科 A/B 各 1；甲（480m，可補 AB）擊敗乙（240m，僅能補 A），甲補 AB 後 A/B 缺額歸零，乙維持 `UNFILLED`；兩人正常工時（480m / 240m）、正式達成率與 19 分量皆與凍結正常快照一致。
  - **T17 動態逆轉與同分可重現（`CPF-AC-025`）**：甲 1680m、乙 1920m，第 1 輪甲補雙節（+480m → 2160m），第 2 輪逆轉改由乙（1920m < 2160m）補第二預排休日；雙人同為 1920m 時同 `seed` 重跑兩次結果逐筆相同且兩輪交替由甲、乙各補 1 日。
  - **T17 硬條件與共用模式邊界（`CPF-REQ-024`）**：驗證拒絕本人全天／部分排休、時間重疊班不可配雙節、非 `extraRoleIds` 職務與停開職務不回補、不超過 `targetCount`、`SHARED` 模式尊重 `role.maximumCount` 與共同目標且三非重疊班受限於 `maxShifts=2`。
  - **T20 兩階段口徑與獨立驗證（`CPF-REQ-026`/`029`、`API-REQ-011`）**：由限時停止（`stop_after_layer=3`、`FEASIBLE`）與完整 `OPTIMAL` 正常結果串接驗證 `FULLY_FILLED`／`PARTIALLY_FILLED`／`UNFILLED`、零容量正職回補後 `normal_ratio is None`、`final_singles = normal_singles + 1`（部分回補）與週六配對 `+1` 且正常快照維持原值；竄改未開班格、未知班別、正常分數、最終工時、剩餘缺額、預排休追蹤、輪次或來源皆由 `final_violations()` 抓出；竄改 `NormalMonthOptimizationResult` 傳入 `apply_month_backfill()` 立即拒絕。
- **驗證指令與結果**：
  - `uv run --locked --python /opt/pyenv/versions/3.12.16/bin/python python -m pytest tests/test_extra_shifts.py tests/test_hard_constraints.py tests/test_scoring.py -q` → **41 passed in 2.15s**（含新增 `tests/test_extra_shifts.py` 8 項與既有硬條件／計分 33 項）。
  - `.venv/bin/python -m pytest tests --ignore=tests/browser --ignore=tests/test_environment.py -q` → **123 passed in 9.80s**（全後端無回歸；本 VM pyenv Python 為 3.12.16，與 `.python-version` 3.12.14 差異依環境說明略過 `test_environment.py`）。
  - `openspec validate apply-month-backfill` → `Change 'apply-month-backfill' is valid`；`git diff --check` 通過。


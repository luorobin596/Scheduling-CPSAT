# 實作與獨立驗收

## 1. 正常班可行域（T14–15）

- [x] 1.1 在 tests/test_hard_constraints.py 加入同時有可代班者、滿兩節者與時段衝突者的案例；再移除唯一合法人驗證必要職務的無解診斷（CPF-REQ-009）。
- [x] 1.2 接上 expand-month-input 的正式月份，逐班約束資格、每日不同人數、總人數與職務界限、可排日最低工作；以原人可上、可代、禁代而停開，以及啟動週班型虛擬展開的特殊休診日（僅於週班型層依常態展開、實際月內仍關閉）驗證 CPF-REQ-004–010/016/019。

## 2. 重選與獨立驗證（T13–15）

- [x] 2.1 測試第一組預排休使唯一必要正職缺席、第二組可行與截止前無可行解的分支；記錄已試方案及停止原因（CPF-REQ-023/029）。
- [x] 2.2 驗證器從原始設定重建固定班、停開與特殊休診關閉狀態，故意改壞人員、日期、班別、共同總數或誤將虛擬特殊休診日輸出為實際出勤後能指出違規；保留全部合法代班選擇供十九順位決定。
- [x] 2.3 執行 uv run --locked python -m pytest tests/test_hard_constraints.py tests/test_rest.py -q，加跑本切片含重選的整月入口測試，在 T13–15 留存人工期望與獨立核對結果。

## 實測證據（T13–15）

- **新增整月與硬條件案例（`tests/test_hard_constraints.py` 共 12 案例）**：
  - `CPF-REQ-009` 代班篩選與診斷：同時含已滿兩節固定班（甲 `DAILY_SHIFT_LIMIT_REACHED`）、同時段固定班（乙 `FIXED_SHIFT_CONFLICT`）與唯一合法人（丙），確認僅丙進入合法代班並保留原固定人員／職務／日期／班別；再令丙請假驗證 `NO_LEGAL_SUBSTITUTE` 無解診斷。另加測錯開重疊（08:00–12:00 vs 10:00–14:00）與同起點重疊（08:00–12:00 vs 08:00–10:00）於 CP-SAT、代班分析（`FIXED_TIME_OVERLAP`）與驗證器（`DAILY_LIMIT_OR_OVERLAP`）皆成立。
  - `CPF-REQ-004–010 / 016 / 019` 正式月份：以 `2027-03`（3/31 週三特殊休診啟動週班型虛擬展開、4/1 週四月外固定班）驗證原人可上鎖定、雙代班候選皆保留於 CP-SAT 變數供十九順位選擇（個別鎖定任一候選均可解）、禁代停開保留共用總下限、獨立模式停開保留他職需求、以及 3/31 與 4/1 僅落於 `virtual_assignments` 而絕不進入 `actual_assignments`。
  - `CPF-REQ-023 / 029` 預排休重選與共用時限：驗證第一組使唯一專責缺席→第二組可行、可控時鐘截止前未窮舉回報 `NO_SOLUTION_FOUND`（`TIME_LIMIT_REACHED`）、短顯式候選表回報 `CANDIDATE_LIST_EXHAUSTED`、全空間窮舉無解回報 `INFEASIBLE`（`ALL_COMBINATIONS_INFEASIBLE`）、無顯式候選之小空間自動枚舉找解，以及唯一強制代班者在候選日不足時自動納入 `occupied` 避免誤判無解。
  - 獨立驗證器篡改矩陣：故意破壞共用總數（`SHIFT_COUNT`）、同班多職（`SAME_SHIFT_MULTI_ROLE`）、單日三節與重疊（`DAILY_LIMIT_OR_OVERLAP`）、漏固定班（`MISSING_FIXED`）、漏推導指定班（`MISSING_REQUESTED_SHIFT`）、每日不同人數（`DAILY_ROLE_MINIMUM`）、職務上限（`ROLE_COUNT`）、虛擬特殊休診日外洩（`ASSIGNMENT_ON_SPECIAL_CLOSED`）、月外實際指派（`ASSIGNMENT_OUT_OF_MONTH`）、非虛擬日混入虛擬指派（`VIRTUAL_ASSIGNMENT_ON_NON_VIRTUAL_DAY`）及固定／月外／重複／非正職預排休（`PRE_REST_CONFLICT`），全數檢出。
- **驗證命令與結果**（使用 `uv sync --locked --python /opt/pyenv/versions/3.12.16/bin/python` 建立 `.venv`，含 `ortools==9.15.6755`）：
  - `uv run --locked --python /opt/pyenv/versions/3.12.16/bin/python python -m pytest tests/test_hard_constraints.py tests/test_rest.py -q` → **21 passed**
  - `.venv/bin/python -m pytest tests --ignore=tests/browser --ignore=tests/test_environment.py -q` → **103 passed in 4.70s**（涵蓋 `test_contracts`、`test_calendar`、`test_rest`、`test_hard_constraints`、`test_scoring`、`test_solver_oracle`、`test_configuration`）。
  - 備註：已由獨立 `code-reviewer` 子代理完成五軸審查並修畢全部 Critical／Required 項目（含時段重疊比較式、零預排休短路一致性、強制代班占用、停止原因與驗證器月外／預排休防呆）。

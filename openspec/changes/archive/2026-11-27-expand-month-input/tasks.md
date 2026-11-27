# 實作與獨立驗收

## 1. 月份輸入（T12）

- [x] 1.1 以 tests/test_calendar.py 的 2027-03 案例加入月末特殊休診及次月固定班，並增補「月中特殊休診使開診適用星期少於週目標總天數（啟動虛擬展開）」與「特殊休診後開診適用星期仍達目標總天數（不啟動虛擬展開）」對照組，手算月內、月外與週班型虛擬展開清單，核對 CPF-REQ-016/017。
- [x] 1.2 連接時段展開、原始排休、衍生指定與固定週模板，將員工、日期、衝突班別帶回，並確認個人排休不觸發虛擬展開；核對 CPF-REQ-005/011/013、API-REQ-010。

## 2. 容量與候選（T13）

- [x] 2.1 依 CPF-REQ-001/012/021/022 計算制度容量，對照每節三小時、全天／半日／雙節扣量、特殊休診（含啟動虛擬展開者仍不計入當月容量與扣休）與零容量的人工期望。
- [x] 2.2 依 CPF-REQ-023/028 保留預排休缺額、候選與其排除原因；檢查本人指定、既有固定或代班占用、特殊休診（含虛擬展開者不進候選）、已確認未填意願與未滿一天的餘額。
- [x] 2.3 從純後端入口送入月份及政策，一次取得含容量的有效輸入；執行 uv run --locked python -m pytest tests/test_contracts.py tests/test_calendar.py tests/test_rest.py -q，在本 change 記錄 T12–13 的新增整月案例及命令結果。

## 實測證據（T12–13）

- **新增整月案例**：
  - `tests/test_calendar.py`（T12，共 7 案例）：`2027-03` 月末 3/31 特殊休診＋4/1 週四固定班同週（3/31 實際關閉、與 4/1 皆於週班型層虛擬展開且均不計入 3 月統計）、`2027-01` 月初週五補齊前週日至週四、月中 3/17 特殊休診啟動條件式虛擬展開（4 < 5）與未觸發對照組（6 天休 1 剩 5 ≥ 5）、非適用星期（週六）特殊休診不啟動虛擬展開、ABC 四種排休填法與來源追蹤（個人排休不觸發虛擬展開）、`RequestConflict` 定位 `staffId`／`date`／`shiftId`。
  - `tests/test_rest.py`（T13，共 9 案例）：每節 3 小時維持 8／4／0 小時制度扣量、`2027-03` 排除虛擬展開之 3/31 與月外 4/1–4/3 並保留零容量正職（排除兼職）、四種不足額（4／8／12／16 小時）與超額排休（40 小時）、7 種預排休排除原因與未填確認員工（顯式 `NOT_SUBMITTED` 與省略）、固定休診多於週末拋出 `UNSUPPORTED_CALENDAR_POLICY`、候選日不足上限處理、統一純後端入口 `build_month_input` 與 `with_rest_selection` 重選重算容量及政策／選日驗證。
- **驗證命令與結果**：
  - 本雲端虛擬機因沙盒無對外 DNS（無法由 `uv` 下載 standalone Python 3.12.14／PyPI），改以虛擬機預裝 Python 3.12.16（含對應鎖定版本 `pydantic==2.14.3`、`fastapi==0.163.2`）及 `/opt/pipx/bin/pytest` 執行等價測試：
    `PYTHONPATH=src:/opt/pyenv/versions/3.12.16/lib/python3.12/site-packages /opt/pipx/bin/pytest tests/test_contracts.py tests/test_calendar.py tests/test_rest.py -q` → **34 passed in 0.27s**（RED 階段先驗證 4 failed + 5 failed，實作與 code-reviewer 審查修正後全數通過）。
  - 於具備本機 `.venv` 的環境請補跑 `uv run --locked python -m pytest tests/test_contracts.py tests/test_calendar.py tests/test_rest.py -q` 做最後環境鎖檔核對。

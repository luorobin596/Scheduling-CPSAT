# 開發前驗證結果

日期：2026-11-18。使用者授權先驗證環境相容性及公平性計算；主要開發將在其他對話啟動。本目錄是可重現的獨立實驗，不是正式排班後端，也不表示 T01–T03 已全部完成。

## 結論

- Python 基礎環境相容性通過：套件可安裝、原生 CP-SAT 可求解、FastAPI／Pydantic 請求驗證可執行、SQLite FK／JSON 可用。
- 十九項精確目標的有限候選比較通過，每個順位均有前綴相同、該順位不同的反例，由 CP-SAT 逐層求解並對照有理數 oracle。
- **LCM＋平方的精確整數編碼仍有適用界限**：部分五人分鐘級工時與部分八人組合被安全界限拒絕。這是本次編碼的模型限制，不是班表無解，也不代表所有五人或八人情況都無法計算。
- 可以接續本機基礎建設與功能切片；正式通用求解器在 T03／T16 前必須處理此限制，不能以近似、默默降低分鐘精度或限制員工數取代已核准需求。

## 實測環境

| 項目 | 實測版本 |
|---|---|
| 作業系統／架構 | macOS 26.6.2／arm64 |
| uv | 0.12.5 |
| Python | 3.12.14（uv 管理，專案根目錄 .venv） |
| OR-Tools | 9.15.6755 |
| FastAPI／Pydantic | 0.163.2／2.14.3 |
| SQLite | 3.53.1（此 Python runtime） |
| pytest | 9.2.0 |

使用者已解決同步問題，因此實際驗證使用專案內 `.venv`。系統 `python3` 仍為 3.14.5，未更改預設 Python。最初的專案外環境下載未獲允許，未執行；改用專案內環境後取得允許並完成安裝。

全部驗證依賴及雜湊位於 [uv.lock](uv.lock)，工具及數值實驗資料位於 [environment.json](environment.json)。這是驗證組合的鎖檔，不是正式應用的根目錄 pyproject／鎖檔；正式 T01 仍須整理直接依賴、處理警告及建立正式專案設定。nvm／Node／前端建置及 Chromium 瀏覽器執行均未驗證，也未安裝瀏覽器。

## 驗證內容與範圍

1. [test_environment.py](test_environment.py)：Python／套件載入、SQLite 實際外鍵拒絕、JSON 功能、原生 CP-SAT 的已知最佳解，以及 FastAPI／Pydantic 成功與拒絕輸入。
2. [test_fairness_probe.py](test_fairness_probe.py)：人工算例核對十九分量、十九個各別順位反例、零容量、不等分母、百分比四捨五入會掩蓋的差距，以及小型窮舉與數值拒絕案例。
3. 小型窮舉列舉兩人、兩天各 AB／AC／BC 的 3⁴=81 種安排，依每節至少一人的條件篩選，再逐份計算原始統計量；非真實月份排班。另有合成統計量以隔離十九個順位，這些統計量不宣稱都是合法班表。
4. [fairness_probe.py](fairness_probe.py) 中 Python oracle 以 Fraction 直接評分；CP-SAT 的 table 只輸入原始統計量，不輸入 oracle 分數，十九個目標由獨立約束計算，再逐層固定最優值。不是將 Python 排好的名次交給 CP-SAT 選擇。
5. 精確表示先消去共同時間單位，再作 LCM 縮放；離散程度使用等價式 Σ(i<j)(x_i−x_j)²，減少中間整數界限。分數不取近似。

本實驗**尚未驗證**：正式每日指派模型、完整月初月底補週、預排休重選、代班與停開、回補、實際診所資料、正式獨立結果驗證器、120 秒整體策略、完整 UI／PDF／郵件／網站部署。正式模型的工時變數範圍比本次有限候選更大，仍須重新檢查數值界限及效能，不能直接將本次範例結果外推。

## 數值壓力實驗

詳細容量、工時、量子與結果見 environment.json；均為人工資料，非診所真實輸入。

| 合成案例 | 結果 |
|---|---|
| 五人、四小時工時單位 | 十九層 OPTIMAL |
| 五人、容量含半日差異，四小時工時單位 | 十九層 OPTIMAL |
| 五人、半小時工時單位與月工時範圍 | 十九層 OPTIMAL |
| 五人、一分鐘工時單位與月工時範圍 | MODEL_NUMERIC_LIMIT |
| 八人、部分互異容量組合 | MODEL_NUMERIC_LIMIT |

安全檢查採保守界限，也呼叫 model.validate。被拒絕表示本實驗編碼不能安全容納該組合，不表示不存在其他精確編碼。後續可研究縮小合法範圍、差值／尺度約簡或其他精確表示；需重新以 oracle 證明順位一致，不自行改用浮點或四捨五入。

## TDD 與執行證據

- RED：先加入行為測試與未實作的評分／求解介面；第一次有效測試為 8 failed、23 passed，失敗為 NotImplementedError。此前 uv 快取權限問題屬環境問題，未當作 RED。
- GREEN：完成實驗評分及 CP 編碼後，31 passed。
- REFINE：將原先 Python tuple 比較的十九項檢查換成真實 CP-SAT 的逐順位反例，補上月工時／人數界限回歸；CP 編碼不呼叫 Python 評分器。
- 最後回歸：**32 passed、3 warnings、1.02 秒**，零失敗。報告見 [results.xml](results.xml)。時間只代表這些小型驗證測試，並非真實月份求解耗時。
- `uv sync --project validation --locked --offline` 通過，現有 35 個套件檢查成功，未更新鎖檔；不是乾淨機器完整安裝的再次驗證。
- 3 個第三方相依警告保留：Starlette 的 httpx 測試轉接器棄用提示，以及載入相依時兩次 bool 位元反轉棄用提示。功能測試通過，正式 T01 仍應選擇／驗證支援的測試 client 組合，不把此組合宣稱為零警告或完成上線審核。

## 重現命令

在專案根目錄執行，以下命令會使用專案 `.venv`。第一次需可下載 uv 管理的 Python 與鎖檔套件；之後可加 --offline。

```bash
UV_PROJECT_ENVIRONMENT="$PWD/.venv" uv sync --project validation --locked --python 3.12.14
UV_PROJECT_ENVIRONMENT="$PWD/.venv" uv run --project validation --locked python -m pytest validation -q -p no:cacheprovider --junitxml=validation/results.xml
UV_PROJECT_ENVIRONMENT="$PWD/.venv" uv run --project validation --locked python validation/inspect_bounds.py
```

原始依據：[Google CP-SAT 整數與狀態](https://developers.google.com/optimization/cp/cp_solver)、[uv 專案環境路徑](https://docs.astral.sh/uv/concepts/projects/config/#project-environment-path)。套件 API 另經此鎖定環境的實際執行確認；主張限於本次測試平台與案例。

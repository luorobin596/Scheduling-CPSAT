# 第一版實作計畫

2026-11-18。模組責任分工已核准；以下具體設計與任務順序為待審閱計畫，已授權先完成獨立驗證，尚未開始主要應用實作。

## 目標與範圍

最終產品目標為上線網站；本階段先完成本機可驗收版本。已確認網站服務多間診所、初期一帳號一診所，註冊者保存設定／月排休／歷次班表／報告，訪客關閉後不還原。註冊／登入與訪客模式留網站階段；本機第一版先以單一 LOCAL 工作空間驗證排班。資料契約已補齊工作空間與資料保存邊界，具體技術設計仍待集中審閱；見 [網站邊界](../docs/specs/technical-spec.md#網站目標與開發前待確認)。

交付舒適公平型設定、正職排班、獨立驗證、SQLite 版本保存、網頁班表、PDF 與使用者選擇的 email 報告。時數達標型完整運算、跨月延續與後續儲存方案依各自待定／未來規格。

常態不可排維持固定限制，不提供日期可用性例外。固定休診多於週休基準而需另定工時集中安排的情況，依 [FUT-003](../docs/future-development.md#fut-003-固定休診較多與工時集中安排) 留待後續開發。

本機先採 HTTP；HTTPS 部署方向已預先定義，實作與測試依 [FUT-005](../docs/future-development.md#fut-005-https-部署與上線前驗收) 列為後續工作，對外上線前必須完成驗收。

需求依 docs/specs/；任務追蹤唯一位置為 [todo.md](todo.md)。計畫只列順序與設計決策，不另設完成清單。

## 已確認與提案

| 項目 | 狀態 |
|---|---|
| Python、OR-Tools CP-SAT、本機 SQLite | 使用者已確認 |
| domain、comfort-solver、result-validation、storage、reporting、application、frontend 分工 | 使用者已核准 |
| 十九分量與正常／回補分階段 | 使用者已核准 |
| FastAPI、React＋TypeScript＋Vite | 本次技術提案，待審閱 |
| pytest、Playwright 瀏覽器驗證與 Chromium PDF | 本次測試／報告提案，待審閱 |
| 獨立求解行程、runId 查詢、SQLite 工作狀態 | 本次執行流程提案，待審閱 |
| SMTP 轉接器及受控郵件替身 | 本次寄送技術提案，實際連線設定待提供 |

本次集中審閱的其餘具體選擇：

| 設計選擇 | 理由／限制 | 定義位置 |
|---|---|---|
| 求解總預算暫定 120 秒；預排休最多 32 組，每組可行性探測至多 5 秒 | 共用預算；不保證限時內證明最優；工程預設不開放前端修改 | comfort-solver.md D-CPF-04 |
| 未證明當前順位最優即停止往下求解 | 保護嚴格順位，保留經驗證合法解 | D-CPF-04 |
| 比例採精確有理數與整數化；超界明確報模型限制 | 不以近似偷偷改變公平性排序；T03 優先驗證 | D-CPF-03 |
| 完整設定 JSON 快照＋SQLite 狀態／關聯表 | 一鍵保存、歷史不可變；原子交易與冪等防重複提交 | data-contract.md D-API-05–06、D-DATA-01；technical-spec.md D-API-07 |
| 職務停開另列日期對齊狀態列 | 保留 OFF／- 與淺紅，避免覆寫其他職務出勤 | frontend.md D-UI-03 |
| 色碼與窄畫面雙向捲動 | 依截圖方向，色碼為本次視覺提案 | D-UI-03 |
| 郵件不確定結果標 UNKNOWN、不自動重寄 | 避免中斷造成重複寄送；由使用者再次操作 | technical-spec.md D-API-07、frontend.md D-UI-04 |

後端模組、HTTP 與工作流程見 [後端技術規格](../docs/specs/technical-spec.md)；欄位、概念模型與 SQLite 見 [資料契約](../docs/specs/data-contract.md)；算法 Design 在 [舒適版規格](../docs/specs/comfort-solver.md)；元件 Design 在 [前端規格](../docs/specs/frontend.md)。

## 相依與實作順序

高風險的公平性精度及小模型驗證排在前段。設定功能逐一經前端、契約及儲存驗收，完整輸入可用後接正常班及回補，再接版本結果與報告。

domain → 運算／獨立驗證／storage／reporting → application → frontend。開發採功能切片，每二至三項有整合檢查點。

| 任務 | 切片 | 相依 |
|---|---|---|
| [T01](todo.md#t01-建立可驗證的開發骨架) | 建立可驗證的開發骨架 | 無 |
| [T01N](todo.md#t01n-建立前端版本與套件環境) | nvm／npm 前端版本與鎖檔 | 01 |
| [T01B](todo.md#t01b-建立可建置的網頁入口) | 可建置網頁與瀏覽器入口 | 01N |
| [T02](todo.md#t02-十九分量的獨立比較器) | 十九分量的獨立比較器 | 01 |
| [T03](todo.md#t03-小型模型驗證精確順位) | 小型模型驗證精確順位 | 02 |
| [T04](todo.md#t04-建立完整設定資料邊界) | 建立完整設定資料邊界 | 01、01B |
| [T05](todo.md#t05-一鍵保存設定的功能切片) | 一鍵保存設定的功能切片 | 04 |
| [T06](todo.md#t06-營業設定操作) | 營業設定操作 | 05 |
| [T07](todo.md#t07-職務與需求設定操作) | 職務與需求設定操作 | 06 |
| [T08](todo.md#t08-員工設定操作) | 員工設定操作 | 07 |
| [T09](todo.md#t09-每週固定班操作) | 每週固定班操作 | 08 |
| [T10](todo.md#t10-月排休及缺漏確認操作) | 月排休及缺漏確認操作 | 09 |
| [T11](todo.md#t11-模式與預設設定操作) | 模式與預設設定操作 | 10 |
| [T12](todo.md#t12-日曆與原始意願展開) | 日曆與原始意願展開 | 04、10、11 |
| [T13](todo.md#t13-容量與整日預排休計算) | 容量與整日預排休計算 | 12 |
| [T14](todo.md#t14-合法正常班模型與獨立驗證) | 合法正常班模型與獨立驗證 | 03、12、13 |
| [T15](todo.md#t15-固定代班與停開整合) | 固定代班與停開整合 | 14 |
| [T16](todo.md#t16-完整十九分量最佳化) | 完整十九分量最佳化 | 02、03、15 |
| [T17](todo.md#t17-回補規則整合) | 回補規則整合 | 16 |
| [T18](todo.md#t18-非同步執行與版本保存) | 非同步執行與版本保存 | 05、17 |
| [T19](todo.md#t19-月份班表功能切片) | 月份班表功能切片 | 18 |
| [T20](todo.md#t20-正常與最終報告資料) | 正常與最終報告資料 | 18 |
| [T21](todo.md#t21-pdf-報告交付) | PDF 報告交付 | 20 |
| [T22](todo.md#t22-選擇寄送報告) | 選擇寄送報告 | 21 |
| [T23](todo.md#t23-歷次版本查閱) | 歷次版本查閱 | 19、20 |
| [T24](todo.md#t24-診所參數端到端驗收) | 診所參數端到端驗收 | 06–23；診所實際資料補齊 |

## 版本與規劃命令

專案根目錄尚無正式應用的 pyproject.toml 或前端 package.json；validation/ 已有獨立依賴與測試設定。以下命令是 T01／T01N／T01B 要建立並驗證的目標，現在不能宣稱能執行成功。

- 重建 Python 環境（專案根目錄）：`uv sync --locked`
- 切換 Node.js（專案根目錄）：`nvm use`
- 重建前端依賴（web/）：`npm ci`（根目錄等價寫法為 `npm --prefix web ci`）
- 後端集中測試：`uv run --locked python -m pytest tests/test_scoring.py -q`
- 後端完整測試：`uv run --locked python -m pytest tests -q`
- 瀏覽器流程：`uv run --locked python -m pytest tests/browser -q`
- 前端建置：`npm --prefix web run build`
- 開發 API：`uv run --locked python -m uvicorn scheduling.api:app --reload`
- 開發前端：`npm --prefix web run dev`

目前已建立並驗證 validation/ 依賴設定與專案 .venv；主要應用環境檔與前端建置尚未建立。Python 經 uv 管理，在 T01 先驗證 OR-Tools 等依賴再寫入 .python-version、pyproject.toml 與 uv.lock；保留主機既有 Python。Node 經 nvm 管理，在 T01N 驗證後寫入 .nvmrc；npm 套件記錄於 web/package.json 與 package-lock.json。鎖檔初建／更新與依鎖檔重建分開，uv sync --locked、npm ci 用於已有有效鎖檔時；執行入口統一 uv run，以上規劃加 --locked。測試套件及瀏覽器安裝在隔離環境。每次實作只在變更或發現新問題時重跑必要檢查。

Docker 在本機完整流程跑通後才導入，用於網站測試與部署；沿用鎖檔、資料庫與機密配置分離，見 [FUT-008](../docs/future-development.md#fut-008-docker-網站測試與部署環境)。

## 程式結構提案

- `src/scheduling/` 保存已核准模組的 Python 實作。
- `web/src/` 保存設定與結果元件。
- `tests/` 保存運算、契約、SQLite、報告與受控寄信測試。
- `tests/browser/` 保存真實瀏覽器驗收。
- `tests/fixtures/` 保存人工可驗證案例及核准診所輸入。
- `data/scheduling.sqlite3` 為本機預設資料庫，環境變數可改資料目錄；報告 PDF 保存在資料庫。

命名以領域意義為主，Python 採清楚函式與型別，網頁元件依功能拆分。每項新行為先有需求對應的測試，不將輸出直接抄為預期值。

## 開發邊界與風格

保留已確認需求；技術提案核准後依任務逐項實作。新增政策、變更十九順位或以近似取代精確比較需回到規格討論。一般實作細節依已授權設計處理，不為每個檔案重複要求確認。

永遠驗證輸入、保留來源與版本、先寫行為測試；不得提交密碼、個資示例或以刪除失敗測試換取通過。診所真實驗收資料僅在本機使用，測試倉庫採人工資料。

Python 型別與命名示意（非已建立實作）：

```python
from fractions import Fraction

def normal_attainment(work_minutes: int, capacity_minutes: int) -> Fraction | None:
    if capacity_minutes == 0:
        if work_minutes != 0:
            raise ValueError("零容量不得有正常出勤")
        return None
    return Fraction(work_minutes, capacity_minutes)
```

前端欄位遵循契約 camelCase，元件依功能命名；錯誤訊息定位到員工、日期與班別，不只顯示內部例外。

## 驗收策略

- 小型案例可窮舉，獨立驗證十九分量，並保留有理數評分。
- 以故障案例驗證非法指派、寫入回復、工作中斷、版本一致性及寄送狀態。
- UI 對照使用者截圖的方向、群組、固定表頭、局部文字色與來源底色。
- PDF 需渲染檢查中文、表格、分頁與色彩；檔案存在不等於通過。
- 寄信測試使用受控替身，實際寄出需使用者提供連線資料並選擇寄送。
- 任務未有測試證據前維持未完成。最終診所驗收依實際參數，不以示例人名填補名單。

## 風險與實作前置事項

| 問題 | 影響 | 處理 |
|---|---|---|
| 精確 LCM／平方編碼在部分輸入超出安全界限 | 改變已核准順位 | 驗證已保留反例；T03／T16 前改善精確表示，不能自行採近似 |
| 制度容量與實排工時容易混算 | 個人達成率、休假與預排休 | 依 CPF-REQ-001 固定八／四／零扣除，加入不等長及三小時班測試 |
| 預排休隨機組合與最優證明範圍 | 不能聲稱全體預排休方案最優 | 固定快照、記錄證明前綴與條件 |
| 共同時間預算用盡 | 可能只有部分階段有解 | 保留經驗證可行解與停止原因 |
| SQLite 快照與工作狀態一致性 | 半寫入或重複執行 | 依資料契約 D-API-05–06／D-DATA-01 與後端技術規格 D-API-07–09 驗證 |
| 多診所與訪客歸屬需一致 | 查詢、背景工作及報告可能遺漏範圍 | T04–05、18、23 依 D-DATA-03 驗收；本機不實作網站帳號或訪客流程 |
| 實際診所員工與固定模板未填 | T24 無法當作診所正式驗收 | 補齊 clinic-profile.md，其他測試用人工案例 |
| SMTP 結果不確定或重複請求 | 重寄風險 | 記錄寄送識別與未知結果，避免謊稱 exactly-once |
| 時數達標型尚無完整規格 | 不可誤執行其他算法 | 已核准第一版禁用，UI 與 API 一致拒絕 |

## 開發前驗證結果

使用者授權的驗證已完成，詳見 [validation/README.md](../validation/README.md)：Python 3.12.14 與基礎套件相容性、十九項目標的有限候選對照及數值守門測試共 32 passed，保留三個相依棄用警告。五人分鐘級工時及部分八人容量組合出現安全界限，正式 T03／T16 前必須改善精確編碼或提出進一步設計；不得以近似、任意限制輸入或宣稱無解處理。正式環境檔、前端、真實月份與診所資料驗收尚未完成。

新對話的 [主要開發啟動 prompt](development-prompt.md) 已記錄此限制與接續順序。

## 目前完成與下一步

需求與模組分工維持已核准；本次已補齊運算建模、前端互動、資料型別、SQLite 邏輯／物理模型、交易、HTTP、執行復原與報告交付，集中送審。技術設計與任務核准後才開始 T01。精確相依版本由 T01 實測鎖定，比例整數模型由 T03 證明及驗證；已執行 validation/ 的獨立驗證；正式應用測試、前端建置及寄送尚未執行。

## 官方資料

- [CP-SAT 整數與狀態](https://developers.google.com/optimization/cp/cp_solver/)
- [FastAPI 與 CPU 工作](https://fastapi.tiangolo.com/async/)
- [SQLite 交易](https://www.sqlite.org/transactional.html)
- [Vite 範本](https://vite.dev/guide/)
- [pytest](https://www.pytest.org/en/latest/getting-started.html)
- [Playwright PDF](https://playwright.dev/python/docs/api/class-page#page-pdf)
- [Python SMTP](https://docs.python.org/3/library/smtplib.html)

## 需求與任務追溯

此表為需求覆蓋索引，任務完成狀態以 todo.md 為準。

| 需求 | 實作任務 |
|---|---|
| API-REQ-001 | T04、T06 |
| API-REQ-002 | T04、T07 |
| API-REQ-003 | T05、T18 |
| API-REQ-004 | T18、T23 |
| API-REQ-005 | T22 |
| API-REQ-006 | T05 |
| API-REQ-007 | T04、T08 |
| API-REQ-008 | T10 |
| API-REQ-009 | T10 |
| API-REQ-010 | T12、T18、T19 |
| API-REQ-011 | T02、T17、T18、T20 |
| API-REQ-012 | T18、T20、T21、T22 |
| API-REQ-013 | T04、T09、T11 |
| CPF-REQ-001 | T13 |
| CPF-REQ-002 | T10 |
| CPF-REQ-003 | T03、T04 |
| CPF-REQ-004 | T14 |
| CPF-REQ-005 | T12、T14 |
| CPF-REQ-006 | T14 |
| CPF-REQ-007 | T07、T14 |
| CPF-REQ-008 | T09、T15 |
| CPF-REQ-009 | T09、T15 |
| CPF-REQ-010 | T09、T15 |
| CPF-REQ-011 | T10、T12 |
| CPF-REQ-012 | T02、T13 |
| CPF-REQ-013 | T11、T12、T16 |
| CPF-REQ-014 | T16 |
| CPF-REQ-015 | T16 |
| CPF-REQ-016 | T12 |
| CPF-REQ-017 | T12、T16 |
| CPF-REQ-018 | T02、T03、T16 |
| CPF-REQ-019 | T14 |
| CPF-REQ-020 | T02、T16 |
| CPF-REQ-021 | T13 |
| CPF-REQ-022 | T13 |
| CPF-REQ-023 | T13 |
| CPF-REQ-024 | T17 |
| CPF-REQ-025 | T17 |
| CPF-REQ-026 | T17 |
| CPF-REQ-027 | T16 |
| CPF-REQ-028 | T10、T13 |
| CPF-REQ-029 | T03、T14、T16 |
| UI-REQ-001 | T06 |
| UI-REQ-002 | T07 |
| UI-REQ-003 | T10 |
| UI-REQ-004 | T19 |
| UI-REQ-005 | T18、T23 |
| UI-REQ-006 | T22 |
| UI-REQ-007 | T09 |
| UI-REQ-008 | T05 |
| UI-REQ-009 | T11 |
| UI-REQ-010 | T19 |
| UI-REQ-011 | T06 |
| UI-REQ-012 | T06、T07 |
| UI-REQ-013 | T08 |
| UI-REQ-014 | T10 |
| UI-REQ-015 | T10 |
| UI-REQ-016 | T11 |
| UI-REQ-017 | T19 |
| UI-REQ-018 | T20、T21 |
| UI-REQ-019 | T04、T11 |
| UI-REQ-020 | T19 |

## 本次文件檢查

文件拆分後已重新核對 62 個唯一需求 ID、對應驗收 ID、需求到任務的索引、本機文件連結及 26 個任務的必要欄位；各任務預計檔案不超過五個，另有八個整合檢查點。git diff --check 通過。這是文件檢查，不是算法、API、UI 或 PDF 的執行測試，所有實作任務仍未完成。

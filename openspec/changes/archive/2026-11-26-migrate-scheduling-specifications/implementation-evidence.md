# 首次移交時的實作證據

以下是 2026-11-18 至 11-20 留存的實測與切片對照。後續工作與驗收結果記在各 change 的 tasks.md。[開發計畫](../../../../PLAN.md) · [規格覆核](review.md)

## 已完成的切片

| 切片 | 當時的實測結果 |
|---|---|
| T01 建立可驗證的開發骨架 | 實測：Python 3.12.14、OR-Tools 9.15.6755、FastAPI 0.163.2、Pydantic 2.14.3。根目錄 uv lock 初建後，uv sync --locked 前後 SHA-1 相同（c1da86c20646cc9f085658ded407cc2a59072132）。4 個環境測試通過，HTTP 測試使用 httpx ASGITransport。 |
| T01N 建立前端版本與套件環境 | 實測：nvm use 選取 Node 24.22.1、npm 11.19.1。npm ci 前後鎖檔 SHA-1 均為 edff12de6b0700b3ea1c0c62290ccc719413297c，npm 提示 esbuild、fsevents 的安裝腳本政策。 |
| T01B 建立可建置的網頁入口 | 瀏覽器 RED：本機 HTTP 200，但 Chrome 頁面只有文字，找不到排班標題及設定入口。GREEN：點入營業設定可見對應標題，TypeScript 與 Vite 7.3.8 建置通過。 |
| T02 十九分量的獨立比較器 | RED：零向量實作與手算第一分量 2 不符，比例測試亦失敗。GREEN：21 個比較器測試通過。 |
| T03 小型模型驗證精確順位 | RED：舊編碼對同組 oracle 測試 4 failed、23 passed。兩組原反例及兩組第 3 分量同分的衍生案例均因數值超界失敗。GREEN：分位精確編碼 27 passed，含 81 種組合中 36 份合法小班表與 19 個順位對照。 |
| T04 建立完整設定資料邊界 | 實測：T04 首輪 10 failed，寬鬆輸入接受未知 ID、跨午夜及政策覆寫。契約改為具型別並檢查引用，加驗休診範圍；跨範圍既有員工由 T05 交易拒絕。 |
| T05 一鍵保存設定的功能切片 | 實測：儲存介面起初缺 configuration；HTTP 未回傳 data；瀏覽器缺月份控制。修正後通過重啟、版本競爭、同 key 重試及衝突、注入交易中斷、跨工作空間與複合 FK 案例。Chrome 實際重讀儲存版本。 |
| T06 營業設定操作 | 實測：瀏覽器初次找不到新增班別輸入。完成後從 13:00–17:00 自動取得 4 小時，手動改為 3 小時並儲存週六模板，重開保留；跨午夜顯示錯誤。 |
| T07 職務與需求設定操作 | 實測：空白月份初次找不到新增職務控制。完成後，共用三人含一名指定職務及獨立兩職務不同需求均經瀏覽器儲存重開。連同四／五人、每節三人的獨立窮舉，整體回歸 73 passed。 |
| T08 員工設定操作 | 實測：首次瀏覽器缺新增員工輸入，完成後儲存兩項職務、兼職身分及週時段，重開保留正式編號。 |
| T09 每週固定班操作 | 實測：首次缺固定時段表單。完成後 Chrome 建立合格人員週模板，重開可見職務、星期、班別、人員與代班政策；T04 同時拒絕單次日期固定班。 |

CP01 的整組回歸為 53 項通過（含真實 Chrome），CP02、CP03 已完成當組檢查。T07 紀錄的 73 項通過屬該次回歸。開發前實驗另有[獨立驗證紀錄](../../../../validation/README.md)。

## 2026-11-20 回歸補強

- R01：新增 `tests/fixtures/tiny_cases.json` 解耦 `validation/`，補上 `exact_ratio.py` 線性和界限檢查與 `MODEL_NUMERIC_LIMIT` 觸發測試；`tests/browser/conftest.py` 加入 `web/dist` 過期防呆。
- R02：將 `effective_policy()` 與預設來源色碼抽離至 `src/scheduling/policy.py`；補齊 `schema.sql` `ON DELETE RESTRICT` 與依 `schema_migrations` 檢查遷移。
- R03：強化 `src/scheduling/contracts.py` 固定班（常態可用／不重複／不重疊／上限）、coverage 完整性／共用上限總和、特殊休診日排休、班型映射互斥檢核，並以結構化 `PydanticCustomError` 輸出可定位 422 錯誤；補上 `MODE_NOT_AVAILABLE` HTTP 422 測試。
- R04–R07：建立 `web/src/configuration.ts` 處理營業設定關閉時段聯動清理、班別／職務／員工刪除引用防呆，並依 `UI-REQ-012` 新增「早（A）／午（B）／晚（C）」快速啟用與自動產生／微調 `patternMapping`（以 `shiftId` 儲存）；`RoleSettings.tsx` 改為星期 × 班別表格並補上 `dailyDistinctMinimums`；`Settings.tsx` 改標題為「排班設定」、加入段落導覽、頁首錯誤摘要跳轉與唯讀暫固定預設；擴充 T05–T09 瀏覽器正負面案例。

## 部分驗證與待交付範圍

| 任務 | 實際執行證據與剩餘範圍 |
|---|---|
| T10 | Chrome 初次缺個人月排休控制。已可輸入特殊休診、全天及部分排休、提交狀態；人工休 AB 顯示指定 C 及常態衝突，清除後回到系統安排。後端拒絕衝突並提供 staffId、date、shiftId。缺漏確認與實際 run 仍待整合。 |
| T11 | Chrome 初次缺禁用選項。現可設定適用星期及三種週目標，AC 1 加其他晚班 2 顯示總晚班 3，時數達標型禁用。需以正式月模型驗證設定班型映射。 |
| T12 | 初次展開未產生日期、未拒絕衝突。已驗證 2027-03 補至 02-28 和 04-03、額外休診、原始休假與指定班。月外統計的排除留月模型交叉驗證。 |
| T13 | 首次無個人容量。人工案例驗證營業但本人整天常態不可排計零、本人週二不可排不影響他人、12 小時缺額只安排 1 日且保留 4 小時、可重現種子及排除占用日。跨嘗試重選與時間預算尚待串接。 |
| T14–15 | 可行性入口與獨立檢查已通過共用三人、正兼職、任意 OFF、重複指派、停開及代班案例。測試位於 tests/test_hard_constraints.py。月模型尚未整合週目標與完整十九順位。 |
| T16–24 | 待正式月求解、回補、不可變結果、歷史、報告、PDF、受控郵件與診所實際資料驗收。 |

## 舊需求與切片對照

T 編號供追溯當時的案例。各需求編號在正式能力中可找到同號驗收情境，跨階段工作依根目錄開發計畫分配。

| 切片 | 原需求編號 |
|---|---|
| T02 十九分量的獨立比較器 | API-REQ-011、CPF-REQ-012、CPF-REQ-018、CPF-REQ-020 |
| T03 小型模型驗證精確順位 | CPF-REQ-003、CPF-REQ-018、CPF-REQ-029 |
| T04 建立完整設定資料邊界 | API-REQ-001、API-REQ-002、API-REQ-007、API-REQ-013、CPF-REQ-003、UI-REQ-019 |
| T05 一鍵保存設定的功能切片 | API-REQ-003、API-REQ-006、UI-REQ-008 |
| T06 營業設定操作 | API-REQ-001、UI-REQ-001、UI-REQ-011、UI-REQ-012 |
| T07 職務與需求設定操作 | API-REQ-002、CPF-REQ-007、UI-REQ-002、UI-REQ-012 |
| T08 員工設定操作 | API-REQ-007、UI-REQ-013 |
| T09 每週固定班操作 | API-REQ-013、CPF-REQ-008、CPF-REQ-009、CPF-REQ-010、UI-REQ-007 |
| T10 月排休及缺漏確認操作 | API-REQ-008、API-REQ-009、CPF-REQ-002、CPF-REQ-011、CPF-REQ-028、UI-REQ-003、UI-REQ-014、UI-REQ-015 |
| T11 模式與預設設定操作 | API-REQ-013、CPF-REQ-013、UI-REQ-009、UI-REQ-016、UI-REQ-019 |
| T12 日曆與原始意願展開 | API-REQ-010、CPF-REQ-005、CPF-REQ-011、CPF-REQ-013、CPF-REQ-016、CPF-REQ-017 |
| T13 容量與整日預排休計算 | CPF-REQ-001、CPF-REQ-012、CPF-REQ-021、CPF-REQ-022、CPF-REQ-023、CPF-REQ-028 |
| T14 合法正常班模型與獨立驗證 | CPF-REQ-004、CPF-REQ-005、CPF-REQ-006、CPF-REQ-007、CPF-REQ-019、CPF-REQ-029 |
| T15 固定代班與停開整合 | CPF-REQ-008、CPF-REQ-009、CPF-REQ-010 |
| T16 完整十九分量最佳化 | CPF-REQ-013、CPF-REQ-014、CPF-REQ-015、CPF-REQ-017、CPF-REQ-018、CPF-REQ-020、CPF-REQ-027、CPF-REQ-029 |
| T17 回補規則整合 | API-REQ-011、CPF-REQ-024、CPF-REQ-025、CPF-REQ-026 |
| T18 非同步執行與版本保存 | API-REQ-003、API-REQ-004、API-REQ-010、API-REQ-011、API-REQ-012、UI-REQ-005 |
| T19 月份班表功能切片 | API-REQ-010、UI-REQ-004、UI-REQ-010、UI-REQ-017、UI-REQ-020 |
| T20 正常與最終報告資料 | API-REQ-011、API-REQ-012、UI-REQ-018 |
| T21 PDF 報告交付 | API-REQ-012、UI-REQ-018 |
| T22 選擇寄送報告 | API-REQ-005、API-REQ-012、UI-REQ-006 |
| T23 歷次版本查閱 | API-REQ-004、UI-REQ-005 |

T01、T01N、T01B 為環境與入口驗收。T24 將核准診所參數用於全流程驗收，涵蓋前述切片。完整舊稿可由 Git 版本 38b2dac 查閱。

# Tasks

## 1. 既有設定庫與版本遷移

- [x] 1.1 以已有設定、編號及月份指標的 SQLite 與全新資料庫各跑一次遷移，回歸 T04–05 讀回及同 key 保存。
- [x] 1.2 依 API-REQ-003／004 建立工作、正常檢查點與最終結果的同範圍外鍵、唯一約束及月份查詢。

## 2. T18 工作輸入與兩輪保存

- [x] 2.1 實作同交易保存不可變輸入與冪等回應；用同 key 同／異內容、同月份兩工作空間及變更當前設定驗證回放與隔離。
- [x] 2.2 依 API-REQ-011 保存正常快照並於獨立驗證後發布最終結果；在最終交易中注入失敗，重啟後比對前版結果、當版檢查點及狀態。
- [x] 2.3 從儲存介面讀回同月兩版的設定、種子、證明前綴、工時、分量及來源；與 apply-month-backfill 的人工快照逐欄比對，記錄 T18 儲存證據。

## T18 儲存驗收證據

- **遷移與約束**：新增 `src/scheduling/schema_v2.sql`（migration v2，`runs` 與 `run_results` 含同範圍複合外鍵、一對一唯一約束、`ON DELETE RESTRICT`、狀態／結果一致性 `CHECK` 與歷史／狀態索引），實測舊版 v1 資料庫無損升級與全新資料庫初始化，T04–05 讀回與同 key 冪等回歸通過（`tests/test_run_versions.py`、`tests/test_configuration.py`）。
- **原子輸入、兩輪保存與中斷回滾**：新增 `src/scheduling/snapshots.py` 並將純資料快照模型集中於 `src/scheduling/domain.py`（子行程驗證 `repository` 與 `snapshots` 零 OR-Tools 傳遞相依，符合 D-API-01）。驗證缺漏排休確認、同 key 重播／異內容衝突、兩工作空間隔離、設定異動不可變性、獨立驗證拒絕竄改快照、終態不可變性，以及在 `publish_final_result` 交易內注入 `BEFORE UPDATE ON runs` 中斷並重開資料庫後，舊版甲完整、當版乙保留原輸入與正常檢查點且未進入已發布列表。
- **同月兩版逐欄比對**：同月兩版（不同排休與種子）經 `solve_full_month` 產出含非零回補、預排休追蹤、固定職務停開、剩餘缺額與精確分數十九分量之快照，寫入後重開 `Repository` 讀回反序列化，與 `NormalSnapshot`／`FinalSnapshot` 逐欄全等，並由資料庫紀錄重建 `MonthInput` 獨立重驗零違規。
- **測試結果**：`.venv/bin/python -m pytest tests --ignore=tests/browser --ignore=tests/test_environment.py -q` → **138 passed in 60.65s**；`openspec validate persist-run-versions --json` → `valid: true`；已完成獨立 `code-reviewer` 五軸審查並修補全數 Critical／Required／Optional／Nit 項目。

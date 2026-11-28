# Tasks

## 1. T20、T21、T23 的報告版本與附件

- [x] 1.1 由已驗證結果建立報告及範本唯一關聯，保存固定資料、HTML、PDF BLOB 與分開狀態，對既有設定與結果庫執行 migration。
- [x] 1.2 用同月兩個結果寫入可辨識的預製 HTML 與 PDF，重啟後以 reportId 比對資料來源與原始位元組；驗證越界及版本誤掛寫入失敗。

## 2. T22 寄送意圖保存

- [x] 2.1 連回指定 reportId 保存收件人、狀態及錯誤；測同 key 重試、同 key 異內容、兩個新意圖和 UNKNOWN 狀態的可追溯性。
- [x] 2.2 模擬產物寫入失敗與寄送失敗，核對求解成功、既有報告及其他版產物仍可讀回；保存 API-REQ-003／004／005／012 對照結果。

## T20–23 與 API-REQ-003／004／005／012 儲存驗收證據

- **遷移 v3 與結構約束**：新增 `src/scheduling/schema_v3.sql`（`reports` 與 `deliveries`，將大型 `data_json`/`html`/`pdf_bytes` 置於純量狀態欄之後以最佳化 SQLite 頁讀取；具備同工作空間複合外鍵、`UNIQUE(result_id, template_version)`、`ON DELETE RESTRICT`、雙向非空產物與錯誤物件 `CHECK`、寄送狀態／時間一致性 `CHECK` 及歷史索引），實測從既有 v1+v2 設定／結果庫無損升級與全新資料庫初始化（`tests/test_report_deliveries.py`）。
- **API-REQ-003／004（同月兩版報告、重啟讀回與越界隔離）**：以模組 `src/scheduling/report_store.py` 與 `src/scheduling/storage_common.py`（子行程驗證零 OR-Tools 依賴）為同月兩版已發布結果寫入可辨識預製 HTML 與二進位 PDF BLOB，重開 `Repository` 後依 `reportId` 逐位元組還原原始 PDF 與結果來源；驗證未發布結果拒絕建報、`expected_result_id` 版本誤掛拒絕、`READY` 產物與 `data_json` 不可變性、條件式 `expected_states` 領取保護及跨工作空間讀寫拒絕。
- **API-REQ-005（寄送意圖冪等與多意圖追溯）**：`create_delivery` 與 `idempotency_requests` 同交易提交，驗證同 key 同內容重播原 202 收據、同 key 異收件人或異 `reportId` 回 `IDEMPOTENCY_CONFLICT`、兩工作空間同 key 獨立成功、同報告多次明確意圖、收件人控制字元與長度防護、中斷交易回滾，以及 `QUEUED → SENDING → SENT / FAILED / UNKNOWN` 不可逆狀態機。
- **API-REQ-012（產物／寄送失敗隔離）**：模擬 PDF 產物失敗、HTML／PDF 同時失敗之局部復原、交易寫入中斷與寄送失敗，核對求解 `COMPLETED`/`SOLVED` 狀態、第一版原 PDF 與寄送紀錄完整，且重啟後第二版不混入第一版寄送紀錄。
- **測試與審查結果**：`.venv/bin/python -m pytest tests --ignore=tests/browser --ignore=tests/test_environment.py -q` → **146 passed in 96.44s**；`openspec validate persist-report-deliveries --json` → `valid: true`；已完成獨立 `code-reviewer` 五軸審查並修補全數 Required／Optional／Nit 項目。

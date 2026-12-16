# schedule-data Specification（Delta：報告快照契約精簡為 data 與 html）

## MODIFIED Requirements

### Requirement: DATA-REQ-008 凍結報告資料與 HTML 快照歸屬

系統 SHALL 以 `(result_id, template_version)` 保存凍結報告之 `data_json` 與列印友善 `html`，並保留既有 `reports` 表之 `pdf_state`／`pdf_bytes` 欄位維持舊資料庫向下相容；新建立之報告不再生產伺服器端 `pdf_bytes`，寄送紀錄維持嚴格歸屬所選 `report_id` 與工作空間。

#### Scenario: DATA-AC-008 重啟後讀回同版凍結 HTML 與對應寄送紀錄

- **WHEN** 同一月份先後保存兩版凍結 HTML 報告，管理者對第一版發起寄送後重啟服務
- **THEN** 依第一版 `report_id` 可讀回原始凍結 HTML、對應結果與該次寄送狀態，第二版不混入第一版寄送紀錄。

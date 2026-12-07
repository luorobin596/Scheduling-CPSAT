# clinic-acceptance-profile Specification（Delta：端到端追溯改為凍結 HTML 與表格式郵件）

## MODIFIED Requirements

### Requirement: 端到端版本追溯驗收口徑

診所驗收流程 SHALL 從保存的設定輸入一路追溯至正常／最終結果、凍結 HTML 網頁報告（含橫式列印與保色樣式）與受控表格式郵件內文，不要求伺服器端無頭瀏覽器 PDF 二進位產物。

#### Scenario: 診所月份完整追溯設定、班表、列印報告與郵件

- **WHEN** 以核准之診所月份設定執行完整排班、產生報告並發起寄送
- **THEN** 可逐項核對正常／最終工時、缺額、凍結 HTML 報告內 `@media print` 保色樣式與郵件表格內文皆指向同一版本。

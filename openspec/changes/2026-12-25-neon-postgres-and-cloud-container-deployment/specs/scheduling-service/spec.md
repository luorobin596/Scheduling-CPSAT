# Spec Delta

## ADDED Requirements

### Requirement: API-REQ-019 角色分離啟動模式與多 Worker 安全任務認領

服務 SHALL 支援透過環境變數 `SCHEDULING_ROLE` 選擇啟動角色：`all`（初期 5～20 間診所單容器同時提供 Web API 與背景求解執行器）、`web`（僅提供 HTTP API，不於行程內求解）或 `worker`（透過獨立 CLI 入口 `scheduling-worker` 專責求解並向資料庫安全認領工作）。PostgreSQL 任務認領 MUST 使用列級鎖定跳過（`FOR UPDATE SKIP LOCKED`），確保未來水平擴充多台 Worker 副本時同一筆排班工作絕不被重複執行。

#### Scenario: 雙 Worker 並行認領同一批排隊工作不重複執行

- **WHEN** PostgreSQL 佇列中存在兩筆待排班工作，兩個獨立 Worker 同時執行任務認領
- **THEN** 每個 Worker 各認領到不同的一筆工作並原子轉換為 `RUNNING`，不發生重複求解或狀態衝突。

#### Scenario: 單容器初期模式與獨立角色模式皆可啟動

- **WHEN** 系統以 `SCHEDULING_ROLE=all` 啟動（初期 5～20 間配置），或分別以 `SCHEDULING_ROLE=web` 與獨立 `scheduling-worker` 啟動
- **THEN** 兩種部署拓樸皆能正常處理設定保存、排班提交、進度查詢與報告檢視，且 `/readyz` 能正確回報對應角色之就緒狀態。

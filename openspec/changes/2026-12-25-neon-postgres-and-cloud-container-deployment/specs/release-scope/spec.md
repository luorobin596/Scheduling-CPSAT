# Spec Delta

## MODIFIED Requirements

### Requirement: FUT-008 網站容器環境（後續方案）

專案 SHALL 提供對齊單一同源部署拓樸（初期 5～20 間診所並預留 6.5 階段水平擴充邊界）的輕量化 Multi-stage `Dockerfile`（`< 450 MB`、非 root 執行、使用內建 Python 探測 `/healthz`）、`.dockerignore`、`docker-compose.yml`（應用容器禁公網暴露埠，附日誌輪替、記憶體上限與優雅停機寬限期）、`.env.example`、每日自動化加密 `pg_dump` 至外部物件儲存之備份腳本與發布／回滾手冊 `docs/release-runbook.md`。容器映像 MUST 依鎖檔重建且排除主機 `.venv`、`node_modules`、無頭瀏覽器與機密，僅保留建置階段於容器內產出之精簡 Runtime 虛擬環境。

#### Scenario: 規劃容器重建驗收

- **WHEN** 依專案 `Dockerfile`、`uv.lock`、`.nvmrc` 及 `web/package-lock.json` 建置容器映像
- **THEN** 映像體積小於 450 MB、排除主機 `.venv`、`node_modules`、Playwright／Chromium 與機密，僅保留建置產出之 Runtime 環境，以非 root 身分啟動並透過內建 Python 探針於 `/healthz` 回傳健康狀態，且通過 CI 映像漏洞掃描。

#### Scenario: 網站環境驗收

- **WHEN** 以 `docker-compose.yml`（應用僅對內網暴露並由 TLS 反向代理轉入、連接 PostgreSQL）重建容器並走完整排班、報告、帳號刪除與加密備份還原演練
- **THEN** 重建應用容器後已登入資料於 PostgreSQL 完整留存、訪客資料不落盤、每日加密 `pg_dump` 上傳物件儲存並完成一次實測 `pg_restore` 驗證、外部 5 分鐘 `/healthz` 告警已設定，且發布手冊涵蓋不可變映像 Tag、Expand/Contract 升級、三段式回滾與 `FUT-005` HTTPS 驗收檢查表。

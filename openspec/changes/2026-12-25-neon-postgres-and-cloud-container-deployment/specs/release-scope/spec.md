# Spec Delta

## MODIFIED Requirements

### Requirement: FUT-008 網站容器環境（後續方案）

專案 SHALL 提供對齊 [docs/cloud-deployment-cost.md](../../../docs/cloud-deployment-cost.md)（初期 5～20 間診所全雲端配置並預留擴展方案）的輕量化 Multi-stage `Dockerfile`、`.dockerignore`、`docker-compose.yml`、`.env.example` 與發布／回滾手冊 `docs/release-runbook.md`。容器映像 MUST 依 `uv.lock` 與 `web/package-lock.json` 建置、不含 Playwright／無頭 Chromium／中文字型／`.venv`／`node_modules` 或任何機密、以非 root 身分執行並內建健康探針；正式持久化資料改由託管 PostgreSQL（初期規劃為 Neon）承載，不依賴容器內暫存檔案系統。

#### Scenario: 規劃容器重建驗收

- **WHEN** 依專案 `Dockerfile`、`uv.lock` 及 `web/package-lock.json` 建置容器映像
- **THEN** 映像以鎖定版本驗證 Python、OR-Tools 與前端產物，不攜入主機 `.venv`、`node_modules`、Playwright／Chromium 或機密；容器無須 nvm、以非 root 身分啟動並於 `/healthz` 與 `/readyz` 回傳健康狀態。

#### Scenario: 網站環境驗收

- **WHEN** 以 `docker-compose.yml`（含 PostgreSQL 與反向代理範本）重建容器並走完整已登入與訪客排班、報告與帳號刪除流程
- **THEN** 核對重建應用容器後已登入資料於 PostgreSQL 仍完整存在、訪客資料不落盤、映像無機密、鎖檔可重建，且發布／回滾手冊涵蓋不可變版本 Tag、Expand/Contract 升級、Neon PITR 還原與訪客緊急降載程序（正式公開網域憑證仍依 `FUT-005` 驗收）。

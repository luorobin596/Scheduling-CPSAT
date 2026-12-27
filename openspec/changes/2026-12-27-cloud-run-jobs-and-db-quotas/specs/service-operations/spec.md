# Spec Delta

## ADDED Requirements

### Requirement: OPS-REQ-006 Cloud Run 無伺服器容器契約、內部角色隔離與防爆帳單運維

正式容器映像 SHALL 支援透過 `PORT` 環境變數綁定監聽埠（預設 `8000`），並依 `SCHEDULING_ROLE`（`web`、`solver_job`、`guest_worker`）分別啟動同源 Web API、單次批次求解 Job 或僅供內部 IAM 呼叫之同步訪客服務（維持映像 `< 450 MB` 且零重型雲端 SDK）。在 `cloud_run_job` 模式下，預設 `GET /readyz` SHALL 不因未啟動本地背景執行緒而報錯且維持零資料庫查詢；主站 CSP 僅於啟用 Turnstile 時放行 `challenges.cloudflare.com`。

#### Scenario: 單一容器映像依環境變數角色啟動同源 Web、求解 Job 或內部訪客服務

- **WHEN** 部署環境以同一份容器映像分別設定 `SCHEDULING_ROLE=web`（含自訂 `PORT=8080`）、`solver_job` 或 `guest_worker` 啟動
- **THEN** `web` 正確監聽 `0.0.0.0:8080` 並同源提供前端靜態檔與 API；`solver_job` 執行佇列有界排空後退出且不開啟 HTTP 伺服器；`guest_worker` 僅暴露內部同步求解端點且不建立任何資料庫連線。

#### Scenario: 雲端模式就緒探針零喚醒資料庫且 Turnstile CSP 僅於啟用時放行

- **WHEN** 系統處於 `cloud_run_job` 模式呼叫預設 `GET /readyz`，並分別在未設定與已設定 `CLOUDFLARE_TURNSTILE_SITE_KEY` 時載入 `/settings`
- **THEN** `GET /readyz` 在不觸發任何資料庫查詢的前提下回傳 `200 OK`；未啟用 Turnstile 時主站 CSP 不含第三方腳本網域，啟用後始放行 `https://challenges.cloudflare.com` 供人機驗證載入。

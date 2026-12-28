# 診所排班系統發布、備份與回滾手冊（Release Runbook）

Cloud Run 初次部署請從[零基礎上線指南](first-cloud-deployment.md)開始。下方 VPS 步驟僅供採用該架構的環境使用。

本手冊涵蓋 5～20 間診所初期對外上線（可無痛延伸至 100 間）之單一同源雲端部署拓樸、憑證隔離、防火牆與 Cloudflare `Full (Strict)`、不可變映像發布、Expand/Contract 資料庫遷移、每日加密異地備份與 `pg_restore` 必測演練、外部告警設定、三段式回滾劇本與 `FUT-005` HTTPS 上線驗收檢查表。

---

## 1. 部署架構與規模擴充路線

### 1.1 初期正式拓樸（5～20 間診所）

```text
使用者瀏覽器
  └─▶ Cloudflare Proxy（DNS / WAF / SSL Full (Strict) / 基本 DDoS 防護）
        └─▶ 亞太區 2 vCPU / 4 GB RAM VPS（新加坡／東京節點，雲端 Security Group 或 DOCKER-USER 限來源）
              └─▶ Caddy 2（Origin CA / TLS 終止、僅對公網開放 80/443、request_body <= 2MB）
                    └─▶ 單一 Docker 容器 app:8000（僅內網 172.28.0.0/24 expose，read_only、cap_drop ALL、非 root）
                          ├─ 同源提供 web/dist 與 /api/*
                          ├─ 單一 uvicorn worker + 純事件驅動 RunExecutor（閒置 0 SQL）
                          └─ 獨立子行程執行 CP-SAT 求解
                                └─▶ Neon Free PostgreSQL（pooled DATABASE_URL, min_size=0, max_idle=180, pool_timeout=5s）
                                    └─ 主機 cron 載入 .env.backup 以 DATABASE_URL_DIRECT 執行加密 pg_dump → Cloudflare R2（30 天 UTC 輪替，至少留 7 份）
```

### 1.2 規模擴充路線

| 階段 | 服務診所數 | 資料庫 | 運算與排班架構 | 升級觸發條件 |
|---|---|---|---|---|
| **初期試營運** | 5～20 間 | Neon Free（**100 CU-hours／月**，0.5 GB；歷史保留預設 **6 小時**，需於 Neon Console 手動調高至 **24 小時**） | 單台 4 GB VPS + 單容器（事件驅動、零空轉） | 起始配置 |
| **成長期** | 20～100 間 | 升級 **Neon Launch**（更長 PITR 7 天、更高 compute 額度） | 維持單一同源容器或升級 VPS 至 4 vCPU / 8 GB | Neon Free CU-hours 月用量達 **80%**、儲存接近 0.4 GB，或需 >24h PITR |
| **規模化（`PLAN.md` 6.5）** | 100 間以上 | Neon Launch / Scale（依併發調整連線池） | 拆分 `SCHEDULING_ROLE=web\|worker`、獨立 `scheduling-worker`、分散式 Worker Lease、Redis 訪客暫存與跨副本限流 | 單機排班排隊等待時間過長或需多副本高可用 |

---

## 2. 首次部署與不可變 Tag 發布流程

### 2.1 首次初始化（VPS）

1. 安裝 Docker Engine 與 Docker Compose plugin，於 VPS 建立 `/opt/clinic-scheduling`。
2. **嚴格拆分兩份環境變數檔（權限皆設 `chmod 600`）**：
   - 複製 [`.env.example`](../.env.example) 為 `/opt/clinic-scheduling/.env.app`（**僅掛進 `app` 容器，嚴禁放入 `AWS_*`／`R2_*`／`BACKUP_*`／`POSTGRES_*`**）：
     - `APP_IMAGE=ghcr.io/<owner>/clinic-scheduling:<immutable-tag>`
     - `DATABASE_URL`（Neon **pooler** endpoint，含 `?sslmode=require`）
     - `DATABASE_URL_DIRECT`（Neon **direct** endpoint，**HTTPS 正式環境且 `DATABASE_URL` 含 `-pooler.` 時為必填**）
     - `SCHEDULING_PUBLIC_ORIGIN=https://<正式網域>`
     - `SCHEDULING_SESSION_SECRET`（至少 32 bytes 隨機值：`python3 -c "import secrets; print(secrets.token_urlsafe(32))"`）
     - `SCHEDULING_COOKIE_SECURE=1`
     - `SCHEDULING_TRUSTED_PROXIES=172.28.0.0/24`（對應 `docker-compose.yml` 固定內網子網；**禁止 `*` 或 `/0`**）
     - `SCHEDULING_TRUST_CF_HEADER=1`（**僅**在雲端 Security Group / `DOCKER-USER` 已鎖定 80/443 僅允許 Cloudflare 官方 IP 連入時開啟）
     - `GOOGLE_CLIENT_ID`、`GOOGLE_CLIENT_SECRET`、`GOOGLE_REDIRECT_URI=https://<正式網域>/api/auth/google/callback`
     - `SCHEDULING_SUPPORT_EMAIL`（正式聯絡信箱，不可為 `.example`）
     - `SCHEDULING_READYZ_DEEP_TOKEN`（**HTTPS 正式環境必填**；未設時 `/readyz?deep=1` fail-closed 回 `403 READYZ_FORBIDDEN`）
     - 選用：`SENTRY_DSN`（注意預設映像**未預裝** `sentry-sdk`，啟用需另行安裝，否則啟動時僅印 warning 並停用回報）
   - 複製 [`.env.backup.example`](../.env.backup.example) 為 `/opt/clinic-scheduling/.env.backup`（**僅供主機 cron 載入，絕不掛入 `app` 容器**）。
3. 複製 `docker-compose.yml`、`Caddyfile` 與 `scripts/backup_pg_to_r2.sh` 至 `/opt/clinic-scheduling/`（`chmod +x scripts/backup_pg_to_r2.sh`）。
4. **防火牆與 Cloudflare SSL 設定（關鍵注意事項）**：
   - **Docker published ports 會繞過 UFW**：僅設 `ufw allow 80,443` **無法**限制 Cloudflare 以外 IP 直連容器埠。必須於**雲端供應商 Security Group**（或主機 `iptables` 的 `DOCKER-USER` 鏈）設定僅允許 Cloudflare 官方 IPv4/IPv6 CIDR 連入 `80/443`，並封鎖所有其他外部埠（`app:8000` 僅在容器內網 `expose`）。
   - **Cloudflare SSL 必設 `Full (Strict)`**：建議直接於 Cloudflare 控制台免費簽發 15 年 **Origin CA 憑證**，掛載至 Caddy 容器 `/etc/caddy/certs/origin.pem` 與 `origin.key` 並取消註解 `Caddyfile` 內的 `tls` 行（無需自編客製 `caddy-dns/cloudflare` 映像）。
5. **映像發布狀態說明**：**CI 目前僅建置並驗證 `clinic-scheduling:ci`，尚未自動推送至 GHCR。** 在完成 GHCR 推送工作流程前，須由授權環境以明確不可變 Tag 建置推送（如 `:sha-<short-sha>`）或於部署機建置標記後再啟動。

### 2.2 不可變映像 Tag 發布（Zero-Interruption Graceful Drain）

**禁止使用 `:latest` 覆寫上線**，每次發布必須更新 `.env.app` 內之 `APP_IMAGE` 為不可變 Git SHA 或版本 Tag（例如 `ghcr.io/<owner>/clinic-scheduling:v1.2.0` 或 `:sha-62a2617`）：

```bash
docker compose --env-file .env.app pull app
docker compose --env-file .env.app up -d --no-deps app
```

- 優雅停機預算階梯：`RunExecutor.stop(drain_timeout=60.0)`（強制結束階段 `<= 4.5s`，最壞 `64.5s`）`<` `uvicorn --timeout-graceful-shutdown 75` `<` `docker-compose.yml` `stop_grace_period: 85s`。
- 進入排空階段後，`POST /api/runs` 與 `POST /api/guest/runs` 會立即回傳 `503 SERVICE_DRAINING`（`Retry-After: 5`），避免訪客 RAM 工作在關機前被接收卻蒸發；已認領之進行中 CP-SAT 子行程則會在 60 秒內完成並發布結果。
- 發布後立即驗收：
  ```bash
  set -a && source .env.app && set +a
  docker compose --env-file .env.app ps
  curl -fsS "https://${APP_DOMAIN}/healthz"
  curl -fsS -H "Authorization: Bearer ${SCHEDULING_READYZ_DEEP_TOKEN}" "https://${APP_DOMAIN}/readyz?deep=1"
  ```

---

## 3. Expand / Contract 資料庫遷移規範

- 所有 PostgreSQL 遷移檔存放於 `src/scheduling/pg_migrations/`，以遞增編號命名（`0001_initial_v4.sql`、`0002_*.sql`）。
- 應用啟動時自動以 `DATABASE_URL_DIRECT` 取得交易級鎖（`SET LOCAL lock_timeout = '10s'`、`SET LOCAL statement_timeout = '60s'` ＋ `SELECT pg_advisory_xact_lock(...)`，對 `55P03` 有界重試）冪等套用未執行的遷移，交易結束自動釋放鎖。
- **破壞性結構變更必須採 Expand / Contract 兩階段**：
  1. **Expand**：先新增相容欄位／索引並雙寫（舊版與新版映像同時相容）。
  2. **Contract**：確認正式環境已穩定切換至新映像且無需回滾後，於下一個版本再移除舊欄位／舊約束。
- **逐位元等價紅線**：所有排班輸入、結果與報告快照 JSON 欄位一律使用 `TEXT`（搭配 `CHECK (col::json IS NOT NULL)`），**嚴禁改為 `JSONB`**，避免鍵重排破壞 Canonical SHA-256。

---

## 4. 每日加密 Cloudflare R2 備份與上線前 `pg_restore` 必測演練

> **為何不能只靠 Neon Free PITR**：Neon Free 歷史保留預設僅 **6 小時**（手動可調高至 **24 小時**），若誤刪或隔日才發現異常即無法復原，因此每日異地加密備份為上線必備項目。

### 4.1 自動化每日排程（VPS cron）

1. 於 VPS 安裝與 Neon **主版本對齊** 的 PostgreSQL 用戶端（例如 Neon 為 PG 16 則裝 `postgresql-client-16`；若為 PG 17 則裝 `postgresql-client-17`）、`awscli`（v2.23+ 腳本已自動匯出 `AWS_DEFAULT_REGION=auto` 與 R2 `when_required` checksum 相容設定）、`python3`、`curl` 與 `age`（或 `gpg`）。
2. 於 Cloudflare R2 建立私有 Bucket（建議設定 30 天 Object Lifecycle Rule 作為雙重保障），並產生僅具該 Bucket 讀寫權限的 API Token。
3. **離線保管解密私鑰**：`age` 私鑰（或 `gpg` 對稱密碼）**只存於離線密碼管理器**，主機 `.env.backup` 僅放 `age` 公鑰（`BACKUP_AGE_RECIPIENT`）。
4. 確認腳本已複製至 `/opt/clinic-scheduling/scripts/backup_pg_to_r2.sh` 且具執行權限後，設定 cron（每日台北時間凌晨 03:30 = UTC 19:30；**務必指定 `SHELL=/bin/bash`**）：
   ```cron
   SHELL=/bin/bash
   30 19 * * * set -a && source /opt/clinic-scheduling/.env.backup && set +a && /opt/clinic-scheduling/scripts/backup_pg_to_r2.sh >> /var/log/clinic-backup.log 2>&1
   ```
5. 腳本安全機制：
   - 拒絕 `-pooler.` 主機與 `< 7` 或非法之 `BACKUP_RETENTION_DAYS`；
   - 透過權限 `0600` 之臨時 `PGPASSFILE` ＋ `PG*` 環境變數執行 `pg_dump`（密碼與 DSN 絕不出現在 `ps aux`）；
   - 驗證非空且 `pg_restore --list` 可讀取；
   - 使用 `aws s3api list-objects-v2 --output json`（真 UTC `LastModified`）、檔名白名單並強制保留最新 **7** 份備份對；
   - `EXIT` trap 涵蓋所有異常路徑（含 `set -u` 與參數檢查失敗）發送 `BACKUP_ALERT_WEBHOOK_URL`；成功後 ping `BACKUP_HEARTBEAT_URL`（Dead-Man's Switch）。

### 4.2 上線前必測 `pg_restore` 演練步驟

正式對外開放前**必須實際走完一次完整還原演練**並留存紀錄：

1. 先停止應用寫入（演練時改對全新空資料庫操作；正式還原務必執行）：
   ```bash
   docker compose --env-file .env.app stop app
   ```
2. 準備一個**全新空白**的 PostgreSQL 資料庫（Neon 測試 Branch 或本機對齊主版本的 `postgres:16-alpine`）。
3. 從 R2 下載最新一份加密備份與 `.sha256` 檔並驗證雜湊：
   ```bash
   set -a && source /opt/clinic-scheduling/.env.backup && set +a
   aws s3 cp --endpoint-url "$R2_ENDPOINT_URL" "s3://${R2_BUCKET}/${R2_PREFIX}/<file>.dump.age" ./
   aws s3 cp --endpoint-url "$R2_ENDPOINT_URL" "s3://${R2_BUCKET}/${R2_PREFIX}/<file>.dump.age.sha256" ./
   sha256sum -c "<file>.dump.age.sha256"
   ```
4. 本地解密（私鑰取自離線密碼管理器，用完立即刪除）：
   ```bash
   age -d -i /path/to/offline-backup-key.txt -o ./restore.dump "<file>.dump.age"
   ```
5. 以原子交易模式執行 `pg_restore`（**對全新空 DB 還原，勿帶 `--clean` 覆蓋活庫**）：
   ```bash
   pg_restore --no-owner --no-acl --single-transaction --exit-on-error --dbname="$RESTORE_TEST_DB_URL" ./restore.dump
   ```
6. **查核全部 13 張資料表、`deliveries.seq` identity sequence 與 Canonical SHA-256 抽樣**：
   ```bash
   psql "$RESTORE_TEST_DB_URL" -v ON_ERROR_STOP=1 -c "
     SELECT version FROM schema_migrations ORDER BY version;
     SELECT 'workspaces' AS tbl, count(*) FROM workspaces
     UNION ALL SELECT 'users', count(*) FROM users
     UNION ALL SELECT 'auth_sessions', count(*) FROM auth_sessions
     UNION ALL SELECT 'clinic_settings', count(*) FROM clinic_settings
     UNION ALL SELECT 'monthly_leaves', count(*) FROM monthly_leaves
     UNION ALL SELECT 'configuration_versions', count(*) FROM configuration_versions
     UNION ALL SELECT 'configuration_heads', count(*) FROM configuration_heads
     UNION ALL SELECT 'staff_registry', count(*) FROM staff_registry
     UNION ALL SELECT 'idempotency_requests', count(*) FROM idempotency_requests
     UNION ALL SELECT 'runs', count(*) FROM runs
     UNION ALL SELECT 'run_results', count(*) FROM run_results
     UNION ALL SELECT 'reports', count(*) FROM reports
     UNION ALL SELECT 'deliveries', count(*) FROM deliveries;
     SELECT last_value, is_called FROM deliveries_seq_seq;
   "
   # 抽樣驗證 snapshot SHA-256 未因還原／編碼變動失真
   psql "$RESTORE_TEST_DB_URL" -c "SELECT id, normal_hash = encode(sha256(convert_to(normal_json, 'UTF8')), 'hex') AS normal_sha_ok, final_hash = encode(sha256(convert_to(final_json, 'UTF8')), 'hex') AS final_sha_ok FROM run_results WHERE final_json IS NOT NULL LIMIT 5;"
   ```
7. **鎖定與備份 schema 相容之 `APP_IMAGE` 寫入 `.env.app` 後再啟動**：
   > **警告**：應用啟動時會**自動執行尚未套用的 `pg_migrations/*.sql`** 並執行 `recover_runs_on_startup()`／`recover_reports_on_startup()`／`recover_deliveries_on_startup()`（會將 `RUNNING` 改為 `INTERRUPTED`、`SENDING` 改為 `UNKNOWN`）。因此務必確認 `.env.app` 內的 `APP_IMAGE` 與備份當下版本相容，再啟動並檢查 `/readyz?deep=1`。

---

## 5. 外部 5 分鐘 `/healthz` 存活告警設定

- 使用免費外部監控服務（如 **UptimeRobot** 或 **Healthchecks.io**）：
  - **監控目標**：`https://<正式網域>/healthz`
  - **週期**：每 **5 分鐘** 一次
  - **預期回應**：HTTP `200` 且本文含 `"status":"ok"`
  - **告警條件**：連續 **2 次** 失敗立即寄送電子郵件／Webhook 通知維運者
- 搭配 `BACKUP_HEARTBEAT_URL`（每日 24 小時＋2 小時寬限未收到 ping 即告警），確保備份 cron 靜默中斷能被即時發現。
- **紅線**：外部定時監控**絕對不可**指向 `/readyz?deep=1`，否則每 5 分鐘就會喚醒 Neon Free，導致自動休眠失效並耗盡 100 CU-hours 額度。

---

## 6. 三段式回滾劇本

### 情境 A：新版應用異常（前端或後端 Bug，資料庫結構相容）

目標恢復時間（RTO）：**< 2 分鐘**

1. 將 `.env.app` 內的 `APP_IMAGE` 改回前一個已知良好不可變 Tag。
2. 執行：
   ```bash
   docker compose --env-file .env.app pull app
   docker compose --env-file .env.app up -d --no-deps app
   curl -fsS "https://${APP_DOMAIN}/healthz"
   ```

（因前端 `web/dist` 與 FastAPI 同源封裝於同一映像，回退 Tag 即原子回退前後端。）

### 情境 B：資料庫誤刪、壞資料或錯誤遷移

1. 先停機止血：`docker compose --env-file .env.app stop app`。
2. **保留期內（Neon Free 預設 6h、手動調整後 ≤ 24h；Neon Launch 7 天）**：於 Neon Console 建立異常時間點之前的 Point-in-Time Restore Branch，核對 13 張表與 `deliveries_seq_seq` 無誤後，切換 `.env.app` 內 `DATABASE_URL`／`DATABASE_URL_DIRECT` 並鎖定相容 `APP_IMAGE` 再啟動。
3. **超過 Neon PITR 保留期**：依第 4.2 節步驟從 Cloudflare R2 取回最近正常加密備份，解密後以 `--single-transaction --exit-on-error` 還原至**全新空資料庫**，完成 13 張表＋`deliveries.seq` sequence＋Canonical SHA-256 抽樣查核，將相容 `APP_IMAGE` 與新 DB URL 寫入 `.env.app` 後再啟動（留意啟動會自動套用遷移與 `recover_*`）。

### 情境 C：異常訪客流量衝擊或運算資源吃緊

1. 優先於 Cloudflare 開啟 Rate Limiting / Under Attack Mode。
2. 設定 `GUEST_SCHEDULING_ENABLED=0` 並重新啟動服務或發布新 revision，確認訪客建單回 503、登入排班正常。必要時同步啟用 Cloudflare WAF 限流。
3. 確認 `docker stats` 記憶體維持在 `mem_limit: 3g` 安全水位內且日誌輪替正常運作。

---

Cloud Run 部署另依[部署手冊](cloud-run-deployment.md)檢查 IAM、排程備份與求解 Job 排空順序。

## 7. `FUT-005` HTTPS 正式上線驗收檢查表

正式網域啟用 HTTPS 後，逐項驗證並留存檢核結果：

- [ ] **Cloudflare SSL 與 Origin 憑證**：Cloudflare 設為 `Full (Strict)`，Caddy 使用有效憑證（建議免費 15 年 Cloudflare Origin CA），HTTP 轉 HTTPS 無循環。
- [ ] **防火牆繞過檢查（Security Group / `DOCKER-USER`）**：從非 Cloudflare 來源直連 VPS 公網 `80`/`443`/`8000` 均無法連通；`app:8000` 無公網暴露埠。
- [ ] **HTTPS 與 HSTS**：`https://<domain>/settings` 回應包含 `Strict-Transport-Security: max-age=31536000; includeSubDomains`、`X-Content-Type-Options: nosniff`、`X-Frame-Options: DENY` 與 `Content-Security-Policy`。
- [ ] **Cookie 安全屬性**：Google OAuth 登入完成後，`scheduling_session` 與 `scheduling_oauth_txn` Cookie 皆含 `HttpOnly; Secure; SameSite=Lax`。
- [ ] **Google OAuth 固定回調**：Google Cloud Console 已登記 `https://<domain>/api/auth/google/callback`，且 `GOOGLE_REDIRECT_URI` 與 `SCHEDULING_PUBLIC_ORIGIN` 完全一致；偽造 `X-Forwarded-Host` 不會改變導向網址。
- [ ] **真實客戶端 IP 與 Fail-Closed 同源防護**：經 Cloudflare + Caddy 轉送後，後端取得真實客戶端 IP（未被 `{remote_host}` 覆蓋）；無 `Origin`/`Referer` 或跨站 `Origin` 帶 Session Cookie 呼叫 `POST`/`PUT`/`DELETE /api/*` 確定性回 `403 ORIGIN_FORBIDDEN`。
- [ ] **`/readyz?deep=1` Fail-Closed**：未帶或帶錯 Token 呼叫 `https://<domain>/readyz?deep=1` 回 `403 READYZ_FORBIDDEN`；帶正確 `SCHEDULING_READYZ_DEEP_TOKEN` 回 `200`。
- [ ] **憑證隔離**：確認 `docker exec <app> env` 不包含 `AWS_*`、`R2_*`、`BACKUP_*`、`DATABASE_URL_DIRECT` 以外的備份金鑰或 `age` 私鑰。
- [ ] **資料持久化與訪客隔離**：登入建立診所設定與一版月班表，重啟 `app` 容器後資料與網頁報告完整留存；訪客模式排班與列印在資料庫零落盤。
- [ ] **帳號永久硬刪除**：測試帳號從右上角展開選單確認刪除後，PostgreSQL 13 張表零殘留，舊 Cookie 立刻回 `401`。
- [ ] **法律頁與正式聯絡信箱**：`/privacy`、`/terms` 與頁尾 `mailto:` 顯示真實 `SCHEDULING_SUPPORT_EMAIL`（非 `.example`）。
- [ ] **備份、Neon 保留期與告警就緒**：已在 Neon Console 將歷史保留調高至 24h、完成一次 R2 加密備份下載解密與 `pg_restore`（含 13 表與 SHA-256 查核）實測，且外部 5 分鐘 `/healthz` 監控與 `BACKUP_HEARTBEAT_URL` 已啟用。

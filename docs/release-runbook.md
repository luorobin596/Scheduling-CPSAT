# 診所排班系統發布、備份與回滾手冊（Release Runbook）

本手冊涵蓋 5～20 間診所初期對外上線（可無痛延伸至 100 間）之單一同源雲端部署拓樸、不可變映像發布、Expand/Contract 資料庫遷移、每日加密異地備份與 `pg_restore` 必測演練、外部告警設定、三段式回滾劇本與 `FUT-005` HTTPS 上線驗收檢查表。

---

## 1. 部署架構與規模擴充路線

### 1.1 初期正式拓樸（5～20 間診所）

```text
使用者瀏覽器
  └─▶ Cloudflare Proxy（DNS / WAF / 基本 DDoS 防護）
        └─▶ 亞太區 2 vCPU / 4 GB RAM VPS（新加坡／東京節點）
              └─▶ Caddy 2（TLS 終止、僅對公網開放 80/443）
                    └─▶ 單一 Docker 容器 app:8000（僅內網 expose，無公網 ports）
                          ├─ 同源提供 web/dist 與 /api/*
                          ├─ 單一 uvicorn worker + 純事件驅動 RunExecutor（閒置 0 SQL）
                          └─ 獨立子行程執行 CP-SAT 求解
                                └─▶ Neon Free PostgreSQL（pooled DATABASE_URL, min_size=0, max_idle=180）
                                    └─ 每日凌晨 DATABASE_URL_DIRECT pg_dump 加密 → Cloudflare R2（10 GB 免費，30 天輪替）
```

### 1.2 規模擴充路線

| 階段 | 服務診所數 | 資料庫 | 運算與排班架構 | 升級觸發條件 |
|---|---|---|---|---|
| **初期試營運** | 5～20 間 | Neon Free（190 compute-hours／月，0.5 GB） | 單台 4 GB VPS + 單容器（事件驅動、零空轉） | 起始配置 |
| **成長期** | 20～100 間 | 升級 **Neon Launch**（更長 PITR 7 天、更高 compute 額度） | 維持單一同源容器或升級 VPS 至 4 vCPU / 8 GB | Neon Free compute-hours 月用量達 **80%**、儲存接近 0.4 GB，或需 >24h PITR |
| **規模化（`PLAN.md` 6.5）** | 100 間以上 | Neon Launch / Scale（依併發調整連線池） | 拆分 `SCHEDULING_ROLE=web\|worker`、獨立 `scheduling-worker`、分散式 Worker Lease、Redis 訪客暫存與跨副本限流 | 單機排班排隊等待時間過長或需多副本高可用 |

---

## 2. 首次部署與不可變 Tag 發布流程

### 2.1 首次初始化（VPS）

1. 安裝 Docker Engine 與 Docker Compose plugin，於 VPS 建立 `/opt/clinic-scheduling`。
2. 複製 [`.env.example`](../.env.example) 為 `/opt/clinic-scheduling/.env`（權限 `chmod 600 .env`），填寫正式值：
   - `DATABASE_URL`（Neon **pooler** endpoint，含 `?sslmode=require`）
   - `DATABASE_URL_DIRECT`（Neon **direct** endpoint，供編號遷移與 `pg_dump` 使用）
   - `SCHEDULING_PUBLIC_ORIGIN=https://<正式網域>`
   - `SCHEDULING_SESSION_SECRET`（至少 32 bytes 隨機值：`python3 -c "import secrets; print(secrets.token_urlsafe(32))"`）
   - `SCHEDULING_COOKIE_SECURE=1`
   - `SCHEDULING_TRUSTED_PROXIES`（填入 Docker bridge CIDR；**禁止 `*` 或 `/0`**）
   - `SCHEDULING_TRUST_CF_HEADER=1`（僅在防火牆鎖定僅允許 Cloudflare IP 連入 80/443 時開啟）
   - `GOOGLE_CLIENT_ID`、`GOOGLE_CLIENT_SECRET`、`GOOGLE_REDIRECT_URI=https://<正式網域>/api/auth/google/callback`
   - `SCHEDULING_SUPPORT_EMAIL`（正式聯絡信箱，不可為 `.example`）
   - `SCHEDULING_READYZ_DEEP_TOKEN`（保護 `/readyz?deep=1` 不被外部重複打醒 Neon）
3. 複製 `docker-compose.yml` 與 `Caddyfile` 至 `/opt/clinic-scheduling/`。

### 2.2 不可變映像 Tag 發布（Zero-Interruption Graceful Drain）

**禁止使用 `:latest` 覆寫上線**，每次發布必須使用不可變 Git SHA 或版本 Tag（例如 `ghcr.io/<owner>/clinic-scheduling:v1.2.0` 或 `:sha-3dcd9af`）：

```bash
export APP_IMAGE="ghcr.io/<owner>/clinic-scheduling:<immutable-tag>"
docker compose pull app
docker compose up -d --no-deps app
```

- 容器收到 `SIGTERM` 時，`docker-compose.yml` 給予 `stop_grace_period: 75s`，`uvicorn` 以 `--timeout-graceful-shutdown 70` 觸發 lifespan 關閉，`RunExecutor.stop(drain_timeout=65.0)` 會停止認領新排班、讓正在執行的 CP-SAT 子行程正常完成並發布結果後再結束。
- 發布後立即驗收：
  ```bash
  docker compose ps
  curl -fsS "https://${APP_DOMAIN}/healthz"
  curl -fsS -H "Authorization: Bearer ${SCHEDULING_READYZ_DEEP_TOKEN}" "https://${APP_DOMAIN}/readyz?deep=1"
  ```

---

## 3. Expand / Contract 資料庫遷移規範

- 所有 PostgreSQL 遷移檔存放於 `src/scheduling/pg_migrations/`，以遞增編號命名（`0001_initial_v4.sql`、`0002_*.sql`）。
- 應用啟動時自動以 `DATABASE_URL_DIRECT` 取得交易級鎖（`SET LOCAL lock_timeout = '10s'` ＋ `SELECT pg_advisory_xact_lock(...)`）冪等套用未執行的遷移，交易結束自動釋放鎖。
- **破壞性結構變更必須採 Expand / Contract 兩階段**：
  1. **Expand**：先新增相容欄位／索引並雙寫（舊版與新版映像同時相容）。
  2. **Contract**：確認正式環境已穩定切換至新映像且無需回滾後，於下一個版本再移除舊欄位／舊約束。
- **逐位元等價紅線**：所有排班輸入、結果與報告快照 JSON 欄位一律使用 `TEXT`（搭配 `CHECK (col::json IS NOT NULL)`），**嚴禁改為 `JSONB`**，避免鍵重排破壞 Canonical SHA-256。

---

## 4. 每日加密 Cloudflare R2 備份與上線前 `pg_restore` 必測演練

> **為何不能只靠 Neon Free PITR**：Neon Free 歷史保留僅 ≤ 24 小時，若誤刪或隔日才發現異常即無法復原，因此每日異地加密備份為上線必備項目。

### 4.1 自動化每日排程（VPS systemd / cron）

1. 於 VPS 安裝 `postgresql-client-16`、`awscli` 與 `age`（或 `gpg`）。
2. 於 Cloudflare R2 建立私有 Bucket（建議設定 30 天 Object Lifecycle Rule 作為雙重保障），並產生僅具該 Bucket 讀寫權限的 API Token。
3. 設定 cron（每日台北時間凌晨 03:30 = UTC 19:30）：
   ```cron
   30 19 * * * set -a && . /opt/clinic-scheduling/.env && set +a && /opt/clinic-scheduling/scripts/backup_pg_to_r2.sh >> /var/log/clinic-backup.log 2>&1
   ```
4. `scripts/backup_pg_to_r2.sh` 會使用 `DATABASE_URL_DIRECT` 產出 `pg_dump --format=custom --no-owner --no-acl`，本地加密後上傳 R2（連同 `.sha256` 校驗檔）並自動清除逾 30 天舊備份；若失敗會透過 `BACKUP_ALERT_WEBHOOK_URL` 發出告警。

### 4.2 上線前必測 `pg_restore` 演練步驟

正式對外開放前**必須實際走完一次完整還原演練**並留存紀錄：

1. 準備一個全新的臨時 PostgreSQL 資料庫（Neon 測試 Branch 或本機 `postgres:16-alpine`）。
2. 從 R2 下載最新一份加密備份與 `.sha256` 檔並驗證雜湊：
   ```bash
   aws s3 cp --endpoint-url "$R2_ENDPOINT_URL" "s3://${R2_BUCKET}/${R2_PREFIX}/<file>.dump.age" ./restore.dump.age
   aws s3 cp --endpoint-url "$R2_ENDPOINT_URL" "s3://${R2_BUCKET}/${R2_PREFIX}/<file>.dump.age.sha256" ./restore.sha256
   sha256sum -c ./restore.sha256
   ```
3. 本地解密（私鑰存放於密碼管理器，**不可存於 VPS `.env`**）：
   ```bash
   age -d -i /path/to/offline-backup-key.txt -o ./restore.dump ./restore.dump.age
   ```
4. 執行 `pg_restore` 並查核資料表與快照雜湊完整性：
   ```bash
   pg_restore --no-owner --no-acl --clean --if-exists --dbname="$RESTORE_TEST_DB_URL" ./restore.dump
   psql "$RESTORE_TEST_DB_URL" -c "SELECT version FROM schema_migrations ORDER BY version;"
   psql "$RESTORE_TEST_DB_URL" -c "SELECT count(*) AS users FROM users; SELECT count(*) AS runs FROM runs; SELECT count(*) AS reports FROM reports;"
   ```
5. 將應用容器臨時指向 `$RESTORE_TEST_DB_URL`，確認 `/readyz?deep=1` 回 `200` 且既有診所設定與歷史月班表可正常讀回。

---

## 5. 外部 5 分鐘 `/healthz` 存活告警設定

- 使用免費外部監控服務（如 **UptimeRobot** 或 **Healthchecks.io**）：
  - **監控目標**：`https://<正式網域>/healthz`
  - **週期**：每 **5 分鐘** 一次
  - **預期回應**：HTTP `200` 且本文含 `"status":"ok"`
  - **告警條件**：連續 **2 次** 失敗立即寄送電子郵件／Webhook 通知維運者
- **紅線**：外部定時監控**絕對不可**指向 `/readyz?deep=1`，否則每 5 分鐘就會喚醒 Neon Free，導致自動休眠失效並耗盡 compute-hours 額度。`/readyz?deep=1` 僅供發布當下或人工故障排查時攜帶 `SCHEDULING_READYZ_DEEP_TOKEN` 呼叫。

---

## 6. 三段式回滾劇本

### 情境 A：新版應用異常（前端或後端 Bug，資料庫結構相容）

目標恢復時間（RTO）：**< 2 分鐘**

```bash
export APP_IMAGE="ghcr.io/<owner>/clinic-scheduling:<previous-good-tag>"
docker compose pull app
docker compose up -d --no-deps app
curl -fsS "https://${APP_DOMAIN}/healthz"
```

（因前端 `web/dist` 與 FastAPI 同源封裝於同一映像，回退 Tag 即原子回退前後端。）

### 情境 B：資料庫誤刪、壞資料或錯誤遷移

1. **24 小時內（Neon Free）或 7 天內（Neon Launch）**：於 Neon Console 建立異常時間點之前的 Point-in-Time Restore Branch，驗證資料無誤後切換 `DATABASE_URL`／`DATABASE_URL_DIRECT` 並重啟 `app` 容器。
2. **超過 Neon PITR 保留期**：依第 4.2 節從 Cloudflare R2 取出最近一次正常日期之加密備份，解密後 `pg_restore` 至全新資料庫，切回對應版本映像 Tag 並驗證 `/readyz?deep=1`。

### 情境 C：異常訪客流量衝擊或運算資源吃緊

1. 優先於 Cloudflare 開啟 Rate Limiting / Under Attack Mode。
2. 待 Change C 併入後可透過 `GUEST_SCHEDULING_ENABLED=0` 一鍵關閉訪客排班降載，優先保住已登入診所排班。
3. 確認 `docker stats` 記憶體維持在 `mem_limit: 3g` 安全水位內且日誌輪替正常運作。

---

## 7. `FUT-005` HTTPS 正式上線驗收檢查表

正式網域啟用 HTTPS 後，逐項驗證並留存檢核結果：

- [ ] **HTTPS 與 HSTS**：`https://<domain>/settings` 回應包含 `Strict-Transport-Security: max-age=31536000; includeSubDomains`、`X-Content-Type-Options: nosniff`、`X-Frame-Options: DENY` 與 `Content-Security-Policy`。
- [ ] **Cookie 安全屬性**：Google OAuth 登入完成後，`scheduling_session` 與 `scheduling_oauth_txn` Cookie 皆含 `HttpOnly; Secure; SameSite=Lax`。
- [ ] **Google OAuth 固定回調**：Google Cloud Console 已登記 `https://<domain>/api/auth/google/callback`，且 `GOOGLE_REDIRECT_URI` 與 `SCHEDULING_PUBLIC_ORIGIN` 完全一致；偽造 `X-Forwarded-Host` 不會改變導向網址。
- [ ] **Fail-Closed 同源防護**：無 `Origin`/`Referer` 或跨站 `Origin` 帶 Session Cookie 呼叫 `POST`/`PUT`/`DELETE /api/*` 確定性回 `403 ORIGIN_FORBIDDEN`。
- [ ] **單一同源與不暴露埠**：VPS 防火牆僅開放 `80`/`443`（`app:8000` 無法從公網直連）。
- [ ] **資料持久化與訪客隔離**：登入建立診所設定與一版月班表，重啟 `app` 容器後資料與網頁報告完整留存；訪客模式排班與列印在資料庫零落盤。
- [ ] **帳號永久硬刪除**：測試帳號從右上角展開選單確認刪除後，PostgreSQL 13 張表零殘留，舊 Cookie 立刻回 `401`。
- [ ] **法律頁與正式聯絡信箱**：`/privacy`、`/terms` 與頁尾 `mailto:` 顯示真實 `SCHEDULING_SUPPORT_EMAIL`（非 `.example`）。
- [ ] **備份與告警就緒**：已完成一次 R2 加密備份下載解密與 `pg_restore` 實測，且外部 5 分鐘 `/healthz` 監控告警已啟用。

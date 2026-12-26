# 雲端部署選型與月成本試算（移除後端 PDF 後）

本文件整理本系統於「**移除後端無頭 Chromium PDF 渲染、改由前端瀏覽器列印／另存 PDF**」（見 [2026-12-06-browser-print-pdf-report（已封存）](../openspec/changes/archive/2026-12-06-browser-print-pdf-report/proposal.md)）後，採「**Cloudflare Proxy（免費 CDN + WAF + HTTPS）→ 亞太區 VPS Caddy → 單一 Docker 容器（FastAPI 同源提供 `web/dist` 與 `/api/*`）＋ 託管 PostgreSQL**」全雲端單一同源架構的選型與各階段月成本估算。

> 匯率估算基準：`1 USD ≈ 32.5 TWD`。實際月費依各雲端廠商當期牌價、區域（台灣／日本／新加坡亞太節點）與月底尖峰併發量浮動；本文件屬於部署規劃與成本參考，不作為正式功能規格。

---

## 一、移除後端 PDF 與定案單一同源拓樸的架構效益

1. **容器映像檔與記憶體大幅瘦身**：
   - 不再安裝 Playwright、無頭 Chromium 與 Linux `fonts-noto-cjk` 中文字型，容器映像檔由約 1.5 GB 降至 **450 MB 以內**（考量 `ortools` 連帶安裝 `numpy`/`pandas` 之實際體積）。
   - 單次報告渲染改為純 Jinja2 HTML（耗時毫秒級、記憶體幾乎為零），不再出現單次轉檔飆升 300～800 MB RAM 的風險，運算資源可集中留給 OR-Tools CP-SAT 排班求解。
2. **單一同源拓樸（捨棄 Cloudflare Pages 拆分）**：
   - 前端與 `/api/*` 由同一個 FastAPI 容器同源提供，透過 `Cloudflare Proxy → VPS Caddy → 單一 Docker 容器` 交付，並對 `web/dist/assets/*` 設定長快取（`Cache-Control: public, max-age=31536000, immutable`）由 Cloudflare CDN 快取。
   - 避免靜態前端放 Pages 造成的 `/api/*` 路由分裂、繞過 FastAPI 全站 CSP／安全標頭、雙份前端建置漂移與破壞單一映像 Tag 原子回滾等問題。
3. **跨平台中文列印零伺服器字型成本**：
   - 凍結 HTML 報告使用系統繁體中文字型堆疊（`PingFang TC`, `Microsoft JhengHei`, `Noto Sans TC`）並內建 `@page { size: A4 landscape; margin: 10mm; }`、`print-color-adjust: exact` 與 `.no-print`，由使用者瀏覽器端直接輸出含底色的橫式中文 PDF；第一版對外上線預設關閉郵件寄送功能。

---

## 二、各階段月成本（亞太區單一同源 VPS ＋ 託管 PostgreSQL）

原則：**不自架本機伺服器**，5～100 間診所採 `Cloudflare Proxy（CDN + WAF + HTTPS）→ 亞太區 VPS（Caddy + 單一 Docker 容器）＋ 託管 PostgreSQL`；100 間以上再進入 6.5 拆分獨立 Web／Worker 副本與 Redis。

| 階段與診所規模 | 入口 CDN 與安全 | 網域 | 亞太區運算主機（Caddy + FastAPI + CP-SAT） | 資料庫（託管 PostgreSQL） | 備份與告警 | 預估月總成本 |
|---|---|---|---|---|---|---|
| **初期試營運（5～20 間）** | Cloudflare Proxy（免費 CDN + WAF + Rate Limiting + HTTPS） | Cloudflare Registrar `.com`（約 USD 10.44／年 ≈ NT$ 30／月） | 亞太區（新加坡／東京）2 vCPU / **4 GB RAM** VPS（如 Hetzner Singapore / DigitalOcean / Linode / Lightsail，約 USD 12～24） | **Neon Free**（0.5 GB、自動休眠秒醒；搭配事件驅動排程與 `min_size=0` 避免無故喚醒），**NT$ 0** | **每日加密 `pg_dump` → Cloudflare R2**（10 GB 免費）＋ 外部 5 分鐘 `/healthz` 告警（免費方案），**NT$ 0** | **約 NT$ 420～810／月**（USD 13～25） |
| **正式商轉（20～100 間）** | Cloudflare Free 或 Pro（USD 0～20） | 同上（約 NT$ 30／月） | 亞太區 4 vCPU / 8 GB RAM VPS（約 USD 24～48） | **Neon Launch**（約 USD 19，無自動休眠＋每日自動備份＋7 天 PITR）或同級託管 PG | 持續保留 R2 異地加密每日備份 ＋ 監控告警（USD 0～5） | **約 NT$ 1,450～3,000／月**（USD 44～92） |
| **規模化營運（100～1,000 間，6.5）** | Cloudflare Pro（USD 20，進階 WAF） | 同上（約 NT$ 30／月） | 拆分 `SCHEDULING_ROLE=web` 與獨立 `scheduling-worker` 副本＋Redis 佇列／訪客暫存（2～4 節點，USD 80～200） | 高可用託管 PostgreSQL（Neon Scale / AWS RDS / Cloud SQL 2–4 vCPU，USD 50～150） | R2 異地備份 ＋ 選配郵件服務（USD 10～30） | **約 NT$ 5,200～13,000／月**（USD 160～400，平均每間約 NT$ 5～13／月） |

> **為何初期選亞太區 4 GB RAM 而非 2 GB**：台灣診所使用者連線歐洲節點延遲偏高（>200 ms），選新加坡／東京節點延遲僅 35～60 ms；且 4 GB RAM 可為 OR-Tools CP-SAT 子行程、FastAPI 主行程與 Caddy 留足記憶體餘裕，搭配容器 `mem_limit` 避免 OOM。

---

## 三、免費資料庫方案選型、休眠管理與備份策略

| 服務 | 免費額度 | 優點 | 限制與注意 | 建議使用階段 |
|---|---|---|---|---|
| **Neon Free** | 0.5 GB 儲存、**100 CU-hours／月** | 自動休眠但有連線時**毫秒～1 秒自動喚醒**，免人工喚醒，適合低頻試營運 | **歷史保留預設 6 小時（需手動調高至 24 小時），不可當主備份**；應用層必須事件驅動無空轉輪詢、`min_size=0`，且不得由高頻健康檢查打 `SELECT 1`，否則數日即耗盡額度 | **5～20 間試營運首選** |
| **Supabase Free** | 500 MB 儲存 | 整合儀表板，開發快 | **連續 7 天無流量會自動暫停**，需手動喚醒 | 僅適合內部測試 |
| **同機自架 PostgreSQL** | 視主機硬碟（NT$ 0） | 零額外月費、同機低延遲 | 需自行維護資料庫升級與高可用 | 僅限極端預算考量 |

> **備份紅線**：Neon Free 的時間點還原（PITR）保留期短（預設 6 小時，手動可調至 24 小時），**絕不可當作唯一備份**；上線前必須完成「每日排程執行加密 `pg_dump` 上傳 Cloudflare R2」並實測一次 `pg_restore` 還原演練。一旦診所數超過 20 間或 Neon CU-hours 達月額度 80%，即升級至 **Neon Launch**。

---

## 四、對應上線開發順序

詳見 [PLAN.md](../PLAN.md) 的網站階段切片（6.1～6.5）：

1. **6.1（已完成並封存）**：移除後端 Chromium PDF，改為瀏覽器列印／另存 PDF（`FUT-010`）。
2. **6.2（已完成並封存）**：Google OAuth 2.0 登入、三層分離儲存與訪客零持久化模式（`FUT-007`）。
3. **6.3（Change A 已封存 + Change C 規劃中）**：帳號選單與硬刪除、OAuth Login CSRF 修補、`/privacy` `/terms`、預設關閉郵件、安全標頭／同源防護／探針（Change A）；登入優先佇列、`queueAhead` 忙線等待動畫與分層速率限制（Change C）。
4. **6.4（Change B 已封存）**：託管 PostgreSQL（初期 Neon Free＋每日 R2 加密備份）、輕量化 Multi-stage `Dockerfile`、單一同源 Caddy HTTPS 代理與發布／回滾手冊（`FUT-008`、`FUT-005`）。
5. **6.5（100+ 間規模化）**：導入 Redis 佇列／訪客暫存與獨立 CP-SAT Worker（`SCHEDULING_ROLE=web|worker`、`FOR UPDATE SKIP LOCKED`）水平擴充。

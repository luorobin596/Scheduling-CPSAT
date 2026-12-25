# 雲端部署選型與月成本試算（移除後端 PDF 後）

本文件整理本系統於「**移除後端無頭 Chromium PDF 渲染、改由前端瀏覽器列印／另存 PDF**」（見 [2026-12-06-browser-print-pdf-report](../openspec/changes/2026-12-06-browser-print-pdf-report/proposal.md)）後，採「**Cloudflare 前端入口與安全 ＋ 一般雲端運算主機 ＋ 託管 PostgreSQL**」全雲端架構的選型與各階段月成本估算。

> 匯率估算基準：`1 USD ≈ 32.5 TWD`。實際月費依各雲端廠商當期牌價、月底尖峰併發量與郵件發送量浮動；本文件屬於部署規劃與成本參考，不作為正式功能規格。

---

## 一、移除後端 PDF 後的成本結構變化

1. **容器映像檔與記憶體大幅瘦身**：
   - 不再安裝 Playwright、無頭 Chromium 與 Linux `fonts-noto-cjk` 中文字型，容器映像檔由約 1.5 GB 降至 300 MB 以內。
   - 單次報告渲染改為純 Jinja2 HTML（耗時毫秒級、記憶體幾乎為零），不再出現單次轉檔飆升 300～800 MB RAM 的風險，運算資源可集中留給 OR-Tools CP-SAT 排班求解。
2. **郵件流量與儲存大幅下降**：
   - 郵件寄送改為 `multipart/alternative`（純文字摘要＋表格式 HTML 內文），無 PDF 附件，郵件體積小且不需於資料庫長期保存大型 `pdf_bytes` BLOB。
3. **跨平台中文列印零伺服器字型成本**：
   - 凍結 HTML 報告使用系統繁體中文字型堆疊（`PingFang TC`, `Microsoft JhengHei`, `Noto Sans TC`）並內建 `@page { size: A4 landscape; margin: 10mm; }`、`print-color-adjust: exact` 與 `.no-print`，由使用者瀏覽器端直接輸出含底色的橫式中文 PDF。

---

## 二、拿掉後端 PDF 後的各階段月成本（全雲端＋一般雲端）

原則：**不自架本機伺服器**，前端靜態檔案、DNS、SSL 與 WAF 交給 Cloudflare，後端 FastAPI + OR-Tools CP-SAT 與 PostgreSQL 佈署於一般雲端。

| 階段與診所規模 | 前端入口與安全 | 網域 | 後端運算主機（FastAPI + CP-SAT） | 資料庫（PostgreSQL） | 郵件與備份 | 預估月總成本 |
|---|---|---|---|---|---|---|
| **初期試營運（5～20 間）** | Cloudflare Pages（免費，無限靜態流量＋全球 CDN＋HTTPS）＋ Cloudflare WAF／Rate Limiting 免費版 | Cloudflare Registrar `.com`（約 USD 10.44／年 ≈ NT$ 30／月） | 一般雲端 2 vCPU / 2～4 GB RAM（如 Hetzner CX22 約 €4.5，或 DO / Linode / GCP 約 USD 6～12） | **免費方案**：Neon Free（0.5 GB，自動休眠秒醒）或 Supabase Free（500 MB，7 天無流量會暫停），**NT$ 0** | Cloudflare R2（10 GB 免費）＋ Resend／SES 免費額度，**NT$ 0** | **約 NT$ 200～450／月**（USD 6～14） |
| **正式商轉（20～100 間）** | Cloudflare Pages（免費）＋ Cloudflare Free 或 Pro（USD 0～20） | 同上（約 NT$ 30／月） | 4 vCPU / 8 GB RAM（一般雲端 VPS 或 PaaS，如 Hetzner CX32／DO／Lightsail／Render，約 USD 15～48） | **託管付費方案**：Neon Launch（約 USD 19）或 Supabase Pro（USD 25，無自動休眠＋每日自動備份＋PITR） | R2 免費額度 ＋ Resend／Postmark／SES（USD 0～10） | **約 NT$ 1,100～2,600／月**（USD 35～80） |
| **規模化營運（100～1,000 間）** | Cloudflare Pages ＋ Cloudflare Pro（USD 20，含進階 WAF 與防禦） | 同上（約 NT$ 30／月） | API 伺服器與 CP-SAT Worker 分離＋Redis 任務佇列；因應月底最後 5 天排班尖峰，採 2～4 節點（4–8 vCPU）或自動擴縮（USD 80～200） | 高可用託管 PostgreSQL（Neon Scale / Supabase Pro＋Compute 升級 / AWS RDS / Cloud SQL 2–4 vCPU，USD 50～150） | R2 備份 ＋ 交易型郵件（SES／Resend，純 HTML 無 PDF 附件，USD 10～30） | **約 NT$ 5,200～13,000／月**（USD 160～400，平均每間約 NT$ 5～13／月） |

---

## 三、免費資料庫方案選型與升級時機

| 服務 | 免費額度 | 優點 | 限制與注意 | 建議使用階段 |
|---|---|---|---|---|
| **Neon Free** | 0.5 GB 儲存、190 compute-hours／月 | 自動休眠但有連線時**毫秒～1 秒自動喚醒**，不需人工喚醒，適合低頻試營運 | 超過 compute-hours 需升級；單點無高可用 | **5～20 間試營運首選** |
| **Supabase Free** | 500 MB 儲存、內建 Auth 與管理介面 | 整合認證與 Dashboard，開發快 | **連續 7 天無流量會自動暫停**，需手動喚醒 | 僅適合開發測試或有定時 keep-alive 的內部試用 |
| **同機自架 PostgreSQL** | 視主機硬碟而定（NT$ 0 額外費） | 零額外月費、同機低延遲 | 需自行設定 `pg_dump` 每日加密備份至 Cloudflare R2 與主機故障復原 | 預算極緊且具備基本維運能力時 |

> **升級門檻**：一旦進入正式付費商轉（>20 間診所或需要穩定 SLA），建議切換至 **Neon Launch / Supabase Pro / AWS RDS / Cloud SQL** 等含自動備份、無休眠與時間點復原（PITR）的託管方案。

---

## 四、對應上線開發順序

詳見 [PLAN.md](../PLAN.md) 的網站階段切片（6.1～6.5）：

1. **6.1（已完成）**：移除後端 Chromium PDF，改為瀏覽器列印／另存 PDF（對應 `FUT-009`）。
2. **6.2（已完成）**：Google OAuth 2.0 登入、三層分離儲存與訪客零持久化模式（`FUT-007`）。
3. **6.3**：輕量化 `Dockerfile`、健康檢查 `/healthz` 與 Cloudflare Pages＋API 反向代理接通（`FUT-008`）。
4. **6.4**：SQLite → 託管 PostgreSQL 遷移與公開 HTTPS／速率限制驗收（`FUT-005`）。
5. **6.5**：100 間以上診所前導入 Redis 佇列與獨立 CP-SAT Worker 水平擴充，應對月底排班尖峰。

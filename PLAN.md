# 本機第一版開發計畫

本版交付管理者可在本機使用的正職舒適公平型月排班。各階段以同一月份、同一版輸入可交給下一階段驗收為交付條件。下列順序適用於剩餘開發。T 編號、原需求對照與既有實測結果見[移交前的實作證據](openspec/changes/archive/2026-11-26-migrate-scheduling-specifications/implementation-evidence.md)。

| 階段與前置 | 依序交付的切片 | 進入下一階段的證據 |
|---|---|---|
| 1．後端排班計算 | ① 用人工月份輸入展開日曆、原始意願、固定班與有效政策（T04、T10–12 的運算部分）。② 推算容量、預排休並建立合法正常班，處理代班與停開（T13–15）。③ 在完整月份依十九順位求解，保存證明前綴與正常班結果（T02–03、T16）。④ 回補並由獨立驗證器重算兩階段指標（T17、T20 的計算部分）。 | 直接呼叫後端即可從輸入得到可核對的正常與最終快照，或具原因的失敗狀態。用小案例窮舉核對順位，再驗證完整週、零容量、停開及回補不足的月份。此階段可在記憶體中執行。 |
| 2．資料庫，承接已驗證快照 | ① 回歸 LOCAL 歸屬、完整設定、基底版本與冪等保存（T04–05）。② 保存工作、輸入、正常與最終結果及歷史版本（T18 的儲存部分）。③ 建立報告、附件及寄送與同版結果的關聯（T20–23 的儲存部分）。 | 新資料庫及已有設定的資料庫都可讀回指定版本。並行保存、重試及交易中斷不會留下半份結果；修改現行設定後，歷史輸入與結果仍可重建。 |
| 3．前端輸入及後端接口，承接版本保存 | ① 接通營業、職務、員工、固定班與一鍵保存（T05–09）。② 完成月份排休、衝突定位、缺漏確認與模式目標（T10–11）。③ 以選定設定發起工作，查詢進度與停止原因（T18 的執行與 HTTP 部分）。 | 瀏覽器可提交整份有效參數，後端可獨立拒絕衝突及過期確認。重送同一請求只產生一次工作，能查回與提交時一致的輸入版本。 |
| 4．前端班表與版本查閱，承接工作接口 | ① 依選定版本顯示當月日期、正兼職分組、各節職務、指派來源與停開；週班型指標沿用完整週口徑（T19）。② 顯示正常／最終報告、歷次結果及同版 PDF（T20–21、T23）。 | 用同月兩版核對畫面、歷史選取與下載；檢查雙向捲動、固定表頭、中文 PDF 分頁，以及回補前後數值。 |
| 5．系統整合，承接上述四階段 | ① 串起設定、求解、獨立驗證、交易、報告及選擇寄送（T18、T21–22）。② 演練工作中斷、重啟、報告失敗與寄送結果不明。③ 以核准診所參數跑完整月份與端到端驗收（T24）。 | 核對設定、班表、PDF、受控寄送附件皆屬選定版本，失敗後仍可查已有結果。執行後端回歸、瀏覽器流程及前端建置。診所員工、模板與當月資料補齊後才記錄實際診所驗收。 |

## 依交付項目開立的 OpenSpec changes

每列是一份可開始實作、單獨驗收及封存的提案。依表中前置交付推進，各階段交付條件見上表。正式能力規格保留共用的政策；實作任務與此次提議補充的驗收情境由各 change 管理，將測試證據與對應 T 編號記在該 change 的 tasks.md。涉及重試、工作復原與報告交付的工程設計沿用原審閱狀態，新增情境須隨該 change 審查及驗收後才併入正式規格。[正式規格](openspec/specs/) · [首次規格移交紀錄](openspec/changes/archive/2026-11-26-migrate-scheduling-specifications/review.md)

| 順序 | Change | 前置 | 此次可獨立核對的結果 |
|---|---|---|---|
| 1.1 | [展開月份輸入（已封存）](openspec/changes/archive/2026-11-27-expand-month-input/proposal.md) | 既有設定契約 | 人工月份能展開邊界週，產出本人指定班、制度容量、預排休候選及來源。 |
| 1.2 | [產生合法正常班（已封存）](openspec/changes/archive/2026-11-27-solve-legal-normal-month/proposal.md) | 1.1 | 從月輸入得到符合硬條件的正常班或可定位的原因，獨立驗證器能抓出竄改指派。 |
| 1.3 | [最佳化完整月份公平性（已封存）](openspec/changes/archive/2026-11-27-optimize-month-fairness/proposal.md) | 1.2 | 月模型給出十九順位及證明範圍；可窮舉案例能重現同一比較結果。 |
| 1.4 | [完成回補與最終班表（已封存）](openspec/changes/archive/2026-11-27-apply-month-backfill/proposal.md) | 1.3 | 雙節優先且逐次更新工時，能逐筆對回正常快照及未補休假。 |
| 2.1 | [保存工作與結果版本（已封存）](openspec/changes/archive/2026-11-28-persist-run-versions/proposal.md) | 1.4 | 同月兩版在 SQLite 重啟後仍可還原，中斷交易不產生半份結果。 |
| 2.2 | [保存報告與寄送關聯（已封存）](openspec/changes/archive/2026-11-28-persist-report-deliveries/proposal.md) | 2.1 | 用預製報告及附件驗證版本歸屬、狀態與跨工作空間拒絕。 |
| 3.1 | [提交月份設定（已封存）](openspec/changes/archive/2026-11-28-submit-month-settings/proposal.md) | 階段 2 完成 | 瀏覽器一次保存、讀回排休與模式，衝突可定位；營業、人力、人員與固定班沿用既有回歸。 |
| 3.2 | [執行已保存月份（已封存）](openspec/changes/archive/2026-11-28-execute-saved-month/proposal.md) | 3.1、2.1 | 缺漏名單綁定版本，確認後建立單一工作，可查進度、停止原因及中斷狀態。 |
| 4.1 | [回看歷次月班表（已封存）](openspec/changes/archive/2026-11-29-browse-version-schedules/proposal.md) | 3.2 | 兩個版本各自顯示當月日期、原員工、指派、職務色與缺額，兼職欄唯讀。 |
| 4.2 | [產生指定版本報告（已封存）](openspec/changes/archive/2026-11-29-render-version-reports/proposal.md) | 4.1、2.2 | 網頁與實際渲染的中文 PDF 引用同版，工時、週統計與缺額可交叉核對。 |
| 5.1 | [寄送指定報告（已封存）](openspec/changes/archive/2026-11-29-deliver-selected-report/proposal.md) | 4.2、2.2 | 受控郵件替身收到選定版的表格與附件，重試與結果不明可分辨。 |
| 5.2 | [驗收本機診所流程（已封存）](openspec/changes/archive/2026-11-30-accept-local-clinic-flow/proposal.md) | 5.1 與前述切片、[核准診所資料](docs/clinic-profile.md) | 人工資料驗證故障復原；實際月份（2026-12 雙情境）從設定到班表及附件皆具逐項驗收證據，並納入方案 A 回補週目標護欄。 |

**第一版本機驗收已完成（階段 1–5 全部 12 項切片皆已完成並封存）。** 各階段交付證據與 T 編號皆記錄於對應封存 change 的 `tasks.md`；正式能力規格見[正式規格](openspec/specs/)。

**第一版之後。** Google OAuth 2.0 登入、三層分離儲存（診所設定／當月排休／排班版本）與未登入訪客零持久化模式已透過 [2026-12-17-google-oauth-and-split-storage（已封存）](openspec/changes/archive/2026-12-17-google-oauth-and-split-storage/proposal.md) 實作。跨月延續排第二版；公開 HTTPS 代理驗收（FUT-005）、Docker 網站容器化（FUT-008）、儲存遷移、工時集中、兼職人工填班、員工自填排休及時數達標型各依原有核准狀態另立變更。[後續版本](openspec/specs/release-scope/spec.md)

## 雲端上線階段規劃（網站階段）

透過 [2026-12-06-browser-print-pdf-report（已封存）](openspec/changes/archive/2026-12-06-browser-print-pdf-report/proposal.md) 移除伺服器端無頭 Chromium 與中文字型後，後端容器與記憶體門檻大幅下降。各階段雲端選型（**單一同源拓樸**：Cloudflare Proxy → 亞太區 VPS Caddy → 單一 Docker 容器同源提供 `web/dist` 與 `/api/*`，搭配託管 PostgreSQL）與 5～20／20～100／100～1,000 間診所月成本試算詳見[雲端部署選型與月成本試算](docs/cloud-deployment-cost.md)。

| 順序 | 里程碑切片 | 前置 | 狀態與說明 |
|---|---|---|---|
| 6.1 | 移除後端 Chromium PDF，改為瀏覽器列印／另存 PDF（`FUT-010`） | 5.2 | **已完成（已封存）**。正式環境零 Playwright／Chromium 依賴，凍結 HTML 內建橫式 A4 列印樣式，郵件改為純表格式 HTML。 |
| 6.2 | Google OAuth 2.0 登入與三層分離儲存（`FUT-007`） | 5.2 | **已完成（已封存）**。依登入帳號隔離 `workspace_id`，並支援未登入訪客零持久化模式。 |
| 6.3 | 上線前帳號刪除、安全加固、維運與優先限流（Change A + Change C） | 6.1、6.2 | **Change A 已完成（已封存）**（[Change A](openspec/changes/archive/2026-12-25-prelaunch-account-deletion-security-and-ops/proposal.md)）；**Change C 已實作**（[優先排班佇列與速率限制](openspec/changes/2026-12-25-priority-scheduling-queue-and-rate-limits/proposal.md)）。帳號選單與硬刪除、OAuth Login CSRF 修補、`/privacy` `/terms`、預設關閉郵件、全站安全標頭／同源防護／`/healthz` `/readyz`、CI 漏洞掃描已落地；優先佇列、忙線等待動畫與速率限制已實作。
| 6.4 | Cloud Run Jobs 與資料庫配額（Change D） | 6.3 | [實作與驗證清單](openspec/changes/2026-12-27-cloud-run-jobs-and-db-quotas/tasks.md)，正式部署待 FUT-005 驗收。 | |
| 6.4 | 託管 PostgreSQL 遷移、單容器交付與發布／回滾手冊（Change B，`FUT-008`、`FUT-005`） | 6.3（Change A） | **已完成（已封存）**（[Change B](openspec/changes/archive/2026-12-25-neon-postgres-and-cloud-container-deployment/proposal.md)）。`PostgresRepository`（Neon pooled/direct、`TEXT` Canonical SHA-256 逐位元等價、編號遷移、事件驅動零空轉與優雅停機）、輕量化 Multi-stage `Dockerfile`（`< 450 MB`、非 root）、單一同源 `docker-compose.yml`＋`Caddyfile`、CI Postgres 16／Docker＋Trivy 驗證、每日加密 R2 備份腳本與 [發布／回滾手冊](docs/release-runbook.md) 皆已落地（`FUT-005` 待正式網域上線後依檢查表實測勾選）。 |
| 6.5 | 獨立求解 Worker 與 Redis 水平擴充（規模化，100+ 間） | 6.4 | 待實作。超過 100 間診所前，拆分 `SCHEDULING_ROLE=web\|worker`、`scheduling-worker` CLI、`FOR UPDATE SKIP LOCKED` 多 Worker 認領與 Redis 訪客暫存／跨副本限流，因應月底尖峰排班。 |

# Cloud Run 上線與成本控制

第一次使用 GCP、Neon 和 Cloudflare，請先讀[零基礎上線指南](first-cloud-deployment.md)。以下指令保留 Web 的 IAM 驗證。採用 Cloudflare Worker 時，依新手指南第 4～6 階段設定專用 Invoker 和公開網域，無須 Google 負載平衡器。

區域採 `asia-east1`。同一映像由 Web、私有訪客服務與求解 Job 共用。先在測試專案執行，完成下方 FUT-005 檢查才切換正式流量。備份使用獨立工具映像。

## 部署前

啟用 Cloud Run、Artifact Registry、Secret Manager、Cloud Scheduler API。準備已推送的映像 `IMAGE`（固定 digest）、`PROJECT`、HTTPS 網站來源 `ORIGIN`（不含尾斜線）、真實 `SUPPORT_EMAIL`、Google `CLIENT_ID` 和 Turnstile `SITE_KEY`。建立下列服務帳號。授予 Web 和求解帳號各自所需秘密的 Secret Accessor，訪客帳號不給資料庫、秘密或專案角色。資料庫須共用 PostgreSQL，`db-direct` 指向非 pooler，供啟動時套用只新增結構的遷移。先確認可從備份還原。

```bash
REGION=asia-east1
gcloud config set project "$PROJECT"
WEB=clinic-api@$PROJECT.iam.gserviceaccount.com
SOLVER=clinic-solver@$PROJECT.iam.gserviceaccount.com
GUEST=clinic-guest@$PROJECT.iam.gserviceaccount.com
DB='DATABASE_URL=db-pooled:latest,DATABASE_URL_DIRECT=db-direct:latest'

gcloud run jobs deploy clinic-solver --region "$REGION" --image "$IMAGE" \
  --service-account "$SOLVER" --cpu 1 --memory 2Gi --tasks 1 --parallelism 1 \
  --max-retries 0 --task-timeout 300s --set-secrets "$DB" \
  --set-env-vars "SCHEDULING_ROLE=solver_job,SCHEDULING_CLOUD_RUN_PROJECT=$PROJECT,SCHEDULING_CLOUD_RUN_REGION=$REGION,SCHEDULING_CLOUD_RUN_MAX_CONCURRENT_JOBS=2"
gcloud run deploy clinic-guest --region "$REGION" --image "$IMAGE" --no-allow-unauthenticated \
  --service-account "$GUEST" --min-instances 0 --max-instances 2 --concurrency 1 \
  --cpu 1 --memory 2Gi --timeout 75s --set-env-vars SCHEDULING_ROLE=guest_worker
gcloud run jobs add-iam-policy-binding clinic-solver --region "$REGION" \
  --member "serviceAccount:$WEB" --role roles/run.invoker
gcloud run jobs add-iam-policy-binding clinic-solver --region "$REGION" \
  --member "serviceAccount:$SOLVER" --role roles/run.invoker
gcloud run services add-iam-policy-binding clinic-guest --region "$REGION" \
  --member "serviceAccount:$WEB" --role roles/run.invoker
URL=$(gcloud run services describe clinic-guest --region "$REGION" --format='value(status.url)')
gcloud run deploy clinic-api --region "$REGION" --image "$IMAGE" --no-allow-unauthenticated \
  --service-account "$WEB" --min-instances 0 --max-instances 2 --cpu-throttling \
  --cpu 1 --memory 1Gi --timeout 95s \
  --set-secrets "$DB,SCHEDULING_SESSION_SECRET=session:latest,CLOUDFLARE_TURNSTILE_SECRET_KEY=turnstile:latest,GOOGLE_CLIENT_SECRET=oauth:latest" \
  --set-env-vars "SCHEDULING_ROLE=web,SCHEDULING_EXECUTOR_MODE=cloud_run_job,SCHEDULING_CLOUD_RUN_PROJECT=$PROJECT,SCHEDULING_GUEST_WORKER_URL=$URL,SCHEDULING_PUBLIC_ORIGIN=$ORIGIN,SCHEDULING_SUPPORT_EMAIL=$SUPPORT_EMAIL,GOOGLE_CLIENT_ID=$CLIENT_ID,GOOGLE_REDIRECT_URI=$ORIGIN/api/auth/google/callback,CLOUDFLARE_TURNSTILE_SITE_KEY=$SITE_KEY"
```

Cloud Run 自動注入 PORT。訪客端點只允許 Web 服務帳號以目標網址為 audience 呼叫。設定 Google 重新導向 URI 與 Turnstile 網域，限制來源站直接存取，避免繞過邊緣防護。不要讓多個 inline 執行器和 Job 共用進行中的佇列。

### 更新既有部署

- 先讓求解 Job 的服務帳號具備對 `clinic-solver` 的 Invoker 權限，並設定與 Web 一致的專案、區域、Job 名稱及並行上限。每批達到時間或筆數上限時，Job 會檢查佇列並預約下一批。續派 API 失敗會釋放預約並讓該次執行報錯。請監控失敗執行，必要時以 `gcloud run jobs execute clinic-solver --region "$REGION"` 補派。
- 兩把 Turnstile 金鑰必須同時填寫或同時留空。僅設定一把會導致啟動失敗。上方指令假設已啟用 Turnstile。
- SQLite v8 和 PostgreSQL 0003 會建立匿名去重表。切換舊版與新版時先暫停訪客送單，待舊請求完成後更新訪客服務和 Web，再恢復送單。新版私有端點要求 `Idempotency-Key`。
- 同一訪客分頁重送時應沿用原 key。原 Web 實例在記憶體保有回應時可重播。若收到 409 `GUEST_REQUEST_ALREADY_SUBMITTED`，請先檢查原分頁。明確重新開始會使用新 key 並另計額度。

## 四層成本控制

1. Cloudflare 單一 Rate Limit Rule 對每 IP 每 10 秒 5 次，條件為 `(http.request.method eq "POST" and http.request.uri.path in {"/api/runs" "/api/guest/runs"}) or starts_with(http.request.uri.path, "/api/auth/google/")`。另設 WAF 對非 TW 流量進行 Challenge，阻擋有異站 Referer 的排班寫入。測試 OAuth 回呼例外，避免誤擋。
2. 登入工作驗證 session。訪客先驗 Turnstile，預扣全站每日 30 次，忙線與轉發失敗退額。必要時設 `GUEST_SCHEDULING_ENABLED=0`。
3. 資料庫限制每工作空間 1 筆活躍工作、滑動 24 小時 10 次、台北曆月 40 次。排除系統異常和中斷。全站登入工作台北曆日 100 次。監看 429 與 503 的錯誤碼。
4. 依部署指令限制容器、時間和重試，資料庫協調最多 2 個求解工作。在 Cloud Billing → Budgets & alerts 設專案每月 USD 10，實際花費 10%、50%、100% 通知值班人員，分別為 USD 1、5、10。**預算通知不會自動停機**。異常時先停訪客，再封鎖新增排班，查 Cloud Run 執行紀錄與帳單。

## 每日加密備份

以含 Bash、相容 PostgreSQL 版本的 pg_dump / pg_restore、AWS CLI、Python、sha256sum、curl、age 與 scripts/backup_pg_to_r2.sh 的獨立映像建立 `clinic-backup` Job。入口執行該腳本。依 [.env.backup.example](../.env.backup.example) 設定 R2 端點、bucket、金鑰、DATABASE_URL_DIRECT 與 BACKUP_AGE_RECIPIENT。秘密透過 Secret Manager 注入，age 私鑰離線保存。保留 30 日。給排程帳號 `SCHEDULER_SA` 該 Job 的 roles/run.invoker。

```bash
gcloud scheduler jobs create http clinic-nightly --location "$REGION" \
  --schedule "0 3 * * *" --time-zone Asia/Taipei --http-method POST \
  --uri "https://run.googleapis.com/v2/projects/$PROJECT/locations/$REGION/jobs/clinic-backup:run" \
  --oauth-service-account-email "$SCHEDULER_SA" --message-body '{}'
```

確認 Job 成功、R2 加密檔與校驗碼齊全，依[發布手冊](release-runbook.md) 第 4 節在隔離資料庫實測解密與 pg_restore。

## FUT-005 驗收與回滾

- 驗證 TLS、同源 API、OAuth 登入／登出／刪帳、Secure Cookie、CSP、Turnstile、靜態快取與外部健康告警。未授權呼叫訪客服務應被 IAM 拒絕。
- 同時送出三個診所工作，驗證最多兩筆運算、擴容不中斷、孤兒租約回收、補派和凍結報告。訪客只留下匿名計數，分頁可檢視與列印。
- 演練配額、預算通知及備份還原。記錄 revision、映像 digest、測試時間與證據。回滾前停止新建單並排空 Job，再將流量切回前一相容 revision，保留新增欄位與資料表。切回 inline 時只啟用單一執行器。

# 第一次把診所排班系統部署到雲端

**第一次練習只做第 1～3 階段，用假員工資料。** 你會得到一個只有自己能開啟的測試網站。等你確認帳單、網域費用與資料保存地區，再決定是否公開。做完一段就核對「過關」，出現錯誤先停下，不要一次貼完整份文件。

| 階段 | 你要完成的事 | 可能開始付費的地方 |
|---|---|---|
| [1](#step1) | 設定帳務、通知和停機方法 | 綁付款方式，確認試用及升級條件 |
| [2](#step2) | 建立 Neon 資料庫 | 資料庫用量、儲存、跨區流量 |
| [3](#step3) | 用 Cloud Shell 發布私有測試站 | 映像儲存、秘密版本、運算及日誌 |
| [4](#step4) | 網域、Cloudflare DNS、HTTPS | 網域年費、Worker 方案、流量及選用的防護服務 |
| [5](#step5) | 用 Google 登入 | 留意 OAuth 審核需求 |
| [6](#step6) | 驗證訪客、限流、開放測試 | 網站流量、Cloudflare 方案 |
| [7](#step7) | 每天備份到 R2，試著還原一次 | 排程、備份運算、R2 容量與操作 |
| [8](#step8) | 驗收、監控、更新與回滾 | 監控、日誌與持續使用的資源 |

Google 帳號管理 GCP 專案。GitHub 保存程式，Artifact Registry 保存建好的容器映像。Cloud Run 用同一個映像啟動三個角色。Neon 保存登入診所的資料。Cloudflare 負責網站入口、訪客驗證及備份儲存。**選台灣運算區不保證資料庫、備份及日誌都在台灣**，使用真實名單前要確認各家資料處理條款與診所授權。

<a id="step1"></a>
## 1　先設預算，再建立服務

1. 用有雙重驗證的 Google 帳號登入 [Google Cloud 控制台](https://console.cloud.google.com/)。頂端選擇專案 → 新增專案，名稱可填 `clinic-scheduling-test`。記下系統產生的 **Project ID**，例如 `clinic-test-123456`。專案顯示名稱和純數字編號都不能代替它。
2. 到[帳單](https://console.cloud.google.com/billing)建立或選擇帳單帳戶，確認幣別、付款方式與試用條款，再將新專案連結到它。組織帳號若無法操作，請帳務管理者協助，避免改動其他專案。
3. 帳單 → 預算與快訊 → 建立預算。範圍只選新專案、所有服務、每月、指定金額。美元帳戶可先設 10 美元，實際費用門檻填 10%、50%、100%，分別對應 1、5、10 美元。其他幣別用自己接受的當地金額。啟用帳務管理員電郵通知，確認你能收到，或加上已驗證的電郵通知管道。若想及早看見折抵前用量，檢查抵免額選項。
4. **預算只通知，可能延遲，不會自動停機。** GCP 不會統計 Neon、Cloudflare 或網域帳單。另到各平台 Billing 看用量及自動續約。先看 [Cloud Run 計價](https://cloud.google.com/run/pricing)、[網路計價](https://cloud.google.com/vpc/network-pricing)、[試算器](https://cloud.google.com/products/calculator)。本指南將 Web 與訪客服務最小實例設 0、最大各 2，Job 每次 1 個任務、300 秒、零自動重試。限制可降低風險，仍可能有費用。

### 先收藏這一段，異常時從這裡開始

- **只暫停訪客**。在 Cloud Run → Services → clinic-api → Edit & deploy new revision → Variables & Secrets，把 `GUEST_SCHEDULING_ENABLED` 改為 `0`，發布後確認訪客排班收到 503。登入排班仍可用。
- **暫停所有外部請求**。在 Cloudflare 對排班主機暫時 Block。到 Cloud Run → clinic-api → Permissions 撤銷 clinic-edge 的 Cloud Run Invoker，維持 IAM 驗證。用無痕視窗確認正式入口及 run.app 均無法匿名取得班表。恢復時重做第 4.4 節最後的 Invoker 授權，確認防護再解除 Block。
- **停止持續運算**。Cloud Run → Jobs → clinic-solver → Executions，取消仍在跑的執行。必要時先撤銷下方 Web 和 Solver 對該 Job 的 Invoker，防止續派。Cloud Scheduler 可暫停排程，注意這會停止新備份。記下原權限與時間，恢復時先還原權限再檢查排隊工作。
- **不再練習**。先確認備份可還原。從帳單 → 報表依服務檢查，尤其是映像和秘密，並停用 Worker 與其網域。若是完全獨立且無需保留的練習專案，可到 IAM 與管理 → 管理資源 → 選取該專案 → 關閉，核對 ID 才確認。這會影響整個專案。Neon、R2、網域續約要分別處理。停用網站後仍可能收到先前用量的帳單。

### 開啟 Cloud Shell

點控制台右上角 `>_`，授權後看到命令列。下方灰框是 Bash 指令。每次重開終端，重新執行變數區，使用自己記下的值。把範例專案 ID、網域和信箱換成自己的。沒有網域時先保留範例 HOST，第 4 階段再換。**不要把密碼貼到指令、聊天、GitHub 或截圖。**

```bash
export PROJECT='clinic-test-123456'
export REGION='asia-east1'
export HOST='schedule.example.com'
export SUPPORT='you@example.com'
export WEB="clinic-api@$PROJECT.iam.gserviceaccount.com"
export SOLVER="clinic-solver@$PROJECT.iam.gserviceaccount.com"
export GUEST="clinic-guest@$PROJECT.iam.gserviceaccount.com"
export BACKUP="clinic-backup@$PROJECT.iam.gserviceaccount.com"
export TIMER="clinic-timer@$PROJECT.iam.gserviceaccount.com"
export REGISTRY="$REGION-docker.pkg.dev/$PROJECT/clinic"
gcloud config set project "$PROJECT"
gcloud auth list --filter=status:ACTIVE
gcloud config get-value project
gcloud billing projects describe "$PROJECT" --format='value(billingEnabled)'
```

**過關**　看見自己的帳號、正確專案 ID、True，並能在預算清單看見剛才的設定。若顯示 False，回帳單確認連結。若出現 PERMISSION_DENIED，先核對帳號和專案，請管理者補必要權限。以下假設你能在自己的新專案建立服務、授予 IAM 權限及使用服務帳號。

<a id="step2"></a>
## 2　建立 Neon PostgreSQL

1. 到 [Neon](https://console.neon.tech/) 註冊 → New Project。名稱填 `clinic-test`，先選可接受的方案和鄰近且合規的區域。可選時使用 PostgreSQL 16，否則記下實際主版本，第 7 階段須匹配。啟用閒置休眠，先不要升級方案。
2. Dashboard → Connect。選定同一個分支、資料庫和角色，格式選 PostgreSQL 連線字串。開啟 Connection pooling，複製含 `-pooler` 的整條網址到密碼管理器，命名為 `db-pooled`。再關閉 pooling，複製直連版本為 `db-direct`。保留 TLS 參數，通常含 `sslmode=require`。不要複製 `psql`、引號或變數名稱。
3. 在 Neon → SQL Editor 執行 `SELECT current_database(), current_user, version();`。確認庫名、帳號及版本。若看不到資料，先檢查所選分支。新版應用啟動會利用直連自動建表，無須手動貼入遷移 SQL。

**過關**　兩份網址指向同一資料庫，只有連線方式不同。連線字串含密碼，若外洩要在 Neon 重設並同步更新兩份秘密。

<a id="step3"></a>
## 3　建置與私有測試

### 3.1 啟用功能，建立服務帳號

服務帳號是程式在 Google 裡使用的身分，不用下載 JSON 金鑰。以下建立命令只做一次，重開終端後若已存在就先到控制台核對，不要重建。

```bash
gcloud services enable run.googleapis.com artifactregistry.googleapis.com \
  secretmanager.googleapis.com iam.googleapis.com cloudscheduler.googleapis.com
gcloud artifacts repositories create clinic --repository-format=docker --location="$REGION"
for account in clinic-api clinic-solver clinic-guest clinic-backup clinic-timer; do
  gcloud iam service-accounts create "$account" --display-name="$account"
done
gcloud iam service-accounts list
```

### 3.2 存放密碼

以下兩個函式在每次重新開啟 Shell 時需再貼一次。第一個函式會等待你貼上秘密再按 Enter，輸入時不顯示字元。第二個只讓指定帳號讀取特定秘密。

```bash
create_clinic_secret() {
  local value
  read -rsp "貼上 $1 的值並按 Enter " value
  echo
  test -n "$value" || return 1
  printf '%s' "$value" | gcloud secrets create "$1" --replication-policy=automatic --data-file=-
}
grant_clinic_secret() {
  gcloud secrets add-iam-policy-binding "$1" --member="serviceAccount:$2" \
    --role=roles/secretmanager.secretAccessor --quiet >/dev/null
}
```

以下兩行**分開執行**，每次依提示貼入第 2 階段保存的相應網址。

```bash
create_clinic_secret db-pooled
```

```bash
create_clinic_secret db-direct
```

產生保護登入工作階段的隨機值，再授權。訪客服務不給資料庫權限。

```bash
openssl rand -hex 32 | tr -d '\n' | gcloud secrets create session --replication-policy=automatic --data-file=-
for identity in "$WEB" "$SOLVER"; do
  grant_clinic_secret db-pooled "$identity"
  grant_clinic_secret db-direct "$identity"
done
grant_clinic_secret session "$WEB"
gcloud secrets list
```

在 [Secret Manager](https://console.cloud.google.com/security/secret-manager) 應有三個名稱，各有已啟用的版本 1。若填錯，到秘密頁新增版本，下方指令的 `:1` 也要換成新版本。不要在終端印出秘密值。

### 3.3 取得程式，製作可執行的映像

在 Cloud Shell 輸入 `gh auth login`，選 GitHub.com → HTTPS → 瀏覽器登入，確認在官方頁面授權本人帳號。僅在你有原始碼讀取權時操作。若沒有 gh，可從 GitHub 下載已合併的 main ZIP，用 Cloud Shell 選單 Upload 後解壓縮，進入含 Dockerfile 的目錄，下面 TAG 改用手動指定的唯一版本名稱。

```bash
gh repo clone luorobin596/Scheduling-CPSAT
cd Scheduling-CPSAT
git switch main
git status -sb
```

確認工作目錄乾淨，沒有任何機密檔。建置時需能連到套件與映像倉庫，可能耗時數分鐘。

```bash
export TAG=$(git rev-parse --short=12 HEAD)
gcloud auth configure-docker "$REGION-docker.pkg.dev" --quiet
docker build --platform linux/amd64 -t "$REGISTRY/app:$TAG" . &&
docker push "$REGISTRY/app:$TAG"
```

推送成功後取出固定版本的映像位址。把 IMAGE 和 TAG 記在私人部署紀錄，下一次開 Shell 可直接重新設定。

```bash
export IMAGE=$(gcloud artifacts docker images describe "$REGISTRY/app:$TAG" --format='value(image_summary.fully_qualified_digest)')
echo "$IMAGE"
```

**過關**　位址含 `@sha256:` 及一長串字元。若空白，從 Artifact Registry → clinic → app 核對版本並複製含摘要的完整路徑。若 Docker 空間不足，先用 `docker system df` 檢查，避免刪除別人的映像。

### 3.4 發布三個角色

下方 DB 只包含秘密名稱與版本。跨 Shell 操作時也要重設 DB 和 IMAGE。先部署兩個私有求解角色，再部署網站。

```bash
export DB='DATABASE_URL=db-pooled:1,DATABASE_URL_DIRECT=db-direct:1'
gcloud run jobs deploy clinic-solver --region "$REGION" --image "$IMAGE" \
  --service-account "$SOLVER" --cpu 1 --memory 2Gi --tasks 1 --parallelism 1 \
  --max-retries 0 --task-timeout 300s --set-secrets "$DB" \
  --set-env-vars "SCHEDULING_ROLE=solver_job,SCHEDULING_CLOUD_RUN_PROJECT=$PROJECT,SCHEDULING_CLOUD_RUN_REGION=$REGION,SCHEDULING_CLOUD_RUN_MAX_CONCURRENT_JOBS=2"
gcloud run deploy clinic-guest --region "$REGION" --image "$IMAGE" --no-allow-unauthenticated \
  --service-account "$GUEST" --min-instances 0 --max-instances 2 --concurrency 1 \
  --cpu 1 --memory 2Gi --timeout 75s --set-env-vars SCHEDULING_ROLE=guest_worker
for identity in "$WEB" "$SOLVER"; do
  gcloud run jobs add-iam-policy-binding clinic-solver --region "$REGION" \
    --member "serviceAccount:$identity" --role roles/run.invoker
done
gcloud run services add-iam-policy-binding clinic-guest --region "$REGION" \
  --member "serviceAccount:$WEB" --role roles/run.invoker
export GUEST_URL=$(gcloud run services describe clinic-guest --region "$REGION" --format='value(status.url)')
echo "$GUEST_URL"
```

確認 GUEST_URL 是以 https 開頭的 run.app 網址。把 SUPPORT 設為你收得到信的真實客服信箱。先關閉訪客排班，暫不開放匿名存取。

```bash
gcloud run deploy clinic-api --region "$REGION" --image "$IMAGE" --no-allow-unauthenticated \
  --service-account "$WEB" --min-instances 0 --max-instances 2 --cpu-throttling \
  --cpu 1 --memory 1Gi --timeout 95s --set-secrets "$DB,SCHEDULING_SESSION_SECRET=session:1" \
  --set-env-vars "SCHEDULING_ROLE=web,SCHEDULING_EXECUTOR_MODE=cloud_run_job,SCHEDULING_CLOUD_RUN_PROJECT=$PROJECT,SCHEDULING_GUEST_WORKER_URL=$GUEST_URL,SCHEDULING_SUPPORT_EMAIL=$SUPPORT,GUEST_SCHEDULING_ENABLED=0"
export API_URL=$(gcloud run services describe clinic-api --region "$REGION" --format='value(status.url)')
curl -fsS -H "Authorization: Bearer $(gcloud auth print-identity-token)" "$API_URL/readyz"
curl -s -o /dev/null -w '%{http_code}\n' "$GUEST_URL/healthz"
```

**過關**　第一個回應含 ready，第二個未帶身分應被拒絕（通常 403）。Neon SQL Editor 執行 `SELECT max(version) FROM schema_migrations;`，目前 PostgreSQL 應至少為 3。若 Web 無法啟動，去 Cloud Run → clinic-api → Logs 查看首個錯誤。檢查秘密版本、權限、資料庫直連及使用者是否有建表權。IAM 剛設定可能需要等待。

預覽首頁可執行下列指令，再點 Cloud Shell 右上 Web Preview → Preview on port 8080。結束按 Ctrl+C。直接在一般瀏覽器開私有 run.app 網址被拒絕是預期行為。

```bash
gcloud run services proxy clinic-api --region "$REGION" --port 8080
```

**可以在此暫停。** 先看次日帳單，記下 PROJECT、REGION、TAG、IMAGE、API_URL、GUEST_URL 和秘密版本。不要把身分權杖寫進筆記。

<a id="step4"></a>
## 4　自己的網域與 HTTPS

本階段使用 Cloudflare Workers，無須額外購買 Google 負載平衡器。先讀第 4.2 節的限制再購買網域。

### 4.1 網域與 DNS

1. 在 [Cloudflare](https://dash.cloudflare.com/) 建立帳號、啟用雙重驗證。沒有網域時到 Domain Registration → Register Domains 查詢並比較首年、續約及稅費，確認後購買。若已有網域，點 Add a domain 輸入根網域。使用其他註冊商時，先備份並核對原網站、MX、TXT 等紀錄，再依精靈處理 DNSSEC 和更換名稱伺服器，避免中斷信箱。
2. 等狀態 Active。以下以 `schedule.你的網域` 為主機名稱，更新第 1 階段 HOST，只填主機名，不加 https 或斜線。避免使用已營運的主機名。先確認 `echo "$PROJECT $REGION $HOST"`。

### 4.2 費用及適用條件

本路線是 **瀏覽器 → Cloudflare Worker → 需要 Google IAM 驗證的 clinic-api**。只有網站入口用 Worker，求解與備份沿用 Cloud Run。無須建立 Google 負載平衡器、保留 IP、Cloud Armor 或 Google 網域對應。網域續約、Google 運算與流量、Neon、R2 仍各自計費。若先前已建立其他入口，改用 Worker 不會自動停止其費用。

| 要核對的項目 | 怎麼判斷 |
|---|---|
| [Workers Free 限制](https://developers.cloudflare.com/workers/platform/limits/) | 帳號合計每日 100,000 個 Worker 請求，台北時間 08:00 重置。每次 10 ms CPU。超額可能回 1027，CPU 超時可能回 1102。 |
| 實際用量 | 首頁、JS、CSS、登入、每次進度輪詢都算。每 5 分鐘單一地點探測一次即每日 288 次。假如每日 500 次造訪，每次 20 個請求，另有 100 筆各輪詢 75 次，加上單點探測共 17,788 次。這是例子，未計其他網站、機器人及重試。 |
| 同步求解 | 等待 fetch 不計入 CPU，HTTP 觸發的 Worker 在用戶保持連線時沒有固定的整體執行時長上限。訪客求解預算 45 秒、Web 等待訪客服務及訪客容器請求上限各 75 秒、Web 容器請求上限 95 秒。冷啟動、其他代理逾時、網路中斷仍可能造成失敗。Worker 不解析報告、不自動重送 POST。 |
| [方案價格](https://developers.cloudflare.com/workers/platform/pricing/) | 若你的帳戶支援以下功能且在 Free 額度內，可省下額外入口月費。Workers Paid 最低每月 USD 5，另有超額費。Cloudflare 網域方案與 Workers 計費分開，升級前先看自己的訂閱。 |

**先判斷能否使用。** 本指南採用 Cloudflare [聯邦憑證綁定（Beta）](https://developers.cloudflare.com/workers/configuration/federated-credentials/google-cloud/#call-a-private-cloud-run-service)。Google 只信任指定的已部署 Worker，Cloudflare 代為附加短效身分權杖，無須下載服務帳號私鑰。先在測試專案驗證帳戶支援、費用及穩定性。若帳戶不支援、組織禁止外部身分、或正式服務不能使用 Beta，停留在第 3 階段。請勿為排錯而授予 allUsers、關閉 IAM 或直接將 CNAME 指向 run.app。

### 4.3 建立一個暫不對外服務的 Worker

1. 到 Cloudflare 帳戶首頁複製 32 字元的 Account ID，注意不要複製 Zone ID。My Profile → API Tokens → Create Token，使用 Edit Cloudflare Workers 範本，範圍限本帳號和指定網域，確認有 Workers Scripts 編輯、Workers Routes 編輯與 Zone 讀取權限。設短期限。這是部署者的令牌，不能寫入 Worker 程式或設定。只讓信任的人有發布權限，發布者可以變更代理行為。
2. 回 Cloud Shell，重開時先執行第 1 階段的變數區，確認 HOST 是自己的完整主機名稱。以下在專案以外操作，需有 Node.js 22 或 24。每次重新開啟終端需重新設定下列變數。不要刪除後重建同名 Worker，Google 信任的是首次發布時的 ID。

```bash
export CLOUDFLARE_ACCOUNT_ID='換成你的帳戶ID'
export EDGE="clinic-edge@$PROJECT.iam.gserviceaccount.com"
export NUMBER=$(gcloud projects describe "$PROJECT" --format='value(projectNumber)')
export API_URL=$(gcloud run services describe clinic-api --region "$REGION" --format='value(status.url)')
export ORIGIN="https://$HOST"
mkdir -p "$HOME/clinic-edge"
cd "$HOME/clinic-edge"
node --version
printf '%s\n' "$NUMBER" "$API_URL" "$ORIGIN"
```

應看見數字專案編號、clinic-api 的 HTTPS run.app 網址（結尾沒有斜線）與自己的 HTTPS 網址。單獨貼下一行，按提示輸入 Cloudflare 部署令牌。

```bash
read -rsp 'Cloudflare API token ' CLOUDFLARE_API_TOKEN && export CLOUDFLARE_API_TOKEN
```

以下只在**第一次**建立。此步驟關閉 workers.dev 和預覽網址，不綁定自訂網域，預設回 503。

```bash
npm install --save-dev --save-exact wrangler@4.177.0
cat > wrangler.toml <<'TOML'
name = "clinic-edge"
main = "index.mjs"
compatibility_date = "2026-01-01"
workers_dev = false
preview_urls = false
TOML
echo 'export default { fetch() { return new Response("Not ready", {status: 503}) } }' > index.mjs
npx wrangler deploy
```

依[官方 ID 查詢方式](https://developers.cloudflare.com/workers/configuration/federated-credentials/oidc-identity/#find-your-account-id-and-worker-id)取得 Worker ID。若顯示空白或 null，檢查是否成功部署、名稱及令牌權限，不要繼續。

```bash
export WORKER_ID=$(curl -fsS "https://api.cloudflare.com/client/v4/accounts/$CLOUDFLARE_ACCOUNT_ID/workers/workers/clinic-edge" \
  -H "Authorization: Bearer $CLOUDFLARE_API_TOKEN" | jq -er '.result.id')
echo "$WORKER_ID"
```

### 4.4 只授權這一個 Worker 呼叫網站

Google 的 Workload Identity Pool 負責識別外部身分。使用新的專用集區，避免加入其他提供者。下列指令只做一次，逐段確認成功。帳號 clinic-edge 只需要對 clinic-api 的 Invoker，不給資料庫、秘密或求解 Job 權限。

```bash
gcloud services enable iam.googleapis.com sts.googleapis.com iamcredentials.googleapis.com
gcloud iam service-accounts create clinic-edge --display-name="Clinic website proxy"
gcloud iam workload-identity-pools create clinic-workers --location=global --display-name="Clinic Worker"
gcloud iam workload-identity-pools providers create-oidc cloudflare \
  --location=global --workload-identity-pool=clinic-workers \
  --issuer-uri="https://oidc.cloudflare.com/accounts/$CLOUDFLARE_ACCOUNT_ID/federated" \
  --attribute-mapping="google.subject=assertion.sub" \
  --attribute-condition="assertion.sub == 'worker:$WORKER_ID' && assertion.execution == 'deployed'"
gcloud iam service-accounts add-iam-policy-binding "$EDGE" \
  --member="principal://iam.googleapis.com/projects/$NUMBER/locations/global/workloadIdentityPools/clinic-workers/subject/worker:$WORKER_ID" \
  --role=roles/iam.workloadIdentityUser
gcloud run services add-iam-policy-binding clinic-api --region "$REGION" \
  --member="serviceAccount:$EDGE" --role=roles/run.invoker
```

在 Cloud Run → clinic-api → Security 確認要求 IAM 驗證，Permissions 沒有 allUsers 或 allAuthenticatedUsers 可呼叫。第 3 階段的新服務預設允許網路抵達，此處保留 IAM 驗證。若從舊版指南移轉，先移除匿名權限、恢復 Invoker IAM 檢查，驗證未授權請求被拒絕，再改入口。網路層允許外部連入是為了讓 Cloudflare 能抵達服務。

```bash
gcloud run services update clinic-api --region "$REGION" --ingress all \
  --update-env-vars "SCHEDULING_PUBLIC_ORIGIN=$ORIGIN,SCHEDULING_COOKIE_SECURE=1"
curl -s -o /dev/null -w '%{http_code}\n' "$API_URL/healthz"
```

**過關**　未附身分時應為 403。如回 200，先修正權限。若 404，確認服務網址、預設網址及 ingress。繼續第 5 階段設定登入，先不要公開。部署令牌用完可用 `unset CLOUDFLARE_API_TOKEN` 從終端移除，第 6 階段再讀入。

<a id="step5"></a>
## 5　建立 Google 登入

1. 在 [Google Auth Platform](https://console.cloud.google.com/auth/overview) 選同一專案 → Get started。Branding 填網站名稱、客服信箱、聯絡信箱。Audience 選 External，保留 Testing，加入自己的 Google 信箱為 Test user。只用登入需要的 openid、email、profile。
2. 在 Clients → Create client 選 Web application。Authorized JavaScript origins 填 `https://你的完整主機名`。Authorized redirect URIs 填下方印出的**完整第二行**。前後不可多空格或斜線。
3. 將 Client ID 記到私人部署紀錄，Client secret 存入密碼管理器。正式公開前按 Google 要求驗證網域、填首頁、`/privacy` 和 `/terms`，確認內容及聯絡方式，再完成必要審核與發布。Testing 模式只能供已加入的測試帳號使用。

```bash
export ORIGIN="https://$HOST"
printf '%s\n' "$ORIGIN" "$ORIGIN/api/auth/google/callback"
```

重用第 3 階段的函式。單獨執行以下一行，貼上 Client secret。

```bash
create_clinic_secret oauth
```

把 Client ID 範例替換成自己的值。

```bash
export CLIENT_ID='請替換.apps.googleusercontent.com'
grant_clinic_secret oauth "$WEB"
gcloud run services update clinic-api --region "$REGION" --update-secrets GOOGLE_CLIENT_SECRET=oauth:1 \
  --update-env-vars "GOOGLE_CLIENT_ID=$CLIENT_ID,GOOGLE_REDIRECT_URI=$ORIGIN/api/auth/google/callback"
```

**過關**　新版 revision 顯示 Ready。開放入口後用測試帳號登入。若見 redirect_uri_mismatch，逐字比對上面的第二行與 Google 登記值。若登入後立即登出，核對正式來源、Secure Cookie 及所有 Web 版本是否共用相同 session 秘密。

<a id="step6"></a>
## 6　設定防護，再讓測試者連線

1. Cloudflare 控制台 → Turnstile → Add widget，模式選 Managed，Hostname 填 HOST。Site key 可出現在網頁，Secret key 只交給 Web。兩者要同時設定，只填一把會啟動失敗。兩把都不填會停用驗證。
2. Security → WAF 或 Security rules → Rate limiting rules。依[四層成本控制](cloud-run-deployment.md)用一條規則涵蓋排班 POST 與 Google 登入路徑，起始值每 IP 每 10 秒 5 次，先用測試帳號驗證不會誤擋 OAuth。搭配地區 Challenge 時考慮海外使用者。規則名稱和可用條件依方案調整。
3. 確認端點只對指定主機服務，停用 workers.dev 和預覽網址，避免繞過主機規則。
4. 單獨執行，貼上 Turnstile Secret key。

```bash
create_clinic_secret turnstile
```

先設定兩把金鑰，維持訪客關閉。

```bash
export SITE_KEY='換成自己的SiteKey'
grant_clinic_secret turnstile "$WEB"
gcloud run services update clinic-api --region "$REGION" \
  --update-secrets CLOUDFLARE_TURNSTILE_SECRET_KEY=turnstile:1 \
  --update-env-vars "CLOUDFLARE_TURNSTILE_SITE_KEY=$SITE_KEY"
```

### 6.1 準備代理程式

回到 Cloud Shell 的 `$HOME/clinic-edge`，確認第 4.3 階段的變數與部署令牌仍在。以下覆寫的是剛才的 503 範例。Worker 只向固定網站轉發，保留 Cookie、Origin、回呼參數與 Idempotency-Key，讓瀏覽器自行處理 Google 登入跳轉。不要啟用記錄完整請求內容的日誌。

```bash
cd "$HOME/clinic-edge"
cat > index.mjs <<'JS'
export default {
  async fetch(request, env) {
    const incoming = new URL(request.url);
    if (incoming.protocol !== "https:" || incoming.host !== env.PUBLIC_HOST) {
      return new Response("Invalid origin", {status: 403});
    }
    const upstream = new URL(env.API_URL);
    upstream.pathname = incoming.pathname;
    upstream.search = incoming.search;
    const headers = new Headers(request.headers);
    for (const name of ["host", "forwarded", "x-forwarded-host", "x-forwarded-for",
                        "x-forwarded-proto", "x-serverless-authorization"]) {
      headers.delete(name);
    }
    try {
      return await env.CLINIC.fetch(upstream.href, {
        method: request.method, headers, body: request.body, redirect: "manual"
      });
    } catch {
      return new Response("Upstream unavailable", {
        status: 502, headers: {"Cache-Control": "no-store"}
      });
    }
  }
};
JS
cat > wrangler.toml <<TOML
name = "clinic-edge"
main = "index.mjs"
compatibility_date = "2026-01-01"
workers_dev = false
preview_urls = false
account_id = "$CLOUDFLARE_ACCOUNT_ID"
routes = [{ pattern = "$HOST", custom_domain = true }]

[vars]
PUBLIC_HOST = "$HOST"
API_URL = "$API_URL"

[[federated_credentials]]
binding = "CLINIC"
provider = "gcp"
workload_identity_provider = "projects/$NUMBER/locations/global/workloadIdentityPools/clinic-workers/providers/cloudflare"
service_account = "$EDGE"
target_url = "$API_URL"
TOML
npx wrangler deploy --dry-run
```

核對輸出有 CLINIC 和正確的 run.app 來源。若 CLI 不認得 federated_credentials 或 target_url，先核對版本及官方 Beta 文件。試打包只檢查設定和程式，無法證明 Google 授權成功。

### 6.2 公開測試網域

**執行下一段就會公開網站入口。** 確認只含假資料、訪客仍停用、Worker 名稱正確、HOST 沒有現用的 DNS 記錄。若提示覆蓋既有服務，取消並換新主機名稱。[Custom Domains](https://developers.cloudflare.com/workers/configuration/routing/custom-domains/) 會自動建立 DNS 記錄和憑證，不需自行建立 A 或 CNAME。Cloud Run 仍要求身分驗證。

```bash
npx wrangler deploy
unset CLOUDFLARE_API_TOKEN
```

到 Workers & Pages → clinic-edge → Settings → Domains & Routes 確認只有正式自訂網域啟用，等憑證生效。只針對此主機設定 HTTPS 重新導向，對 `/api/*` 設 Cache Rule → Bypass cache。不要使用全站 Cache Everything。回到專案目錄，再測一次內外入口。

```bash
cd "$HOME/Scheduling-CPSAT"
curl -fsS "$ORIGIN/healthz"
curl -fsS "$ORIGIN/readyz"
curl -s -o /dev/null -w '%{http_code}\n' "$API_URL/healthz"
curl -s -o /dev/null -w '%{http_code}\n' "$GUEST_URL/healthz"
```

**過關**　自訂網域兩個探針皆為 200，直接呼叫兩個 run.app 網址都應為 403。若自訂網域回 403，查 Worker 網域、Cloudflare 防護事件、clinic-edge 的 Invoker 和 IAM 生效時間。502 先核對 OIDC issuer、數字專案編號、Worker ID、服務帳號與 target_url。不要把整個請求或權杖貼到日誌。

用測試帳號完成 Google 登入、儲存假名單、登出再登入。檢查回呼沒有跳回 run.app。OAuth 測試名單只管登入。成功後才開訪客。

```bash
gcloud run services update clinic-api --region "$REGION" --update-env-vars GUEST_SCHEDULING_ENABLED=1
```

**過關**　無痕視窗出現 Turnstile，送出假資料可看到班表及列印報告。驗證失敗時檢查網域及金鑰配對。訪客日上限 30 次，登入全站每日 100 次，單診所滑動 24 小時 10 次、台北曆月 40 次。收到 429 或 503 要看錯誤碼再決定何時重試。不要連點。訪客結果只保留在分頁及短期記憶體；跨實例重送可能回 409，詳見[重送規則](cloud-run-deployment.md)。

<a id="step7"></a>
## 7　每天備份到私人 R2 儲存桶

先用假資料演練。不要等到資料遺失才第一次嘗試還原。

### 7.1 儲存桶、加密和秘密

1. Cloudflare → R2 Object Storage，查看[定價](https://developers.cloudflare.com/r2/pricing/)與付款要求，再建立獨立 Standard bucket。保持公開存取關閉。記下桶名和 S3 API endpoint（https 開頭，末尾不含桶名）。
2. R2 → Manage API tokens → Create token，選 Object Read & Write，只授權這個桶。備份腳本要列出物件並刪除超過保存期限的舊備份，所以不要混放其他資料。保存 Access Key ID 和 Secret Access Key，不要使用 Cloudflare 全域 API key。
3. 在自己控制、已加密的電腦上依 [age 安裝指引](https://github.com/FiloSottile/age#installation) 安裝 age，使用下列本機指令。私鑰只建立一次，放進離線保管庫並備份，**不要上傳到 Cloud Shell、網站或 R2**。第二行印出的是可公開的收件者公鑰，以 age1 開頭。若遺失私鑰，原備份無法還原。

```bash
age-keygen -o clinic-private.txt
age-keygen -y clinic-private.txt
```

4. 回到 Cloud Shell。貼入第 3 階段的函式後，下列兩行分開操作，依序輸入 Access Key ID 和 Secret Access Key。

```bash
create_clinic_secret r2-access
```

```bash
create_clinic_secret r2-secret
```

### 7.2 製作備份專用映像

在專案目錄執行，確認 `pwd` 指向 Scheduling-CPSAT。範例適用 PostgreSQL 16。若第 2 階段是 17 或 18，把 FROM 的 16 改成相符主版本。獨立目錄只複製備份腳本，避免把憑證和應用一起打包。每次重新建置請用新的 TAG。

```bash
export BACKUP_DIR=$(mktemp -d)
cp scripts/backup_pg_to_r2.sh "$BACKUP_DIR/"
cat > "$BACKUP_DIR/Dockerfile" <<'DOCKER'
FROM postgres:16-bookworm
RUN apt-get update && apt-get install -y --no-install-recommends age awscli ca-certificates curl python3
COPY backup_pg_to_r2.sh /opt/backup.sh
USER postgres
ENTRYPOINT ["bash", "/opt/backup.sh"]
DOCKER
docker build --platform linux/amd64 -t "$REGISTRY/backup:$TAG" "$BACKUP_DIR" &&
docker push "$REGISTRY/backup:$TAG"
```

確認推送成功後，將三個範例值換成自己的設定。若已輪換密碼，更新秘密版本號。

```bash
export BUCKET='換成桶名'
export ENDPOINT='https://換成帳戶ID.r2.cloudflarestorage.com'
export RECIPIENT='age1換成完整公鑰'
export BACKUP_IMAGE=$(gcloud artifacts docker images describe "$REGISTRY/backup:$TAG" --format='value(image_summary.fully_qualified_digest)')
for item in db-direct r2-access r2-secret; do
  grant_clinic_secret "$item" "$BACKUP"
done
gcloud run jobs deploy clinic-backup --region "$REGION" --image "$BACKUP_IMAGE" \
  --service-account "$BACKUP" --tasks 1 --max-retries 0 --task-timeout 900s --cpu 1 --memory 2Gi \
  --set-secrets 'DATABASE_URL_DIRECT=db-direct:1,AWS_ACCESS_KEY_ID=r2-access:1,AWS_SECRET_ACCESS_KEY=r2-secret:1' \
  --set-env-vars "R2_ENDPOINT_URL=$ENDPOINT,R2_BUCKET=$BUCKET,BACKUP_AGE_RECIPIENT=$RECIPIENT,BACKUP_RETENTION_DAYS=30"
gcloud run jobs execute clinic-backup --region "$REGION" --wait
```

**過關**　Cloud Run → Jobs → clinic-backup 顯示 Succeeded，R2 的 pg-daily 目錄有同名的 `.dump.age` 和 `.dump.age.sha256`。如果只看到一個檔案，先查 Job 日誌。版本不符要重建匹配的映像。AccessDenied 先核對桶、端點與權限。備份檔及加密副本會同時占用容器暫存空間，資料量成長時檢查記憶體。

### 7.3 還原到完全隔離的本機測試庫

在有 Docker、age、sha256sum 的受信任 Linux 電腦上操作。用 R2 控制台下載上述兩個檔案到全新私人目錄，保留原始檔名。在該目錄開啟終端，將 FILE 改為實際名稱。只在校驗成功後解密，私鑰路徑換成自己電腦上的位置。

```bash
umask 077
FILE='scheduling_換成實際時間.dump.age'
sha256sum -c "$FILE.sha256" &&
age -d -i /安全目錄/clinic-private.txt -o restore.dump "$FILE"
```

需要看到 OK。下列一次性容器不開網路、不掛載正式資料庫，經標準輸入讀取備份。依資料庫主版本調整映像標籤。第一次若尚未下載該映像，Docker 會先下載。

```bash
docker run --rm -i --network none --user postgres --entrypoint bash postgres:16-bookworm -ec '
  export PGDATA=$(mktemp -d)
  initdb -D "$PGDATA" --auth-local=trust --auth-host=reject >/dev/null
  pg_ctl -D "$PGDATA" -o "-k /tmp -h 127.0.0.1" -w start
  export PGHOST=/tmp
  createdb restore_test
  pg_restore --no-owner --no-acl --single-transaction --exit-on-error --dbname=restore_test
  psql -d restore_test -c "SELECT count(*) FROM runs;"
  pg_ctl -D "$PGDATA" -m fast -w stop
' < restore.dump
```

核對筆數與備份時間的測試資料，記下結果。容器結束後即移除，**本機解密檔仍在**，演練完成後從這個私人目錄移除明文副本，私鑰放回保管庫。失敗時不要對正式庫試跑。

### 7.4 每天台北時間凌晨三點執行

```bash
gcloud run jobs add-iam-policy-binding clinic-backup --region "$REGION" \
  --member "serviceAccount:$TIMER" --role roles/run.invoker
gcloud scheduler jobs create http clinic-nightly --location "$REGION" \
  --schedule '0 3 * * *' --time-zone Asia/Taipei --http-method POST \
  --uri "https://run.googleapis.com/v2/projects/$PROJECT/locations/$REGION/jobs/clinic-backup:run" \
  --oauth-service-account-email "$TIMER" --message-body '{}'
```

若 Scheduler 不提供所選位置，改用[支援位置](https://cloud.google.com/scheduler/docs/locations)作為 `--location`，保留 URI 中 Job 所在的 REGION。到 Scheduler 選 clinic-nightly → Force run。**排程送出成功只代表啟動要求被接受**，另查 Job 結果及 R2 新檔，隔天再確認自動排程。

<a id="step8"></a>
## 8　驗收後才換真實資料

| 操作 | 過關條件 | 失敗先看哪裡 |
|---|---|---|
| 開首頁、隱私政策、服務條款 | 正確網域、無憑證錯誤、聯絡信箱有效 | Worker 自訂網域、Cloudflare SSL |
| 測試登入、重新整理、登出 | 同帳號能讀回自己的設定，登出後不可見 | OAuth callback、Secret Manager 版本 |
| 用假名單排班、關閉網頁再登入 | 可找到結果及相同版本的 HTML 報告 | clinic-solver 的 Executions、Invoker 權限 |
| 多個測試帳號同時送出 | 同時求解最多兩筆，剩餘工作能接續 | 專案 ID、區域、Job 續派授權 |
| 無痕訪客驗證、列印、關閉分頁 | 班表可列印，新分頁不再顯示原班表 | Turnstile、瀏覽器儲存與彈窗權限 |
| 驗證備份與還原 | 每日兩個新檔、完整性驗證和隔離還原成功 | Scheduler、備份 Job、R2 |
| 測試停機、回滾與告警 | 能中止訪客送單、回到已知版本、收到告警 | 下面的復原步驟與第 1 階段 |

**測試 Worker**　用兩個不同網路測試正常登入及訪客限流，確認用戶不會共用同一個代理 IP 的限額。不可把所有 IP 設為可信任代理。用假資料測試接近 45 秒的同步求解，確認回應含 no-store、能顯示和列印，並測試斷線重送。到 Workers & Pages → clinic-edge → Metrics 查看請求數、CPU 時間和錯誤。若超限或誤擋，先關訪客再查原因。Worker 改版前記錄版本，出錯時在 Deployments 選相容版本回滾。

**建立監控**　Google Cloud → Monitoring → Uptime checks → Create，選 HTTPS、HOST、路徑 `/healthz`、每 5 分鐘、預期 200。加上已驗證的 Email 通道並測試。對 Cloud Run Job 失敗建立告警，另設每日備份到達檢查。健康探針成功無法證明資料庫或備份正常。確認監控請求不會被 Challenge，定期檢查喚醒實例的成本。第一週每天查 GCP 帳單、Neon Usage、Cloudflare Analytics 和 R2 容量。

**下一次更新**　保存目前三個角色的映像摘要、服務 revision、環境設定、秘密版本與最近一次成功還原時間。先在測試專案驗證新版本。在 Cloud Shell 進專案目錄執行 `git switch main` 和 `git pull --ff-only`，重做 3.3 取得新 IMAGE。安排維護時段，暫停新單、等佇列和執行中的 Job 排空，再逐條執行，任一失敗即停。保留既有環境變數、權限和秘密。若新版另有遷移要求，先依該版發布說明處理。

```bash
gcloud run jobs update clinic-solver --region "$REGION" --image "$IMAGE"
gcloud run services update clinic-guest --region "$REGION" --image "$IMAGE"
gcloud run services update clinic-api --region "$REGION" --image "$IMAGE"
```

**回滾**　先暫停新單、排空工作。Cloud Run → Services → 選服務 → Manage traffic，將 Web 與訪客服務流量各自切回相容的舊 revision。Job 沒有流量切換，將上方第一行 IMAGE 換成記下的舊求解映像摘要再執行。保留新增的資料庫欄位，先用測試帳號確認正常，才恢復流量。若資料本身損壞，停止寫入，還原到新庫並核對，禁止直接覆蓋正式庫。詳見[發布手冊](release-runbook.md)，其中 VPS、Caddy、Docker Compose 與 cron 步驟不適用本路線。

### 留給下次維護的紀錄

複製到私人筆記。只記名稱與版本，密碼和私鑰留在保管庫。

| 項目 | 填寫 |
|---|---|
| 日期、操作者、測試或正式 | |
| 專案 ID、區域、網域、服務網址 | |
| Git 提交、映像摘要、前一版 revision | |
| Neon 分支、資料庫版本、各秘密版本號 | |
| 預算金額、通知收件人、下次檢查日 | |
| 最近成功備份、校驗和還原時間 | |
| 驗收結果、異常與回滾紀錄 | |

延伸參考：[技術部署手冊](cloud-run-deployment.md) · [環境變數清單](../.env.example) · [備份設定](../.env.backup.example) · [Cloud Run 自訂網域選項](https://cloud.google.com/run/docs/mapping-custom-domains) · [Cloudflare Turnstile](https://developers.cloudflare.com/turnstile/get-started/) · [Neon 連線設定](https://neon.com/docs/connect/connect-from-any-app)

### GitHub Actions 自動部署及部分失敗回復

合併前確認 GitHub Variables 已設定 GCP_PROJECT_ID、GCP_REGION、GCP_WIF_PROVIDER、GCP_SERVICE_ACCOUNT。WIF 限定本庫及擁有者數字 ID、main push 和 .github/workflows/ci.yml。部署帳號只在三個目標有 Run Developer，在 clinic 映像庫有 Writer，能使用三個執行帳號，專案授予 run.operations.get。保護 main 和 workflow 修改權限。

main push 通過六項 CI 後重新建置並發布。只支援固定 digest、服務 100% 流量跟隨最新版。Actions Summary 的 Before deployment 保存三個原映像和服務 revision。更新後檢查 Ready、映像和服務流量，再查公開 /readyz。首次部署須另外以假資料實測登入排班及已啟用的訪客流程。Job Ready 只代表設定就緒。

若中途失敗，暫停新部署與送單，等執行中的工作結束。逐一核對 Cloud Run 實際映像與 Summary（含失敗的目標），確認舊程式相容目前資料庫。由操作員在 Cloud Shell 設定 PROJECT、REGION，將以下 OLD_* 變數分別填入 Before deployment 的完整映像網址。僅執行已變更目標的指令，每步確認成功才繼續。

```bash
gcloud run jobs update clinic-solver --project="$PROJECT" --region="$REGION" --image="${OLD_SOLVER:?}"
gcloud run services update clinic-guest --project="$PROJECT" --region="$REGION" --image="${OLD_GUEST:?}"
gcloud run services update clinic-api --project="$PROJECT" --region="$REGION" --image="${OLD_API:?}"
```

確認三個目標 Ready、兩個服務流量和公開 /readyz，再驗證登入及排班後恢復送單。回復映像不會還原資料庫。若執行被取消導致摘要缺漏，先查 Cloud Run 修訂版本及上次成功部署紀錄。

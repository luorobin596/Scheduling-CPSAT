# 第一次把診所排班系統部署到雲端

**第一次練習只做第 1～3 階段，用假員工資料。** 你會得到一個只有自己能開啟的測試網站。等你確認帳單、網域費用與資料保存地區，再決定是否公開。做完一段就核對「過關」，出現錯誤先停下，不要一次貼完整份文件。

| 階段 | 你要完成的事 | 可能開始付費的地方 |
|---|---|---|
| [1](#step1) | 設定帳務、通知和停機方法 | 綁付款方式，確認試用及升級條件 |
| [2](#step2) | 建立 Neon 資料庫 | 資料庫用量、儲存、跨區流量 |
| [3](#step3) | 用 Cloud Shell 發布私有測試站 | 映像儲存、秘密版本、運算及日誌 |
| [4](#step4) | 網域、Cloudflare DNS、HTTPS | 網域年費、負載平衡器、IP、流量及選用的防護服務 |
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
- **暫停所有外部請求**。若已做第 4 階段，先在 Cloudflare 對排班主機暫時 Block。到 Cloud Run → clinic-api → Security，要求驗證，並在 Permissions 移除 `allUsers` 的 Cloud Run Invoker。用無痕視窗確認首頁及 API 已無法匿名存取。不要只把最小實例設為零。
- **停止持續運算**。Cloud Run → Jobs → clinic-solver → Executions，取消仍在跑的執行。必要時先撤銷下方 Web 和 Solver 對該 Job 的 Invoker，防止續派。Cloud Scheduler 可暫停排程，注意這會停止新備份。記下原權限與時間，恢復時先還原權限再檢查排隊工作。
- **不再練習**。先確認備份可還原。從帳單 → 報表依服務檢查，尤其是負載平衡器、保留 IP、映像和秘密。若是完全獨立且無需保留的練習專案，可到 IAM 與管理 → 管理資源 → 選取該專案 → 關閉，核對 ID 才確認。這會影響整個專案。Neon、R2、網域續約要分別處理。停用網站後仍可能收到先前用量的帳單。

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

**費用決策點**　此處為台灣區選用 Google 全球外部應用程式負載平衡器，讓網站可綁定網域並限制直接連入 Cloud Run。即使網站沒人用，轉送規則等資源仍可能收費。以每小時 0.025 美元作算例，30 天約 18 美元，已超過第 1 階段的 10 美元示例。這是試算，請按[實際報價](https://cloud.google.com/vpc/network-pricing#lb)重算，另計流量、網域、Cloud Armor 等。**不能接受就停留在第 3 階段**，不要先建立轉送規則。不要直接將一般 CNAME 指到 run.app，這樣無法完成自訂主機名稱與憑證設定。

### 4.1 網域與 DNS

1. 在 [Cloudflare](https://dash.cloudflare.com/) 建立帳號、啟用雙重驗證。沒有網域時到 Domain Registration → Register Domains 查詢並比較首年、續約及稅費，確認後購買。若已有網域，點 Add a domain 輸入根網域。使用其他註冊商時，先備份並核對原網站、MX、TXT 等紀錄，再依精靈處理 DNSSEC 和更換名稱伺服器，避免中斷信箱。
2. 等狀態 Active。以下以 `schedule.你的網域` 為主機名稱，更新第 1 階段 HOST，只填主機名，不加 https 或斜線。避免使用已營運的主機名。先確認 `echo "$PROJECT $REGION $HOST"`。
3. 回到 Cloud Shell。以下名稱固定供一個新專案使用。先建立 DNS 授權，讓 Google 能透過 DNS 續發憑證。

```bash
gcloud services enable compute.googleapis.com certificatemanager.googleapis.com
gcloud certificate-manager dns-authorizations create clinic-auth --domain="$HOST"
gcloud certificate-manager dns-authorizations describe clinic-auth --format='yaml(dnsResourceRecord)'
```

到 Cloudflare → 該網域 → DNS → Records → Add record。選 CNAME，Name 和 Target 分別貼上輸出的 name 和 data，**DNS only 灰雲**。儲存後核對完整名稱，避免根網域重複。日後續期也要保留這筆紀錄。

```bash
gcloud certificate-manager certificates create clinic-cert --domains="$HOST" --dns-authorizations=clinic-auth
gcloud certificate-manager maps create clinic-map
gcloud certificate-manager maps entries create clinic-host --map=clinic-map --hostname="$HOST" --certificates=clinic-cert
gcloud certificate-manager certificates describe clinic-cert --format='value(managed.state)'
```

等狀態 ACTIVE 再繼續。若長時間停在 PROVISIONING，核對授權記錄是否灰雲、CAA 限制與 DNS 傳播狀態。

### 4.2 將 HTTPS 導到網站

以下第一次建立時依序執行。NEG 代表後端目的地，這裡只連 Web。最後一行建立付費轉送規則。

```bash
gcloud compute network-endpoint-groups create clinic-neg --region="$REGION" \
  --network-endpoint-type=serverless --cloud-run-service=clinic-api
gcloud compute backend-services create clinic-backend --global --load-balancing-scheme=EXTERNAL_MANAGED --protocol=HTTP
gcloud compute backend-services add-backend clinic-backend --global \
  --network-endpoint-group=clinic-neg --network-endpoint-group-region="$REGION"
gcloud compute url-maps create clinic-map --default-service=clinic-backend
gcloud compute target-https-proxies create clinic-https --url-map=clinic-map \
  --certificate-map="projects/$PROJECT/locations/global/certificateMaps/clinic-map"
gcloud compute addresses create clinic-ip --global --ip-version=IPV4
gcloud compute addresses describe clinic-ip --global --format='value(address)'
gcloud compute forwarding-rules create clinic-443 --global --load-balancing-scheme=EXTERNAL_MANAGED \
  --address=clinic-ip --target-https-proxy=clinic-https --ports=443
```

- Cloudflare → DNS，新增 A，Name 填 `schedule`，IPv4 填上面印出的 IP，選 **Proxied 橘雲**。SSL/TLS → Overview 選 Full (strict)，Edge Certificates 確認憑證啟用。為此主機設定 HTTP 跳轉 HTTPS。若同一網域還有其他網站，先確認全域 SSL 設定不會影響它們。
- 建立 Cache Rule，條件為 Hostname 等於 HOST 且 URI Path 開頭為 `/api/`，動作 Bypass cache。不要對全站設 Cache Everything。
- 下方更新限制 run.app 直連。此時 Cloud Run 仍需驗證身分，無痕瀏覽器可能得到 403。**這項限制無法阻止繞過 Cloudflare 直接打負載平衡器 IP**。第 6 階段開放前要處理。

```bash
export ORIGIN="https://$HOST"
gcloud run services update clinic-api --region "$REGION" --ingress internal-and-cloud-load-balancing \
  --update-env-vars "SCHEDULING_PUBLIC_ORIGIN=$ORIGIN,SCHEDULING_COOKIE_SECURE=1"
curl -sS -o /dev/null -w '%{http_code}\n' "$ORIGIN/healthz"
```

**過關**　網址可建立 HTTPS 連線、沒有憑證警告。若是 525/526，檢查 Google 憑證是否 ACTIVE、HOST 是否相符及 443 規則。不要關閉憑證驗證。需要撤掉入口時，在 Google 控制台 → Network services → Load balancing 刪除本次建立的測試負載平衡器與不用的轉送規則，並到 IP addresses 釋放不再使用的 clinic-ip，移除相應 A 記錄。先核對沒有其他服務共用。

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
3. 到 Google Cloud → Network Security → Cloud Armor。先查[費用](https://cloud.google.com/armor/pricing)，建立後端安全政策，新增來源 IP 允許規則，依 [Cloudflare 官方 IP 清單](https://www.cloudflare.com/ips/) 分批加入所有 IPv4 及 IPv6 範圍，優先序小於預設規則，將預設動作改為 deny 403，將政策套用到 clinic-backend。維護清單更新。此舉只限制來源網路，仍須保留登入驗證及應用配額。未完成前保留私有狀態。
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

**公開操作**　確認網站只含測試資料。以下讓所有人能從入口看到網站，OAuth 測試名單只管登入。若組織禁止 allUsers，請管理員審核，不要停用組織政策。只公開 clinic-api。

```bash
gcloud run services add-iam-policy-binding clinic-api --region "$REGION" \
  --member=allUsers --role=roles/run.invoker
curl -fsS "$ORIGIN/healthz"
curl -fsS "$ORIGIN/readyz"
curl -s -o /dev/null -w '%{http_code}\n' "$API_URL/healthz"
```

正式主機應回 200，原始 run.app 網址從外部不可回 200。直接從外部以負載平衡器 IP 存取也應被 Cloud Armor 擋下。在瀏覽器以測試帳號登入、儲存假名單、登出再登入，確認設定仍在。若網站全被擋，查 Cloudflare 橘雲、Cloud Armor 來源清單和 IAM。成功後才開訪客。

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
| 開首頁、隱私政策、服務條款 | 正確網域、無憑證錯誤、聯絡信箱有效 | DNS、Google 憑證、Cloudflare SSL |
| 測試登入、重新整理、登出 | 同帳號能讀回自己的設定，登出後不可見 | OAuth callback、Secret Manager 版本 |
| 用假名單排班、關閉網頁再登入 | 可找到結果及相同版本的 HTML 報告 | clinic-solver 的 Executions、Invoker 權限 |
| 多個測試帳號同時送出 | 同時求解最多兩筆，剩餘工作能接續 | 專案 ID、區域、Job 續派授權 |
| 無痕訪客驗證、列印、關閉分頁 | 班表可列印，新分頁不再顯示原班表 | Turnstile、瀏覽器儲存與彈窗權限 |
| 驗證備份與還原 | 每日兩個新檔、完整性驗證和隔離還原成功 | Scheduler、備份 Job、R2 |
| 測試停機、回滾與告警 | 能中止訪客送單、回到已知版本、收到告警 | 下面的復原步驟與第 1 階段 |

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

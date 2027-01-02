#!/usr/bin/env bash
set -euo pipefail
test "$(gh api "repos/$GITHUB_REPOSITORY/commits/main" --jq .sha)" = "$GITHUB_SHA"
registry="$REGION-docker.pkg.dev"
repo="$registry/$PROJECT/clinic/app"
tag="$repo:$GITHUB_SHA"
gcloud auth configure-docker "$registry" --quiet
docker tag clinic:release "$tag"
docker push "$tag" | tee "$RUNNER_TEMP/push.log"
digest=$(awk '$2 == "digest:" {print $3}' "$RUNNER_TEMP/push.log")
[[ "$digest" =~ ^sha256:[0-9a-f]{64}$ ]]
image="$repo@$digest"

run_cloud() {
  gcloud run "$@" --project="$PROJECT" --region="$REGION" --quiet
}

snapshot() {
  local target=$1 kind=services data current rev=job
  if [[ "$target" == clinic-solver ]]; then kind=jobs; fi
  data=$(run_cloud "$kind" describe "$target" --format=json)
  jq -e 'any(.status.conditions[]; .type=="Ready" and .status=="True")' <<< "$data" >/dev/null
  if [[ "$kind" == services ]]; then
    jq -e '.status.latestCreatedRevisionName == .status.latestReadyRevisionName and
      any(.status.traffic[]; .percent==100 and .latestRevision==true)' <<< "$data" >/dev/null
    rev=$(jq -er .status.latestReadyRevisionName <<< "$data")
    current=$(jq -er '.spec.template.spec.containers[0].image' <<< "$data")
  else
    current=$(jq -er '.spec.template.spec.template.spec.containers[0].image' <<< "$data")
  fi
  [[ "$current" =~ @sha256:[0-9a-f]{64}$ ]]
  echo "- $target $rev $current" | tee -a "$GITHUB_STEP_SUMMARY"
  if [[ $# == 2 ]]; then test "$current" = "$2"; fi
}

echo '### Before deployment' >> "$GITHUB_STEP_SUMMARY"
for target in clinic-solver clinic-guest clinic-api; do snapshot "$target"; done
echo "### Updating to $image" >> "$GITHUB_STEP_SUMMARY"
trap 'echo "::error::Check all three targets against Before deployment. Follow docs/first-cloud-deployment.md rollback instructions."' ERR
for target in clinic-solver clinic-guest clinic-api; do
  kind=services
  if [[ "$target" == clinic-solver ]]; then kind=jobs; fi
  run_cloud "$kind" update "$target" --image="$image"
  snapshot "$target" "$image"
done
body="$RUNNER_TEMP/ready.json"
status=$(curl -sS --max-time 30 --retry 3 -o "$body" -w '%{http_code}' https://clinicfairshift.com/readyz)
test "$status" = 200
jq -e '.status=="ready" and .checks.executor=="ok"' "$body"

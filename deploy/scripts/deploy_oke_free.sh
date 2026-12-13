#!/usr/bin/env bash
# Deploy the free-tier profile to OKE. Called by .github/workflows/cd-oci.yml (production job).
#
#   deploy_oke_free.sh <image-ref>
#
# Env (set by the workflow):
#   OCIR_REGISTRY, OCIR_USERNAME, OCIR_AUTH_TOKEN   image pull secret
#   OCI_NAMESPACE, OCI_CLI_REGION, OCI_COMPARTMENT_OCID
#   BIZOPS_ADMIN_API_KEY                          your dashboard/API admin key (GitHub secret)
#   ANTHROPIC_API_KEY, OPENAI_API_KEY             optional LLM keys (GitHub secrets)
#   REPORTS_BUCKET (default bizops-prod-reports), GATEWAY_NAME (default bizops-prod-gw)
# Free profile: no OCI Vault. Secrets = GitHub secrets + values generated ONCE inside the cluster
# (Secret/bizops-generated, never overwritten, never printed).
set -euo pipefail

IMAGE="${1:?image reference}"
NS="bizops"
OVERLAY="deploy/k8s/overlays/free"
REPORTS_BUCKET="${REPORTS_BUCKET:-bizops-prod-reports}"
GATEWAY_NAME="${GATEWAY_NAME:-bizops-prod-gw}"
METRICS_SERVER_URL="https://github.com/kubernetes-sigs/metrics-server/releases/download/v0.7.2/components.yaml"
: "${OCIR_REGISTRY:?}" "${OCIR_USERNAME:?}" "${OCIR_AUTH_TOKEN:?}" "${OCI_NAMESPACE:?}" "${OCI_CLI_REGION:?}"
: "${OCI_COMPARTMENT_OCID:?}"

group() { printf '::group::%s\n' "$*"; }
endgroup() { printf '::endgroup::\n'; }
summary() { [ -n "${GITHUB_STEP_SUMMARY:-}" ] && printf '%s\n' "$*" >> "$GITHUB_STEP_SUMMARY"; return 0; }
rand() { openssl rand -hex 24; }
secret_value() { # $1 secret, $2 key -> decoded value or empty
  kubectl -n "$NS" get secret "$1" -o "jsonpath={.data.$2}" 2>/dev/null | base64 -d 2>/dev/null || true
}

if [ "${#BIZOPS_ADMIN_API_KEY}" -lt 12 ]; then
  echo "::error title=Admin API key::Add a GitHub secret BIZOPS_ADMIN_API_KEY (any password of 12+ characters). It is the key you will type into the dashboard."
  exit 1
fi
echo "::add-mask::${BIZOPS_ADMIN_API_KEY}"

group "Cluster prerequisites"
kubectl create namespace "$NS" --dry-run=client -o yaml | kubectl apply -f -
if ! kubectl -n kube-system get deployment metrics-server >/dev/null 2>&1; then
  echo "Installing metrics-server (needed by the HorizontalPodAutoscaler on a basic cluster)"
  kubectl apply -f "$METRICS_SERVER_URL"
fi
kubectl -n "$NS" create secret docker-registry ocir-pull \
  --docker-server="$OCIR_REGISTRY" --docker-username="$OCIR_USERNAME" --docker-password="$OCIR_AUTH_TOKEN" \
  --dry-run=client -o yaml | kubectl apply -f -
endgroup

group "Generated secrets (created once, kept across deploys)"
if ! kubectl -n "$NS" get secret bizops-generated >/dev/null 2>&1; then
  kubectl -n "$NS" create secret generic bizops-generated \
    --from-literal=postgres-password="$(rand)" --from-literal=master-secret="$(rand)" \
    --from-literal=analyst-key="$(rand)" --from-literal=viewer-key="$(rand)" \
    --from-literal=whatsapp-verify-token="$(rand)"
  echo "Created Secret/bizops-generated"
fi
if [ -z "$(secret_value bizops-generated archive-par-url)" ]; then
  # Write-capable link to the report bucket, so pods archive reports without OCI credentials.
  expires="$(date -u -d '+1 year' +%Y-%m-%dT%H:%M:%SZ)"
  if uri="$(oci os preauth-request create --namespace "$OCI_NAMESPACE" --bucket-name "$REPORTS_BUCKET" \
        --name "bizops-archive-$(date +%Y%m%d)" --access-type AnyObjectReadWrite --bucket-listing-action Deny \
        --time-expires "$expires" --query 'data."access-uri"' --raw-output)"; then
    par="https://objectstorage.${OCI_CLI_REGION}.oraclecloud.com${uri}"
    echo "::add-mask::${par}"
    kubectl -n "$NS" patch secret bizops-generated --type merge -p "{\"stringData\":{\"archive-par-url\":\"${par}\"}}"
    echo "Report archive link created (expires ${expires})"
  else
    echo "::warning title=Report archive::Could not create the bucket link; reports stay in PostgreSQL only."
  fi
fi
PG_PASSWORD="$(secret_value bizops-generated postgres-password)"
MASTER="$(secret_value bizops-generated master-secret)"
ANALYST="$(secret_value bizops-generated analyst-key)"
VIEWER="$(secret_value bizops-generated viewer-key)"
WA_VERIFY="$(secret_value bizops-generated whatsapp-verify-token)"
PAR_URL="$(secret_value bizops-generated archive-par-url)"
for v in "$PG_PASSWORD" "$MASTER" "$ANALYST" "$VIEWER" "$WA_VERIFY" "$PAR_URL"; do
  [ -n "$v" ] && echo "::add-mask::$v"
done
args=(--from-literal=DATABASE_URL="postgresql://bizops:${PG_PASSWORD}@bizops-postgres:5432/bizops"
      --from-literal=BIZOPS_MASTER_SECRET="$MASTER"
      --from-literal=BIZOPS_API_KEYS="${BIZOPS_ADMIN_API_KEY}:admin,${ANALYST}:analyst,${VIEWER}:viewer"
      --from-literal=BIZOPS_WHATSAPP_VERIFY_TOKEN="$WA_VERIFY")
[ -n "$PAR_URL" ] && args+=(--from-literal=BIZOPS_ARCHIVE_PAR_URL="$PAR_URL")
[ -n "${ANTHROPIC_API_KEY:-}" ] && args+=(--from-literal=ANTHROPIC_API_KEY="$ANTHROPIC_API_KEY")
[ -n "${OPENAI_API_KEY:-}" ] && args+=(--from-literal=OPENAI_API_KEY="$OPENAI_API_KEY")
kubectl -n "$NS" create secret generic bizops-secrets "${args[@]}" --dry-run=client -o yaml | kubectl apply -f -
unset args
endgroup

group "Render and apply (image $IMAGE)"
sed -i "s|newName: bizops-api|newName: ${IMAGE%:*}|; s|newTag: latest|newTag: ${IMAGE##*:}|" "$OVERLAY/kustomization.yaml"
printf 'APP_VERSION=%s\n' "${IMAGE##*:}" >> "$OVERLAY/config.env"
if [ -z "${ANTHROPIC_API_KEY:-}" ] && [ -z "${OPENAI_API_KEY:-}" ]; then
  printf 'LLM_MODEL=\nLLM_FALLBACK_MODEL=\n' >> "$OVERLAY/config.env"   # no LLM keys -> offline mode
fi
kubectl kustomize "$OVERLAY" > /tmp/rendered.yaml
kubectl -n "$NS" delete job bizops-migrate --ignore-not-found
kubectl apply -f /tmp/rendered.yaml
endgroup

group "Database (first run provisions a 50 GB block volume)"
kubectl -n "$NS" rollout status statefulset/bizops-postgres --timeout=900s
endgroup

group "Migration Job"
if ! kubectl -n "$NS" wait --for=condition=complete job/bizops-migrate --timeout=600s; then
  kubectl -n "$NS" logs job/bizops-migrate --tail=100 || true
  echo "::error::Database migration failed - the new version was not rolled out."
  kubectl -n "$NS" rollout undo deployment/bizops-api || true
  exit 1
fi
endgroup

group "Roll out"
if ! kubectl -n "$NS" rollout status deployment/bizops-api --timeout=900s; then
  kubectl -n "$NS" describe pods -l app.kubernetes.io/name=bizops-api | tail -40 || true
  echo "::error::Rollout failed - rolling back."
  kubectl -n "$NS" rollout undo deployment/bizops-api
  exit 1
fi
endgroup

group "Smoke test (inside the cluster)"
kubectl -n "$NS" port-forward svc/bizops-api 18080:80 >/tmp/pf.log 2>&1 &
PF=$!
trap 'kill $PF 2>/dev/null || true' EXIT
for _ in $(seq 1 30); do curl -fsS http://127.0.0.1:18080/health >/dev/null 2>&1 && break; sleep 2; done
curl -fsS http://127.0.0.1:18080/ready
echo
endgroup

group "Load balancer + API Gateway (HTTPS)"
LB_IP=""
for _ in $(seq 1 60); do
  LB_IP="$(kubectl -n "$NS" get svc bizops-api -o jsonpath='{.status.loadBalancer.ingress[0].ip}' 2>/dev/null || true)"
  [ -n "$LB_IP" ] && break
  sleep 10
done
if [ -z "$LB_IP" ]; then
  echo "::warning::The load balancer has no IP yet; re-run the workflow later to connect the API Gateway."
  endgroup
  exit 0
fi
GW_ID="$(oci api-gateway gateway list --compartment-id "$OCI_COMPARTMENT_OCID" --display-name "$GATEWAY_NAME" \
  --lifecycle-state ACTIVE --query 'data.items[0].id' --raw-output 2>/dev/null || true)"
if [ -z "$GW_ID" ] || [ "$GW_ID" = "null" ]; then
  echo "::warning::API Gateway '$GATEWAY_NAME' not found - run the Infrastructure workflow (apply) first."
  endgroup
  exit 0
fi
cat > /tmp/gw-spec.json <<'JSON'
{
  "requestPolicies": {
    "rateLimiting": {"rateInRequestsPerSecond": 50, "rateKey": "CLIENT_IP"},
    "cors": {"allowedOrigins": ["*"], "allowedMethods": ["GET", "POST", "OPTIONS"],
             "allowedHeaders": ["X-API-Key", "Content-Type", "X-Request-ID"], "maxAgeInSeconds": 600}
  },
  "routes": [{
    "path": "/{path*}",
    "methods": ["ANY"],
    "backend": {"type": "HTTP_BACKEND", "url": "http://LB_IP_PLACEHOLDER/${request.path[path]}",
                "connectTimeoutInSeconds": 10, "readTimeoutInSeconds": 120, "sendTimeoutInSeconds": 30}
  }]
}
JSON
sed -i "s/LB_IP_PLACEHOLDER/${LB_IP}/" /tmp/gw-spec.json
DEP_ID="$(oci api-gateway deployment list --compartment-id "$OCI_COMPARTMENT_OCID" --gateway-id "$GW_ID" \
  --display-name bizops-api --lifecycle-state ACTIVE --query 'data.items[0].id' --raw-output 2>/dev/null || true)"
if [ -z "$DEP_ID" ] || [ "$DEP_ID" = "null" ]; then
  oci api-gateway deployment create --compartment-id "$OCI_COMPARTMENT_OCID" --gateway-id "$GW_ID" \
    --display-name bizops-api --path-prefix / --specification file:///tmp/gw-spec.json >/dev/null
  echo "Created API Gateway deployment"
else
  oci api-gateway deployment update --deployment-id "$DEP_ID" --specification file:///tmp/gw-spec.json --force >/dev/null
  echo "Updated API Gateway deployment"
fi
HOST="$(oci api-gateway gateway get --gateway-id "$GW_ID" --query 'data.hostname' --raw-output)"
URL="https://${HOST}/"
for _ in $(seq 1 30); do curl -fsS "${URL}health" >/dev/null 2>&1 && break; sleep 10; done
if curl -fsS "${URL}health" >/dev/null 2>&1; then
  echo "Public HTTPS URL: ${URL}"
  summary "### BizOps is live" "" "Dashboard: **${URL}**" "" "Sign in with your **BIZOPS_ADMIN_API_KEY** (admin)."
else
  echo "::warning::API Gateway is still activating; it will answer at ${URL} within a few minutes."
  summary "### BizOps deployed" "" "Dashboard (activating): ${URL}"
fi
endgroup
echo "Deployed $IMAGE (free-tier profile)"

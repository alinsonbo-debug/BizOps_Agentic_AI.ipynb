#!/usr/bin/env bash
# Deploy one environment to OKE. Called by .github/workflows/cd-oci.yml (can also be run by hand).
#
#   deploy_oke.sh <staging|production> <image-ref>
#
# Required env: OCI_CLI_* (auth), OCI_VAULT_OCID, SECRET_PREFIX (e.g. "bizops-prod-"),
#               OCIR_REGISTRY (e.g. uk-london-1.ocir.io), OCIR_USERNAME, OCIR_AUTH_TOKEN,
#               OCI_NAMESPACE (Object Storage namespace), REPORTS_BUCKET
# Steps: secrets from OCI Vault -> k8s Secret, image pull secret, render overlay with the new
#        image, run migration Job, roll out, smoke test, automatic rollback on failure.
set -euo pipefail

ENVIRONMENT="${1:?environment (staging|production)}"
IMAGE="${2:?image reference}"
case "$ENVIRONMENT" in
  staging) NS="bizops-staging" ;;
  production) NS="bizops" ;;
  *) echo "unknown environment $ENVIRONMENT" >&2; exit 2 ;;
esac
OVERLAY="deploy/k8s/overlays/${ENVIRONMENT}"
: "${OCI_VAULT_OCID:?}" "${SECRET_PREFIX:?}" "${OCIR_REGISTRY:?}" "${OCIR_USERNAME:?}" "${OCIR_AUTH_TOKEN:?}"
: "${OCI_NAMESPACE:?}" "${REPORTS_BUCKET:?}" "${OCI_CLI_REGION:?}"

log() { printf '::group::%s\n' "$*"; }
endlog() { printf '::endgroup::\n'; }

vault_secret() { # $1 = secret short name; prints decoded value or nothing if the secret doesn't exist
  oci secrets secret-bundle get-secret-bundle-by-name \
    --vault-id "$OCI_VAULT_OCID" --secret-name "${SECRET_PREFIX}$1" \
    --query 'data."secret-bundle-content".content' --raw-output 2>/dev/null | base64 -d || true
}

log "Namespace and image pull secret ($NS)"
kubectl get namespace "$NS" >/dev/null 2>&1 || { echo "namespace $NS missing - apply deploy/k8s/cicd-rbac.yaml once (admin)" >&2; exit 1; }
kubectl -n "$NS" create secret docker-registry ocir-pull \
  --docker-server="$OCIR_REGISTRY" --docker-username="$OCIR_USERNAME" --docker-password="$OCIR_AUTH_TOKEN" \
  --dry-run=client -o yaml | kubectl apply -f -
endlog

log "Application secrets from OCI Vault -> Secret/bizops-secrets"
SECRET_ARGS=()
add() { local v; v="$(vault_secret "$2")"; [ -n "$v" ] && SECRET_ARGS+=("--from-literal=$1=$v"); return 0; }
add DATABASE_URL database-url
add BIZOPS_MASTER_SECRET master-secret
add BIZOPS_API_KEYS api-keys
add ANTHROPIC_API_KEY anthropic-api-key
add OPENAI_API_KEY openai-api-key
add BIZOPS_WHATSAPP_TOKEN whatsapp-token
add BIZOPS_WHATSAPP_APP_SECRET whatsapp-app-secret
add BIZOPS_WHATSAPP_VERIFY_TOKEN whatsapp-verify-token
add BIZOPS_SMTP_PASSWORD smtp-password
if [ "${#SECRET_ARGS[@]}" -lt 3 ]; then
  echo "Vault returned too few secrets (need at least database-url, master-secret, api-keys)" >&2
  exit 1
fi
kubectl -n "$NS" create secret generic bizops-secrets "${SECRET_ARGS[@]}" --dry-run=client -o yaml | kubectl apply -f -
unset SECRET_ARGS
endlog

log "Render overlay with image $IMAGE"
cat >> "$OVERLAY/config.env" <<EOF
OCI_RESOURCE_PRINCIPAL_REGION=${OCI_CLI_REGION}
BIZOPS_OCI_NAMESPACE=${OCI_NAMESPACE}
BIZOPS_OCI_BUCKET=${REPORTS_BUCKET}
APP_VERSION=${IMAGE##*:}
EOF
sed -i "s|newName: bizops-api|newName: ${IMAGE%:*}|; s|newTag: latest|newTag: ${IMAGE##*:}|" "$OVERLAY/kustomization.yaml"
kubectl kustomize "$OVERLAY" > /tmp/rendered.yaml
endlog

log "Database migration Job"
kubectl -n "$NS" delete job bizops-migrate --ignore-not-found
[ "$ENVIRONMENT" = "staging" ] && kubectl -n "$NS" delete job bizops-seed --ignore-not-found
kubectl apply -f /tmp/rendered.yaml
if ! kubectl -n "$NS" wait --for=condition=complete job/bizops-migrate --timeout=300s; then
  kubectl -n "$NS" logs job/bizops-migrate --tail=100 || true
  echo "Migration failed - deployment NOT rolled out further" >&2
  kubectl -n "$NS" rollout undo deployment/bizops-api || true
  exit 1
fi
endlog

log "Roll out"
if ! kubectl -n "$NS" rollout status deployment/bizops-api --timeout=600s; then
  echo "Rollout failed - rolling back" >&2
  kubectl -n "$NS" rollout undo deployment/bizops-api
  exit 1
fi
endlog

log "Smoke test"
kubectl -n "$NS" port-forward svc/bizops-api 18080:80 >/tmp/pf.log 2>&1 &
PF=$!
trap 'kill $PF 2>/dev/null || true' EXIT
for _ in $(seq 1 20); do curl -fsS http://127.0.0.1:18080/health >/dev/null 2>&1 && break; sleep 2; done
curl -fsS http://127.0.0.1:18080/ready
curl -fsS http://127.0.0.1:18080/metrics | grep -q bizops_database_up || { echo "metrics endpoint failed" >&2; exit 1; }
echo
kubectl -n "$NS" get svc bizops-api -o jsonpath='{"Internal LB IP (Terraform var api_backend_ip): "}{.status.loadBalancer.ingress[0].ip}{"\n"}' || true
endlog
echo "Deployed $IMAGE to $ENVIRONMENT ($NS)"

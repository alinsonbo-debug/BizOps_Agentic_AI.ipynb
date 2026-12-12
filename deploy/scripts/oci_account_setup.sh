#!/usr/bin/env bash
# Links your Oracle Cloud account to this project.
# Reads deploy/oci-account.env (OCI_USERNAME, e.g. your sign-in e-mail), looks up the IDs that
# Terraform, GitHub Actions and OCIR need, and prints them. Optional: --set-github-secrets
# writes them to the current GitHub repo with the gh CLI.
#
# Prerequisite: OCI CLI configured for this account (`oci setup config` creates ~/.oci/config
# and an API signing key - upload the public key under Profile > API keys).
set -euo pipefail
HERE="$(cd "$(dirname "$0")/.." && pwd)"
# shellcheck source=/dev/null
source "$HERE/oci-account.env"
: "${OCI_USERNAME:?set OCI_USERNAME in deploy/oci-account.env}"
CFG="${OCI_CLI_CONFIG_FILE:-$HOME/.oci/config}"
[ -f "$CFG" ] || { echo "No OCI CLI config at $CFG - run: oci setup config" >&2; exit 1; }

cfg() { awk -F= -v k="$1" '/^\[DEFAULT\]/{d=1;next} /^\[/{d=0} d && $1==k {print $2; exit}' "$CFG" | tr -d ' '; }
TENANCY="$(cfg tenancy)"
REGION="${OCI_REGION:-$(cfg region)}"
FINGERPRINT="$(cfg fingerprint)"

echo "Looking up user '$OCI_USERNAME' in tenancy $TENANCY ..."
USER_OCID="$(oci iam user list --compartment-id "$TENANCY" --all \
  --query "data[?name=='${OCI_USERNAME}'].id | [0]" --raw-output)"
if [ -z "$USER_OCID" ] || [ "$USER_OCID" = "null" ]; then
  echo "User '$OCI_USERNAME' not found. In identity-domain tenancies the user name is usually the e-mail;" >&2
  echo "check Identity & Security > Domains > Default > Users for the exact name." >&2
  exit 1
fi
NAMESPACE="$(oci os ns get --query data --raw-output)"
USER_GROUPS="$(oci iam user list-groups --user-id "$USER_OCID" --all --query 'data[].name' --raw-output 2>/dev/null || true)"

cat <<OUT

=== Your OCI account, linked to BizOps ===
User name              : $OCI_USERNAME
User OCID              : $USER_OCID
Tenancy OCID           : $TENANCY
Region                 : $REGION
Object Storage namespace: $NAMESPACE
Groups                 : ${USER_GROUPS:-<none found>}

--- GitHub secrets (Settings > Secrets and variables > Actions) ---
OCI_CLI_USER        = $USER_OCID
OCI_CLI_TENANCY     = $TENANCY
OCI_CLI_FINGERPRINT = $FINGERPRINT
OCI_CLI_REGION      = $REGION
OCI_CLI_KEY_CONTENT = <contents of the API private key file referenced in $CFG>
OCI_AUTH_TOKEN      = <Profile > Auth tokens > Generate token (used for the container registry)>

--- Container registry (OCIR) manual login ---
docker login ${REGION}.ocir.io -u '${NAMESPACE}/${OCI_USERNAME}'   # password = auth token

--- One-time Kubernetes access for the pipeline (after terraform apply) ---
kubectl apply -f deploy/k8s/cicd-rbac.local.yaml   # pre-filled with your OCID (or: sed "s/<CICD_USER_OCID>/${USER_OCID}/" deploy/k8s/cicd-rbac.yaml | kubectl apply -f -)
OUT

case "${USER_GROUPS:-}" in
  *bizops-cicd*|*Administrators*) ;;
  *) echo "NOTE: add $OCI_USERNAME to the 'bizops-cicd' group (or use a dedicated deploy user) so the pipeline policies apply." ;;
esac

if [ "${1:-}" = "--set-github-secrets" ]; then
  command -v gh >/dev/null || { echo "gh CLI not installed" >&2; exit 1; }
  gh secret set OCI_CLI_USER --body "$USER_OCID"
  gh secret set OCI_CLI_TENANCY --body "$TENANCY"
  gh secret set OCI_CLI_FINGERPRINT --body "$FINGERPRINT"
  gh secret set OCI_CLI_REGION --body "$REGION"
  echo "Set 4 GitHub secrets. Add OCI_CLI_KEY_CONTENT and OCI_AUTH_TOKEN yourself (they are private keys/tokens)."
fi

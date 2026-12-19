#!/usr/bin/env bash
# BizOps Agentic AI - public demo on ONE OCI Always Free AMD server (VM.Standard.E2.1.Micro).
#
# Used when free Arm (A1) capacity for the OKE cluster is unavailable. Creates, in its own small
# network so it never interferes with the Terraform-managed OKE setup:
#   VCN 10.50.0.0/16 -> internet gateway -> public subnet (only TCP 80 open) -> 1 micro VM
# The VM's cloud-init adds swap, opens port 80 and runs the published Docker image
# (docker.io/bashir113/bizops-agentic) with podman as a systemd service (restarts on failure/reboot).
#
# usage: demo_vm.sh create|status|destroy
# needs: oci CLI configured (~/.oci/config), OCI_COMPARTMENT_OCID; optional DEMO_IMAGE, DEMO_ADMIN_KEY
set -euo pipefail

ACTION="${1:-status}"
C="${OCI_COMPARTMENT_OCID:?OCI_COMPARTMENT_OCID is required}"
NAME="bizops-demo"
SHAPE="VM.Standard.E2.1.Micro"
IMAGE_REF="${DEMO_IMAGE:-docker.io/bashir113/bizops-agentic:latest}"
TAGS='{"project":"bizops-agentic","purpose":"demo"}'
export SUPPRESS_LABEL_WARNING=True

summary() { if [ -n "${GITHUB_STEP_SUMMARY:-}" ]; then echo "$*" >> "$GITHUB_STEP_SUMMARY"; fi; }
first_id() { grep -oE 'ocid1\.[a-z0-9.]+\.[A-Za-z0-9._-]+' | head -1 || true; }

find_vcn()    { { oci network vcn list -c "$C" --display-name "$NAME-vcn" --lifecycle-state AVAILABLE --query 'data[].id' 2>/dev/null || true; } | first_id; }
find_by_name() { # $1 = resource ("internet-gateway"...), $2 = vcn id, $3 = display name
  { oci network "$1" list -c "$C" --vcn-id "$2" --display-name "$3" --query 'data[].id' 2>/dev/null || true; } | first_id; }
find_vm() {
  { oci compute instance list -c "$C" --display-name "$NAME-vm" --all \
    --query 'data[?"lifecycle-state"!=`TERMINATED` && "lifecycle-state"!=`TERMINATING`].id' 2>/dev/null || true; } | first_id; }
vm_ip() {
  oci compute instance list-vnics --instance-id "$1" --query 'data[0]."public-ip"' --raw-output 2>/dev/null || true; }

cloud_init() {
  cat <<EOF
#!/bin/bash
set -x
# 1 GB of RAM: add 2 GB swap so the Python app and image pull fit comfortably
if [ ! -f /swapfile ]; then
  fallocate -l 2G /swapfile && chmod 600 /swapfile && mkswap /swapfile && swapon /swapfile
  echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi
# firewall-cmd hangs on D-Bus during first boot on these images, so the host firewall is switched off;
# the VCN security list already allows only TCP 80 from the internet (no SSH, nothing else).
timeout 120 systemctl disable --now firewalld || true
# Only the two repositories podman needs: parsing all ~9 enabled repos takes 25+ minutes on 1 GB of RAM
command -v podman || timeout 3000 dnf -y --setopt=install_weak_deps=False --disablerepo='*' \
  --enablerepo=ol8_baseos_latest --enablerepo=ol8_appstream install podman
cat > /etc/systemd/system/bizops.service <<'UNIT'
[Unit]
Description=BizOps Agentic AI demo
After=network-online.target
Wants=network-online.target

[Service]
Restart=always
RestartSec=15
TimeoutStartSec=1200
ExecStartPre=-/usr/bin/podman rm -f bizops
ExecStartPre=/usr/bin/podman pull ${IMAGE_REF}
ExecStart=/usr/bin/podman run --name bizops -p 80:8000 \\
  -e WEB_CONCURRENCY=1 -e BIZOPS_LOG_FORMAT=json -e BIZOPS_OCI_AUTH=none \\
  -e BIZOPS_MASTER_SECRET=${MASTER_SECRET} \\
  -e BIZOPS_API_KEYS=${API_KEYS} \\
  ${IMAGE_REF}
ExecStop=/usr/bin/podman stop -t 10 bizops

[Install]
WantedBy=multi-user.target
UNIT
systemctl daemon-reload
systemctl enable --now bizops.service
EOF
}

create() {
  echo "== network"
  vcn="$(find_vcn)"
  if [ -z "$vcn" ]; then
    vcn="$(oci network vcn create -c "$C" --display-name "$NAME-vcn" --cidr-blocks '["10.50.0.0/16"]' \
            --dns-label bizopsdemo --freeform-tags "$TAGS" --wait-for-state AVAILABLE --query 'data.id' --raw-output)"
  fi
  igw="$(find_by_name internet-gateway "$vcn" "$NAME-igw")"
  if [ -z "$igw" ]; then
    igw="$(oci network internet-gateway create -c "$C" --vcn-id "$vcn" --display-name "$NAME-igw" --is-enabled true \
            --freeform-tags "$TAGS" --wait-for-state AVAILABLE --query 'data.id' --raw-output)"
  fi
  rt="$(find_by_name route-table "$vcn" "$NAME-rt")"
  if [ -z "$rt" ]; then
    rt="$(oci network route-table create -c "$C" --vcn-id "$vcn" --display-name "$NAME-rt" --freeform-tags "$TAGS" \
           --route-rules "[{\"destination\":\"0.0.0.0/0\",\"destinationType\":\"CIDR_BLOCK\",\"networkEntityId\":\"$igw\"}]" \
           --wait-for-state AVAILABLE --query 'data.id' --raw-output)"
  fi
  sl="$(find_by_name security-list "$vcn" "$NAME-sl")"
  if [ -z "$sl" ]; then   # inbound: only HTTP (no SSH: the server is managed through cloud-init only)
    sl="$(oci network security-list create -c "$C" --vcn-id "$vcn" --display-name "$NAME-sl" --freeform-tags "$TAGS" \
           --egress-security-rules '[{"destination":"0.0.0.0/0","protocol":"all","isStateless":false}]' \
           --ingress-security-rules '[{"source":"0.0.0.0/0","protocol":"6","isStateless":false,"tcpOptions":{"destinationPortRange":{"min":80,"max":80}}}]' \
           --wait-for-state AVAILABLE --query 'data.id' --raw-output)"
  fi
  subnet="$(find_by_name subnet "$vcn" "$NAME-subnet")"
  if [ -z "$subnet" ]; then
    subnet="$(oci network subnet create -c "$C" --vcn-id "$vcn" --display-name "$NAME-subnet" --cidr-block 10.50.1.0/24 \
               --dns-label demo --route-table-id "$rt" --security-list-ids "[\"$sl\"]" --freeform-tags "$TAGS" \
               --wait-for-state AVAILABLE --query 'data.id' --raw-output)"
  fi

  echo "== server"
  vm="$(find_vm)"
  if [ -z "$vm" ]; then
    img="$(oci compute image list -c "$C" --operating-system "Oracle Linux" --operating-system-version 8 --shape "$SHAPE" \
            --sort-by TIMECREATED --sort-order DESC --query 'data[].id' | first_id)"
    [ -n "$img" ] || { echo "::error::No Oracle Linux 8 image found for $SHAPE"; exit 1; }
    if [ -n "${DEMO_ADMIN_KEY:-}" ] && ! [[ "$DEMO_ADMIN_KEY" =~ ^[A-Za-z0-9._-]{12,}$ ]]; then
      echo "::error::BIZOPS_ADMIN_API_KEY must be 12+ characters using only letters, digits, dot, dash or underscore."; exit 1
    fi
    MASTER_SECRET="$(openssl rand -hex 24)"
    API_KEYS="${DEMO_ADMIN_KEY:-admin-dev-key}:admin,analyst-dev-key:analyst,viewer-dev-key:viewer"
    userdata="$(cloud_init | base64 -w0)"
    for ad in $(oci iam availability-domain list -c "$C" --query 'data[].name' --raw-output | tr -d '[]", '); do
      echo "-- trying $ad"
      if out="$(oci compute instance launch -c "$C" --availability-domain "$ad" --shape "$SHAPE" --image-id "$img" \
                 --subnet-id "$subnet" --assign-public-ip true --display-name "$NAME-vm" --freeform-tags "$TAGS" \
                 --metadata "{\"user_data\":\"$userdata\"}" --wait-for-state RUNNING --max-wait-seconds 900 \
                 --query 'data.id' --raw-output 2>&1)"; then
        vm="$(echo "$out" | first_id)"; [ -n "$vm" ] && break
      fi
      echo "$out" | grep -iE '"(code|message)"' | head -2 || true
    done
    [ -n "$vm" ] || { echo "::error::Oracle could not start a free AMD server in any availability domain (see messages above)."; exit 1; }
  fi
  ip="$(vm_ip "$vm")"
  echo "Server running: public IP $ip"

  echo "== waiting for the app (first start installs podman and pulls the image: about 10-25 minutes)"
  for i in $(seq 1 150); do
    if curl -fsS --max-time 5 "http://$ip/health" >/dev/null 2>&1; then
      echo "App is up after ~$((i * 10)) s"
      curl -fsS "http://$ip/health"; echo
      echo "Public URL: http://$ip/"
      summary "### BizOps Agentic AI demo is live on OCI"
      summary ""
      summary "**Dashboard:** http://$ip/  ·  **API docs:** http://$ip/docs"
      summary ""
      summary "Log in with the admin key (\`admin-dev-key\` unless the BIZOPS_ADMIN_API_KEY secret is set), \`analyst-dev-key\` or \`viewer-dev-key\`."
      summary "Server: 1 × $SHAPE (Always Free) in your compartment, image \`$IMAGE_REF\`."
      return 0
    fi
    sleep 10
  done
  echo "::error::Server is running ($ip) but the app did not answer within 25 minutes. Re-run 'status' in a few minutes; if it still fails, run 'destroy' then 'create'."
  exit 1
}

status() {
  vm="$(find_vm)"
  if [ -z "$vm" ]; then echo "No demo server exists."; summary "No demo server exists."; return 0; fi
  ip="$(vm_ip "$vm")"
  state="$(oci compute instance get --instance-id "$vm" --query 'data."lifecycle-state"' --raw-output)"
  echo "Server: $state, public IP $ip"
  if curl -fsS --max-time 8 "http://$ip/health"; then
    echo; echo "Public URL: http://$ip/"; summary "Demo is live: http://$ip/  (server $state)"
  else
    echo "App not answering yet"; summary "Server $state at $ip, app not answering yet"
  fi
}

logs() {   # the server's boot console (cloud-init, podman pull, app start) - no SSH needed
  vm="$(find_vm)"; [ -n "$vm" ] || { echo "No demo server exists."; return 0; }
  ch="$(oci compute console-history capture --instance-id "$vm" --wait-for-state SUCCEEDED --query 'data.id' --raw-output)"
  oci compute console-history get-content --instance-console-history-id "$ch" --length 10000000 --file /tmp/console.txt >/dev/null
  # drop ANSI codes, keep the useful lines
  sed 's/\x1b\[[0-9;]*[A-Za-z]//g' /tmp/console.txt | grep -aiE 'cloud-init|podman|bizops|swap|firewall|error|fail|denied|oom|killed|uvicorn|startup' | tail -40
  echo "----- last 60 console lines -----"
  sed 's/\x1b\[[0-9;]*[A-Za-z]//g' /tmp/console.txt | tail -60
  oci compute console-history delete --instance-console-history-id "$ch" --force >/dev/null || true
}

destroy() {
  vm="$(find_vm)"
  if [ -n "$vm" ]; then
    echo "Terminating server"
    oci compute instance terminate --instance-id "$vm" --preserve-boot-volume false --force >/dev/null
    for _ in $(seq 1 60); do
      st="$(oci compute instance get --instance-id "$vm" --query 'data."lifecycle-state"' --raw-output 2>/dev/null || echo TERMINATED)"
      echo "  server state: $st"
      [ "$st" = "TERMINATED" ] && break
      sleep 15
    done
  fi
  vcn="$(find_vcn)"
  if [ -n "$vcn" ]; then
    s="$(find_by_name subnet "$vcn" "$NAME-subnet")"
    if [ -n "$s" ]; then   # the VM's network card can take a minute or two to be released after termination
      for _ in $(seq 1 20); do
        oci network subnet delete --subnet-id "$s" --force --wait-for-state TERMINATED >/dev/null 2>&1 && break
        sleep 15
      done
    fi
    r="$(find_by_name route-table "$vcn" "$NAME-rt")"
    [ -n "$r" ] && oci network route-table delete --rt-id "$r" --force --wait-for-state TERMINATED >/dev/null
    g="$(find_by_name internet-gateway "$vcn" "$NAME-igw")"
    [ -n "$g" ] && oci network internet-gateway delete --ig-id "$g" --force --wait-for-state TERMINATED >/dev/null
    l="$(find_by_name security-list "$vcn" "$NAME-sl")"
    [ -n "$l" ] && oci network security-list delete --security-list-id "$l" --force --wait-for-state TERMINATED >/dev/null
    oci network vcn delete --vcn-id "$vcn" --force --wait-for-state TERMINATED >/dev/null
  fi
  echo "Demo server and its network removed."; summary "Demo server and its network removed."
}

case "$ACTION" in
  create) create ;;
  status) status ;;
  destroy) destroy ;;
  logs) logs ;;
  *) echo "usage: $0 create|status|logs|destroy"; exit 2 ;;
esac

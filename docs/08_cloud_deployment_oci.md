# 8. From code to cloud: GitHub + Docker + OCI

How the platform is built, deployed and scaled. The structure mirrors the "GitHub + Docker + OCI – Working Together" reference picture: a **six-step pipeline**, the **application architecture** on OCI, the **key benefits**, and the **big picture**.

```mermaid
flowchart LR
  S1["① GitHub<br/>Develop<br/>source · version control · PRs"] --> S2["② GitHub Actions<br/>Automate build &amp; test<br/>135 tests × SQLite+PostgreSQL"]
  S2 --> S3["③ Docker<br/>Package<br/>multi-stage, non-root image"]
  S3 --> S4["④ OCI Container Registry<br/>Store securely<br/>private repo, SHA tags, scan"]
  S4 --> S5["⑤ OCI / OKE<br/>Deploy &amp; run<br/>Kubernetes, PostgreSQL, Vault"]
  S5 --> S6["⑥ Monitor &amp; scale<br/>Logging, alarms, HPA,<br/>Cluster Autoscaler"]
```

## 8.0 Deployment profiles: free tier (default) or production

| | **Free-tier profile** (`OCI_PROFILE=free`, default) | **Production profile** (`OCI_PROFILE=production`) |
|---|---|---|
| Kubernetes | OKE **basic** cluster (no control-plane fee) | OKE enhanced cluster (SLA, add-ons, workload identity) |
| Worker nodes | 2 × Ampere A1 Arm (2 OCPU, 12 GB): the Always Free A1 allowance | 3 × E5 x86 + managed Cluster Autoscaler |
| Database | PostgreSQL 16 **in the cluster** on a 50 GB block volume | OCI Database with PostgreSQL (2 instances, daily backups) |
| Secrets | GitHub secrets + values generated once in the cluster | OCI Vault |
| Report archive | Bucket pre-authenticated link (no keys in pods) | Workload identity |
| Load balancer | Always Free 10 Mbps flexible LB | Flexible 10–100 Mbps |
| Environments | one (`bizops` namespace) | staging + production |
| Images | multi-arch (Arm + x86) | x86 |
| Expected cost | **≈ $0** within Always Free limits (registry pruned to 6 images) | see Oracle's Cost Estimator |

What the free profile gives up: automatic *node* scaling (pods still autoscale with the HPA), managed database backups and HA, and keyless OCI access from pods. The application code, guardrails, CI/CD and architecture are identical.

### Free-tier quick start (everything runs from GitHub)
1. **One more GitHub secret:** `BIZOPS_ADMIN_API_KEY` = a password you choose (12+ characters). It's the admin key you type into the dashboard. Optional: `ALERT_EMAIL` (alarm emails), `ANTHROPIC_API_KEY` / `OPENAI_API_KEY` (LLM mode).
2. **Create the infrastructure:** **Actions** tab → **Infrastructure (OCI Terraform)** → **Run workflow** → action **plan** (preview, changes nothing). Then run it again with **apply**, which takes about 15–20 minutes. The summary lists the cluster, bucket and gateway.
3. **Deploy the app:** **Actions** → **CD - build, push to OCIR, deploy to OKE** → **Run workflow** (pushes to `main` also deploy). The first deploy takes about 30–40 minutes, because it builds the image for Arm and creates the database volume. The run summary shows the **HTTPS dashboard URL**.
4. Open the URL and enter your `BIZOPS_ADMIN_API_KEY`.
5. **When you're finished (e.g. after marking):** **Infrastructure** → **Run workflow** → **destroy**. It removes the cluster, load balancer, volumes, gateway route, bucket contents and network.

**Safety net:** in the Oracle console, go to **Billing & Cost Management → Budgets**, create a budget of e.g. £1 with an alert at 100%, and you'll get an email if anything ever starts costing money.

**If apply fails with "Out of host capacity":** free Arm capacity in a region is sometimes exhausted. Re-run **apply** later; it continues where it stopped.

### Fallback: public demo on one Always Free AMD server
When Oracle has no free Arm capacity for the OKE worker nodes (as in uk-london-1, Dec 2026: "Out of host capacity"),
**Actions → Demo server (OCI Always Free) → create** runs the same Docker image on one `VM.Standard.E2.1.Micro`
(1 OCPU, 1 GB, Always Free) in its own small VCN that allows only TCP 80. Cloud-init adds swap, installs podman and runs
the image as a systemd service. The first start takes about 45–60 minutes on this tiny server (package install + image pull);
the run summary prints `http://<public-ip>/`. `status` shows the URL, `logs` shows the boot console, `destroy` removes it.

## 8.1 The six steps, and where each one lives in this repo

| # | Picture | What happens here | Files |
|---|---|---|---|
| 1 | **Develop your application** (GitHub: source code, version control, collaboration) | Python/CrewAI app, SQL schema, HTML dashboard, tests and docs in one repository. Branch, open a PR, review | `app/`, `sql/`, `dashboard/`, `tests/`, `docs/` |
| 2 | **Automate build & test** (GitHub Actions: build code, run tests, deploy pipeline) | **CI** (every push/PR): tests on SQLite *and* PostgreSQL 16, CLI smoke run, Kubernetes manifest validation, `terraform fmt/validate`, hadolint, Docker build + container smoke test, Trivy scan. **CD** (merge to `main`): CI, then build and push, then staging, then production (manual approval). **Infra**: Terraform plan on PR, apply on approval | `.github/workflows/ci.yml`, `cd-oci.yml`, `infra-oci.yml` |
| 3 | **Package your app in containers** (Docker: create containers, consistency, portability) | Multi-stage image (venv built in a builder stage); runtime runs as UID 10001 with a read-only root filesystem, a health check, proxy-header aware uvicorn and JSON logs. The same image runs locally (`docker compose`), in CI and on OKE | `Dockerfile`, `.dockerignore`, `docker-compose.yml` |
| 4 | **Store images securely** (OCI Container Registry: manage, version, secure storage) | Private OCIR repository `bizops/bizops-api` (what OKE runs). Optional public mirror on Docker Hub, `bashir113/bizops-agentic` (portfolio; the image contains no secrets). Images are tagged with the git SHA (immutable reference) plus `latest`, with provenance and SBOM attached. The push is blocked if Trivy finds CRITICAL vulnerabilities | `deploy/terraform/oci/registry.tf`, `cd-oci.yml` (`get-ocir-repository`, `login-ocir`) |
| 5 | **Deploy & run on OCI** (compute and containers, Kubernetes (OKE), databases and storage, networking and security) | OKE enhanced cluster across all availability domains; OCI Database with PostgreSQL (multi-AD, daily backups); Object Storage report archive; OCI Vault for secrets; VCN with public/private tiers; API Gateway; internal Load Balancer. The deploy runs a migration Job, a rolling update, a smoke test and an **automatic rollback** on failure | `deploy/terraform/oci/*.tf`, `deploy/k8s/`, `deploy/scripts/deploy_oke.sh` |
| 6 | **Monitor & scale** (logging and monitoring, auto scaling, high availability) | JSON logs to OCI Logging; API Gateway access/execution logs; `/metrics` (Prometheus); OCI Monitoring alarms (5xx, latency, DB CPU, node CPU) to email; **HPA** (pods 2→10/12) + **OKE Cluster Autoscaler** (nodes); PodDisruptionBudget; zone/host spread; readiness and liveness probes | `monitoring.tf`, `oke.tf`, `deploy/k8s/base/hpa.yaml`, `pdb.yaml`, `deployment.yaml`, `app/api.py` |

## 8.2 Application architecture on OCI

```mermaid
flowchart LR
  subgraph Users
    U1[Android] --- U2[iOS] --- U3[Web] --- U4[Windows] --- U5[macOS]
    WA[WhatsApp customers]
  end
  subgraph Access["Access layer (OCI)"]
    DNS[OCI DNS<br/>CNAME] --> GW[API Gateway<br/>HTTPS · rate limit · CORS · logs]
    GW --> LB[Internal flexible<br/>Load Balancer]
  end
  subgraph OKE["Application and AI services (Docker containers on OKE)"]
    API[Backend API<br/>FastAPI · business logic · auth]
    AG[AI agents<br/>CrewAI: Claude primary,<br/>OpenAI fallback, guardrails]
    BA[Business app<br/>SME AI manager dashboard · PWA]
    INT[Integrations<br/>Email · WhatsApp · webhooks]
    JOB[Jobs<br/>migrate · weekly report CronJob]
  end
  subgraph Data["Data & storage (OCI)"]
    PG[(OCI Database<br/>with PostgreSQL)]
    OS[(Object Storage<br/>report archive)]
    V[(OCI Vault<br/>secrets + KMS key)]
    BK[(Automated DB backups<br/>+ versioned bucket)]
  end
  Users -->|HTTPS| DNS
  WA -->|Meta webhook, HMAC-signed| GW
  LB --> API
  API --- AG --- INT
  API --- BA
  API --> PG
  JOB --> PG
  AG -->|workload identity| OS
  INT -->|SMTP / Graph API| EXT[Email · WhatsApp · Slack/Teams]
  V -.->|deploy-time secrets| OKE
  PG -.-> BK
```

| Picture box | Implementation |
|---|---|
| **Users**: Android, iOS, Web, Windows, macOS | The dashboard is a **Progressive Web App** (manifest, service worker, responsive layout), installable on all five. Native apps can call the same REST API (`BIZOPS_CORS_ORIGINS`, `X-API-Key`). WhatsApp users are served through the inbound webhook |
| **Access layer**: DNS and HTTPS | `oci_dns_rrset` CNAME to the gateway hostname; TLS terminated at the API Gateway (`api_certificate_ocid` from OCI Certificates) |
| **Access layer**: API Gateway | `oci_apigateway_deployment`: per-client-IP rate limit, CORS, access and execution logs, 120 s read timeout for LLM workflows |
| **Access layer**: load balancing | Kubernetes `Service` of type `LoadBalancer`, *internal*, flexible shape (10–100 Mbps). Only the gateway subnet can reach it |
| **Access layer**: authentication | App-level API keys mapped to viewer, analyst and admin roles (keys generated by Terraform and kept in Vault). WhatsApp uses Meta's HMAC signature. Agents authenticate to each other with HMAC-signed messages. Pods authenticate to OCI with **OKE Workload Identity** (no keys) |
| **Backend API**: business logic and APIs | FastAPI (`app/api.py`), Pydantic validation, `/health` `/ready` `/metrics`, request IDs |
| **AI agents**: Claude + OpenAI intelligence | Six identity-aware agents (`app/guardrails/identity.py`). The LLM chain is `LLM_MODEL=anthropic/claude-sonnet-5-5`, then `LLM_FALLBACK_MODEL=openai/gpt-4o-mini`, then deterministic templates. Every fallback is logged as a guardrail event. Numbers always come from tools, never from the LLM |
| **Business apps**: SME AI manager and more | Dashboard: KPIs, reports, approval queue, agent audit, guardrail events, outbox |
| **Integrations**: email, WhatsApp and external APIs | `app/integrations.py`: SMTP (e.g. OCI Email Delivery), WhatsApp Cloud API (outbound and inbound), ops webhooks (Slack or Teams). Dry-run by default; sends final replies only; HTTPS allow-list; per-recipient throttle |
| **Data and storage**: database | OCI Database with PostgreSQL 16, `instance_count = 2` (HA), regionally durable storage, private subnet, port 5432 from workers only |
| **Data and storage**: object storage | `bizops-prod-reports` bucket: KMS-encrypted, versioned; archived after 90 days, deleted after 6 years (UK record-keeping) |
| **Data and storage**: backups | Daily managed DB backups (14-day retention), bucket versioning, Terraform state in a separate bucket |
| **Secure, scalable and highly available infrastructure** | Private subnets with NAT and service gateway; nodes in every AD; HPA + Cluster Autoscaler; PDB; restricted Pod Security; non-root read-only containers |

### Identity and least privilege across the stack

| Principal | Can | Cannot |
|---|---|---|
| `bizops-api` pods (workload identity) | Read and write objects in the reports bucket | Touch any other OCI resource |
| Cluster Autoscaler (workload identity) | Manage node pools and instances in the compartment | Anything outside the compartment |
| GitHub Actions user (`bizops-cicd` group) | Push to OCIR, use the OKE cluster, read secret bundles in *this* vault; `edit` in two namespaces (`cicd-rbac.yaml`) | Cluster-admin, other vaults, IAM changes |
| AI agents (application identities) | Only the tools and tables in their permission set | E.g. the Reporting agent can't read the DB; Integrations can't send drafts or pick recipients |

## 8.3 Key benefits and how this build delivers them

| Benefit | How |
|---|---|
| End-to-end solution (dev to production) | One repo holds the code, tests, image, infrastructure (Terraform), deploy manifests and pipelines |
| Consistent deployments | Immutable SHA-tagged images; the same image is promoted from staging to production; migrations run as Jobs; Kustomize overlays differ only in config |
| Scalable performance | HPA on CPU and memory, Cluster Autoscaler for nodes, flexible LB shape, PostgreSQL read replicas |
| Strong security | Vault-held secrets, workload identity, private subnets, edge rate limiting, Trivy gate, non-root read-only containers, the app's layered guardrails |
| Cost optimised (use only what you need) | Autoscaling down to 2 nodes and 2 pods; flexible LB starts at 10 Mbps; reports move to Archive tier after 90 days; staging shares the cluster and its CronJob is suspended. Use the OCI Cost Estimator for your region and sizes |
| Multi-platform support | PWA installable on Android, iOS, Windows and macOS; CORS-enabled REST API for native apps; WhatsApp channel |

## 8.4 Setup guide (first deployment)

**Account owner:** your OCI username lives in `deploy/oci-account.env`, and alarm emails are set in `deploy/terraform/oci/terraform.tfvars`. Both files are git-ignored, so the address isn't published when you push the repo. Run `deploy/scripts/oci_account_setup.sh` once the OCI CLI is configured (`oci setup config`). It looks up your user OCID, tenancy, region and Object Storage namespace, and prints the exact GitHub secret values, your registry login (`<namespace>/<username>`) and the RBAC command. Add `--set-github-secrets` to write the non-private ones with the `gh` CLI. OCI APIs and the pipeline identify you by **user OCID**, not by email; the script handles that translation.

**Prerequisites:** an OCI tenancy and compartment, a GitHub repository holding this code, and the OCI CLI plus Terraform (or OpenTofu) on your machine for the bootstrap.

1. **IAM for CI/CD:** create a user and group `bizops-cicd`, then add an API signing key (fingerprint and private key) and an **auth token** (for OCIR).
2. **Terraform state bucket:** create a private bucket (e.g. `bizops-terraform-state`) and a *Customer Secret Key* for the S3-compatible backend. Copy `deploy/terraform/oci/backend.hcl.example` to `backend.hcl`.
3. **Phase 1 infrastructure:** copy `terraform.tfvars.example` to `terraform.tfvars`, export `TF_VAR_anthropic_api_key` / `TF_VAR_openai_api_key`, then run:
   ```bash
   cd deploy/terraform/oci
   terraform init -backend-config=backend.hcl && terraform apply
   terraform output        # cluster_id, vault_id, secret_name_prefix, reports_bucket, ...
   ```
   This creates the VCN, OKE and node pool, autoscaler, OCIR, PostgreSQL, buckets, Vault and secrets, IAM, the gateway, logging and alarms.
4. **One-time cluster RBAC** (as an admin): `oci ce cluster create-kubeconfig --cluster-id <cluster_id> ...`, then:
   `sed "s/<CICD_USER_OCID>/<user ocid>/" deploy/k8s/cicd-rbac.yaml | kubectl apply -f -`
5. **GitHub configuration:**
   * **Secrets:** `OCI_CLI_USER`, `OCI_CLI_TENANCY`, `OCI_CLI_FINGERPRINT`, `OCI_CLI_KEY_CONTENT`, `OCI_CLI_REGION`, `OCI_COMPARTMENT_OCID`, `OCI_AUTH_TOKEN`, `OKE_CLUSTER_OCID`, `OCI_VAULT_OCID`
   * **Variables:** `OCI_SECRET_PREFIX` (e.g. `bizops-prod-`), `OCI_REPORTS_BUCKET`, `PRODUCTION_URL`
   * **Environments:** `staging`, `production` (add required reviewers), `infrastructure` (required reviewers)
   * **Docker Hub (optional):** create a personal access token in Docker Hub (Account settings → Personal access tokens, *Read & Write*). Add the variable `DOCKERHUB_USERNAME` = `bashir113` and the secret `DOCKERHUB_TOKEN`. Every release is then also pushed to `docker.io/bashir113/bizops-agentic` (`:<sha>` and `:latest`), and CI pulls base images authenticated
   * For `infra-oci.yml`, also add `TF_STATE_ACCESS_KEY`, `TF_STATE_SECRET_KEY`, `TF_BACKEND_HCL`, `TF_VARS`
6. **First deploy:** push to `main`. The CD workflow builds, scans and pushes to OCIR, then deploys staging (the staging overlay seeds demo data). After approval it deploys production. The last log line prints the **internal LB IP**.
7. **Phase 2 access layer:** set `api_backend_ip` (and optionally `dns_zone_name`, `api_hostname`, `api_certificate_ocid`) and run `terraform apply` again. This creates the API Gateway deployment, the DNS record and the gateway logs. Open `terraform output api_url`.
8. **Get the API keys:** read the `bizops-prod-api-keys` secret in the OCI Console (Vault), or with `oci secrets secret-bundle get-secret-bundle-by-name`. Use the analyst or admin key in the dashboard.
9. **Go live with integrations (optional):**
   * *Email:* set up OCI Email Delivery (approved sender plus SMTP credentials). Set `BIZOPS_SMTP_HOST` / `BIZOPS_SMTP_USER` in `deploy/k8s/overlays/production/config.env`, and the password via `TF_VAR_smtp_password`.
   * *WhatsApp:* in Meta's developer console, set the callback URL to `https://<api_url>/api/integrations/whatsapp/webhook`, with the verify token from secret `bizops-prod-whatsapp-verify-token`. Supply `TF_VAR_whatsapp_token` and `TF_VAR_whatsapp_app_secret`, and set `BIZOPS_WHATSAPP_PHONE_NUMBER_ID`.
   * Production already has `BIZOPS_INTEGRATIONS_LIVE=true`. Until credentials exist, messages stay in the outbox as dry runs.

## 8.5 Operating the platform

| Task | How |
|---|---|
| Release | Merge to `main`, which deploys staging and then production with approval |
| Roll back | Automatic on a failed rollout. Manually: `kubectl -n bizops rollout undo deployment/bizops-api`, or re-run CD on an older commit |
| Scale | Automatic (HPA and Cluster Autoscaler). Raise the limits with `node_pool_max` (Terraform) or `maxReplicas` (overlay) |
| Logs | `kubectl -n bizops logs deploy/bizops-api` (JSON); API Gateway logs in the OCI Logging log group `bizops-prod-logs` |
| Alerts | OCI Monitoring alarms send to the ONS topic and then email. Confirm the subscription email first |
| Weekly report | CronJob, Monday 07:00 Europe/London. Run it now with `kubectl -n bizops create job --from=cronjob/bizops-weekly-report manual-1` |
| Restore DB | From the managed backups in the OCI Console (new DB system from backup), then update the `database-url` secret and redeploy |
| Rotate secrets | Create a new Vault secret version and re-run the deploy; it rebuilds `bizops-secrets` and rolls the pods |

## 8.6 What was verified before hand-over

| Artefact | Verification performed | Not covered (do on first real run) |
|---|---|---|
| Application | 113 automated tests, each run against **SQLite and PostgreSQL 16**; production-style run (uvicorn workers, proxy headers, JSON logs) on PostgreSQL; dashboard checked on desktop and mobile | Real LLM calls (tests use a scripted CrewAI LLM, including a simulated Claude outage with fallback) |
| Kubernetes | Both overlays rendered and validated against the Kubernetes 1.33 OpenAPI schema; hardening policy check (`scripts/validate_k8s.py`); RBAC manifest validated | Apply to a live OKE cluster |
| Terraform | HCL parsed; every `var` / `local` / resource reference resolved; layout checked against `terraform fmt` rules; arguments checked against the OCI provider docs for the PostgreSQL DB system and OKE add-on | `terraform validate` / `plan` against the real provider (CI runs `validate`, and `infra-oci.yml` runs the plan) |
| Pipelines | `actionlint` (with shellcheck) clean; deploy script shellcheck clean; Oracle action versions taken from their READMEs | First run on GitHub-hosted runners |
| Container | Dockerfile parsed; the image's start command exercised natively | `docker build`: the CI `container` job builds, starts and smoke-tests the image |

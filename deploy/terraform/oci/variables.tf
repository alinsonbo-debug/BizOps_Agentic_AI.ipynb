# ---------------------------------------------------------------- core
variable "tenancy_ocid" {
  type        = string
  description = "Tenancy OCID (needed for availability domains and IAM policies)."
}

variable "compartment_ocid" {
  type        = string
  description = "Compartment that will hold every BizOps resource."
}

variable "region" {
  type        = string
  default     = "uk-london-1"
  description = "OCI region identifier."
}

variable "profile" {
  type        = string
  default     = "free"
  description = "free = Always Free resources only (basic OKE cluster, Arm nodes, in-cluster PostgreSQL, no Vault); production = enhanced OKE, managed PostgreSQL, Vault, autoscaler."
  validation {
    condition     = contains(["free", "production"], var.profile)
    error_message = "profile must be \"free\" or \"production\"."
  }
}

variable "project" {
  type    = string
  default = "bizops"
}

variable "environment" {
  type    = string
  default = "prod"
}

# ---------------------------------------------------------------- network
variable "vcn_cidr" {
  type    = string
  default = "10.20.0.0/16"
}

variable "admin_cidrs" {
  type        = list(string)
  default     = ["0.0.0.0/0"]
  description = "CIDRs allowed to reach the Kubernetes API endpoint (restrict to your office/VPN and GitHub runners)."
}

# ---------------------------------------------------------------- OKE
variable "kubernetes_version" {
  type        = string
  default     = ""
  description = "e.g. v1.33.1. Empty = newest version OKE offers in the region."
}

variable "node_shape" {
  type    = string
  default = "VM.Standard.E5.Flex"
}

variable "node_ocpus" {
  type    = number
  default = 2
}

variable "node_memory_gbs" {
  type    = number
  default = 16
}

variable "node_count" {
  type    = number
  default = 3
}

variable "node_pool_min" {
  type    = number
  default = 2
}

variable "node_pool_max" {
  type    = number
  default = 6
}

variable "k8s_namespaces" {
  type        = list(string)
  default     = ["bizops", "bizops-staging"]
  description = "Namespaces whose bizops-api service account gets workload-identity access."
}

variable "k8s_service_account" {
  type    = string
  default = "bizops-api"
}

# ---------------------------------------------------------------- database
variable "db_version" {
  type    = string
  default = "16"
}

variable "db_shape" {
  type        = string
  default     = "VM.Standard.E4.Flex"
  description = "OCI Database with PostgreSQL shape (see the /shapes API for your region)."
}

variable "db_ocpus" {
  type    = number
  default = 2
}

variable "db_memory_gbs" {
  type    = number
  default = 32
}

variable "db_instance_count" {
  type        = number
  default     = 2
  description = "1 primary + read replicas; 2+ gives high availability across ADs."
}

variable "db_admin_username" {
  type    = string
  default = "bizops_admin"
}

variable "db_backup_retention_days" {
  type    = number
  default = 14
}

# ---------------------------------------------------------------- storage
variable "report_retention_days" {
  type        = number
  default     = 2190
  description = "Archived reports are kept 6 years (typical UK accounting record retention), then deleted."
}

variable "report_archive_after_days" {
  type    = number
  default = 90
}

# ---------------------------------------------------------------- access layer
variable "api_backend_ip" {
  type        = string
  default     = ""
  description = "Private IP of the OKE internal load balancer (kubectl -n bizops get svc bizops-api). Empty = API Gateway deployment not created yet (two-phase bootstrap)."
}

variable "api_certificate_ocid" {
  type        = string
  default     = ""
  description = "OCI Certificates certificate for the custom HTTPS hostname (optional)."
}

variable "dns_zone_name" {
  type        = string
  default     = ""
  description = "OCI DNS zone (e.g. example.com). Empty = skip DNS record."
}

variable "api_hostname" {
  type    = string
  default = ""
}

variable "cors_allowed_origins" {
  type    = list(string)
  default = ["*"]
}

variable "gateway_rate_limit_rps" {
  type    = number
  default = 50
}

# ---------------------------------------------------------------- secrets (stored in OCI Vault)
variable "anthropic_api_key" {
  type      = string
  default   = ""
  sensitive = true
}

variable "openai_api_key" {
  type      = string
  default   = ""
  sensitive = true
}

variable "whatsapp_token" {
  type      = string
  default   = ""
  sensitive = true
}

variable "whatsapp_app_secret" {
  type      = string
  default   = ""
  sensitive = true
}

variable "smtp_password" {
  type      = string
  default   = ""
  sensitive = true
}

# ---------------------------------------------------------------- ops
variable "alert_email" {
  type        = string
  default     = ""
  description = "Email subscribed to the monitoring alarm topic (confirm the subscription email)."
}

variable "cicd_group_name" {
  type        = string
  default     = ""
  description = "Existing IAM group of a dedicated GitHub Actions deploy user. Empty = skip (the deploy user is an administrator)."
}

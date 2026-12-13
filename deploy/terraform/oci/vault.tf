# production profile: secrets live in OCI Vault; GitHub Actions reads them at deploy time and creates
# the Kubernetes secret. The free profile skips Vault (key versions are billable): the pipeline
# builds the Kubernetes secret from GitHub secrets plus values generated once inside the cluster.

resource "oci_kms_vault" "main" {
  count          = local.free ? 0 : 1
  compartment_id = var.compartment_ocid
  display_name   = "${local.name}-vault"
  vault_type     = "DEFAULT"
  freeform_tags  = local.tags
}

resource "oci_kms_key" "main" {
  count               = local.free ? 0 : 1
  compartment_id      = var.compartment_ocid
  display_name        = "${local.name}-key"
  management_endpoint = oci_kms_vault.main[0].management_endpoint
  protection_mode     = "SOFTWARE"
  key_shape {
    algorithm = "AES"
    length    = 32
  }
}

resource "random_password" "master_secret" {
  count   = local.free ? 0 : 1
  length  = 48
  special = false
}

resource "random_password" "api_key" {
  for_each = local.free ? toset([]) : toset(["admin", "analyst", "viewer"])
  length   = 40
  special  = false
}

resource "random_password" "whatsapp_verify" {
  count   = local.free ? 0 : 1
  length  = 32
  special = false
}

locals {
  generated_secrets = {
    "database-url"          = local.database_url
    "master-secret"         = local.free ? "" : random_password.master_secret[0].result
    "api-keys"              = join(",", [for role, p in random_password.api_key : "${p.result}:${role}"])
    "whatsapp-verify-token" = local.free ? "" : random_password.whatsapp_verify[0].result
  }
  provided_secrets = {
    "anthropic-api-key"   = var.anthropic_api_key
    "openai-api-key"      = var.openai_api_key
    "whatsapp-token"      = var.whatsapp_token
    "whatsapp-app-secret" = var.whatsapp_app_secret
    "smtp-password"       = var.smtp_password
  }
  # only create Vault secrets for values that were supplied (secret content can't be empty)
  provided_secret_names = local.free ? toset([]) : nonsensitive(toset([for k, v in local.provided_secrets : k if v != ""]))
}

resource "oci_vault_secret" "generated" {
  # literal key list: keys of a map holding sensitive values can't drive for_each
  for_each       = local.free ? toset([]) : toset(["database-url", "master-secret", "api-keys", "whatsapp-verify-token"])
  compartment_id = var.compartment_ocid
  vault_id       = oci_kms_vault.main[0].id
  key_id         = oci_kms_key.main[0].id
  secret_name    = "${local.name}-${each.key}"
  freeform_tags  = local.tags
  secret_content {
    content_type = "BASE64"
    content      = base64encode(local.generated_secrets[each.key])
  }
}

resource "oci_vault_secret" "provided" {
  for_each       = local.provided_secret_names
  compartment_id = var.compartment_ocid
  vault_id       = oci_kms_vault.main[0].id
  key_id         = oci_kms_key.main[0].id
  secret_name    = "${local.name}-${each.key}"
  freeform_tags  = local.tags
  secret_content {
    content_type = "BASE64"
    content      = base64encode(local.provided_secrets[each.key])
  }
}

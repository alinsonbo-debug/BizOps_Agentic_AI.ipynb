output "cluster_id" {
  value       = oci_containerengine_cluster.oke.id
  description = "GitHub secret OKE_CLUSTER_OCID"
}

output "ocir_repository" {
  value       = oci_artifacts_container_repository.api.display_name
  description = "Repository name used by get-ocir-repository"
}

output "ocir_image_prefix" {
  value = "${var.region}.ocir.io/${local.namespace}/${oci_artifacts_container_repository.api.display_name}"
}

output "objectstorage_namespace" {
  value = local.namespace
}

output "reports_bucket" {
  value = oci_objectstorage_bucket.reports.name
}

output "vault_id" {
  value       = oci_kms_vault.main.id
  description = "GitHub secret OCI_VAULT_OCID (deploy job reads app secrets from here)"
}

output "secret_name_prefix" {
  value = "${local.name}-"
}

output "db_private_ip" {
  value = local.db_host
}

output "api_gateway_hostname" {
  value = oci_apigateway_gateway.main.hostname
}

output "api_url" {
  value = var.api_hostname != "" ? "https://${var.api_hostname}" : "https://${oci_apigateway_gateway.main.hostname}"
}

output "lb_subnet_id" {
  value = oci_core_subnet.lb.id
}

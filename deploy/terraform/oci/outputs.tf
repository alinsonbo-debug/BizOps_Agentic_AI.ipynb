output "cluster_id" {
  value       = oci_containerengine_cluster.oke.id
  description = "GitHub secret OKE_CLUSTER_OCID"
}

output "profile" {
  value = var.profile
}

output "cluster_name" {
  value       = oci_containerengine_cluster.oke.name
  description = "The deploy workflow finds the cluster by this name"
}

output "api_gateway_id" {
  value = oci_apigateway_gateway.main.id
}

output "objectstorage_namespace" {
  value = local.namespace
}

output "reports_bucket" {
  value = oci_objectstorage_bucket.reports.name
}

output "vault_id" {
  value       = local.free ? "" : oci_kms_vault.main[0].id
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

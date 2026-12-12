# Identity: least-privilege policies for (1) the application pods via OKE Workload Identity,
# (2) the Cluster Autoscaler add-on, (3) OCI services, (4) the GitHub Actions deploy user.

locals {
  cluster_id = oci_containerengine_cluster.oke.id
  workload_conditions = [
    for ns in var.k8s_namespaces :
    "request.principal.type = 'workload', request.principal.namespace = '${ns}', request.principal.service_account = '${var.k8s_service_account}', request.principal.cluster_id = '${local.cluster_id}'"
  ]
  ca_condition = "request.principal.type = 'workload', request.principal.namespace = 'kube-system', request.principal.service_account = 'cluster-autoscaler', request.principal.cluster_id = '${local.cluster_id}'"
}

# (1) bizops-api pods may only write/read objects in the reports bucket - no keys in the cluster
resource "oci_identity_policy" "workload" {
  compartment_id = var.compartment_ocid
  name           = "${local.name}-workload-identity"
  description    = "bizops-api service account -> report archive bucket only"
  statements = flatten([for c in local.workload_conditions : [
    "Allow any-user to manage objects in compartment id ${var.compartment_ocid} where all {${c}, target.bucket.name = '${oci_objectstorage_bucket.reports.name}'}",
    "Allow any-user to read buckets in compartment id ${var.compartment_ocid} where all {${c}, target.bucket.name = '${oci_objectstorage_bucket.reports.name}'}",
    "Allow any-user to read objectstorage-namespaces in compartment id ${var.compartment_ocid} where all {${c}}",
  ]])
}

# (2) Cluster Autoscaler add-on (authType = workload)
resource "oci_identity_policy" "cluster_autoscaler" {
  compartment_id = var.compartment_ocid
  name           = "${local.name}-cluster-autoscaler"
  description    = "OKE managed Cluster Autoscaler"
  statements = [
    "Allow any-user to manage cluster-node-pools in compartment id ${var.compartment_ocid} where all {${local.ca_condition}}",
    "Allow any-user to manage instance-family in compartment id ${var.compartment_ocid} where all {${local.ca_condition}}",
    "Allow any-user to use subnets in compartment id ${var.compartment_ocid} where all {${local.ca_condition}}",
    "Allow any-user to read virtual-network-family in compartment id ${var.compartment_ocid} where all {${local.ca_condition}}",
    "Allow any-user to use vnics in compartment id ${var.compartment_ocid} where all {${local.ca_condition}}",
    "Allow any-user to inspect compartments in compartment id ${var.compartment_ocid} where all {${local.ca_condition}}",
  ]
}

# (3) Object Storage service: lifecycle policies + customer-managed key encryption
resource "oci_identity_policy" "objectstorage_service" {
  compartment_id = var.compartment_ocid
  name           = "${local.name}-objectstorage-service"
  description    = "Object Storage lifecycle + KMS"
  statements = [
    "Allow service objectstorage-${var.region} to manage object-family in compartment id ${var.compartment_ocid}",
    "Allow service objectstorage-${var.region} to use keys in compartment id ${var.compartment_ocid}",
  ]
}

# (4) GitHub Actions deploy identity: push images, deploy to OKE, read deploy-time secrets
resource "oci_identity_policy" "cicd" {
  compartment_id = var.compartment_ocid
  name           = "${local.name}-cicd"
  description    = "GitHub Actions: OCIR push, OKE deploy, Vault secret read"
  statements = [
    "Allow group ${var.cicd_group_name} to manage repos in compartment id ${var.compartment_ocid}",
    "Allow group ${var.cicd_group_name} to read objectstorage-namespaces in compartment id ${var.compartment_ocid}",
    "Allow group ${var.cicd_group_name} to use clusters in compartment id ${var.compartment_ocid}",
    "Allow group ${var.cicd_group_name} to read secret-bundles in compartment id ${var.compartment_ocid} where target.vault.id = '${oci_kms_vault.main.id}'",
    "Allow group ${var.cicd_group_name} to read secrets in compartment id ${var.compartment_ocid} where target.vault.id = '${oci_kms_vault.main.id}'",
  ]
}

data "oci_identity_availability_domains" "ads" {
  compartment_id = var.tenancy_ocid
}

data "oci_objectstorage_namespace" "ns" {
  compartment_id = var.compartment_ocid
}

data "oci_core_services" "all" {
  filter {
    name   = "name"
    values = ["All .* Services In Oracle Services Network"]
    regex  = true
  }
}

locals {
  free      = var.profile == "free"
  name      = "${var.project}-${var.environment}"
  ads       = [for ad in data.oci_identity_availability_domains.ads.availability_domains : ad.name]
  namespace = data.oci_objectstorage_namespace.ns.namespace
  osn_cidr  = data.oci_core_services.all.services[0].cidr_block
  tags      = { project = var.project, environment = var.environment, managed_by = "terraform" }

  cidr_api_endpoint = cidrsubnet(var.vcn_cidr, 12, 0) # /28
  cidr_lb           = cidrsubnet(var.vcn_cidr, 8, 10) # /24
  cidr_workers      = cidrsubnet(var.vcn_cidr, 8, 20) # /24
  cidr_db           = cidrsubnet(var.vcn_cidr, 8, 30) # /24
  cidr_apigw        = cidrsubnet(var.vcn_cidr, 8, 40) # /24
}

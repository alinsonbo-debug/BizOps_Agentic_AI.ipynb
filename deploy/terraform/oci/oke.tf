# Step 5 of the pipeline: OKE (Oracle Kubernetes Engine) runs the Docker containers.
# profile = "free":       BASIC cluster (no control-plane fee) on Always Free Arm (Ampere A1) nodes:
#                         2 nodes x 2 OCPU x 12 GB = the full Always Free A1 allowance (4 OCPU / 24 GB).
# profile = "production": ENHANCED cluster (OKE Workload Identity + managed Cluster Autoscaler add-on).

data "oci_containerengine_cluster_option" "opts" {
  cluster_option_id = "all"
}

data "oci_containerengine_node_pool_option" "opts" {
  node_pool_option_id = "all"
}

locals {
  node_shape      = local.free ? "VM.Standard.A1.Flex" : var.node_shape
  node_ocpus      = local.free ? 2 : var.node_ocpus
  node_memory_gbs = local.free ? 12 : var.node_memory_gbs
  node_count      = local.free ? 2 : var.node_count
  # Oracle Linux OKE node images per Kubernetes version, for the profile's CPU architecture, non-GPU
  images_by_version = {
    for v in data.oci_containerengine_cluster_option.opts.kubernetes_versions : v => [
      for s in data.oci_containerengine_node_pool_option.opts.sources : s.image_id
      if length(regexall("Oracle-Linux-8.*-OKE-${trimprefix(v, "v")}-", s.source_name)) > 0
      && length(regexall("GPU", s.source_name)) == 0
      && (local.free ? length(regexall("aarch64", s.source_name)) > 0 : length(regexall("aarch64", s.source_name)) == 0)
    ]
  }
  # newest version that actually has node images for this architecture (unless pinned)
  k8s_version   = coalesce(var.kubernetes_version, reverse(sort([for v, imgs in local.images_by_version : v if length(imgs) > 0]))[0])
  node_image_id = local.images_by_version[local.k8s_version][0]
}

resource "oci_containerengine_cluster" "oke" {
  compartment_id     = var.compartment_ocid
  name               = "${local.name}-oke"
  kubernetes_version = local.k8s_version
  vcn_id             = oci_core_vcn.main.id
  type               = local.free ? "BASIC_CLUSTER" : "ENHANCED_CLUSTER"
  freeform_tags      = local.tags

  cluster_pod_network_options {
    cni_type = "FLANNEL_OVERLAY"
  }

  endpoint_config {
    is_public_ip_enabled = true # restricted by admin_cidrs; use a private endpoint + self-hosted runner for stricter setups
    subnet_id            = oci_core_subnet.api_endpoint.id
  }

  options {
    service_lb_subnet_ids = [oci_core_subnet.lb.id]
    kubernetes_network_config {
      pods_cidr     = "10.244.0.0/16"
      services_cidr = "10.96.0.0/16"
    }
    persistent_volume_config {
      freeform_tags = local.tags
    }
    service_lb_config {
      freeform_tags = local.tags
    }
  }
}

# Not every availability domain offers every shape (e.g. the free Ampere A1 shape in some
# regions), so only place nodes in the domains that list the chosen shape.
data "oci_core_shapes" "node" {
  for_each            = toset(local.ads)
  compartment_id      = var.compartment_ocid
  availability_domain = each.value
  filter {
    name   = "name"
    values = [local.node_shape]
  }
}

locals {
  node_ads = [for ad in local.ads : ad if length(data.oci_core_shapes.node[ad].shapes) > 0]
}

resource "oci_containerengine_node_pool" "default" {
  cluster_id         = oci_containerengine_cluster.oke.id
  compartment_id     = var.compartment_ocid
  name               = "${local.name}-np"
  kubernetes_version = local.k8s_version
  node_shape         = local.node_shape
  freeform_tags      = local.tags

  node_shape_config {
    ocpus         = local.node_ocpus
    memory_in_gbs = local.node_memory_gbs
  }

  node_source_details {
    source_type             = "IMAGE"
    image_id                = local.node_image_id
    boot_volume_size_in_gbs = 50 # 2 x 50 GB + 50 GB database volume stays inside the 200 GB free allowance
  }

  node_config_details {
    size = local.node_count
    # spread nodes over every availability domain that offers the shape (high availability)
    dynamic "placement_configs" {
      for_each = local.node_ads
      content {
        availability_domain = placement_configs.value
        subnet_id           = oci_core_subnet.workers.id
      }
    }
    node_pool_pod_network_option_details {
      cni_type = "FLANNEL_OVERLAY"
    }
  }

  initial_node_labels {
    key   = "workload"
    value = "bizops"
  }

  lifecycle {
    ignore_changes = [node_config_details[0].size] # owned by the Cluster Autoscaler after creation
    precondition {
      condition     = length(local.node_ads) > 0
      error_message = "The node shape is not offered in any availability domain of this region/tenancy."
    }
  }
}

# Step 6 (scale): managed Cluster Autoscaler adds/removes worker nodes when pods
# (scaled by the HorizontalPodAutoscaler) don't fit.
resource "oci_containerengine_addon" "cluster_autoscaler" {
  count                            = local.free ? 0 : 1 # add-ons need an enhanced cluster
  cluster_id                       = oci_containerengine_cluster.oke.id
  addon_name                       = "ClusterAutoscaler"
  remove_addon_resources_on_delete = true

  configurations {
    key   = "authType"
    value = "workload"
  }
  configurations {
    key   = "nodes"
    value = "${var.node_pool_min}:${var.node_pool_max}:${oci_containerengine_node_pool.default.id}"
  }
}

# Step 5 of the pipeline: OKE (Oracle Kubernetes Engine) runs the Docker containers.
# ENHANCED cluster -> required for OKE Workload Identity and the managed Cluster Autoscaler add-on.

data "oci_containerengine_cluster_option" "opts" {
  cluster_option_id = "all"
}

locals {
  k8s_version = coalesce(var.kubernetes_version, reverse(sort(data.oci_containerengine_cluster_option.opts.kubernetes_versions))[0])
}

data "oci_containerengine_node_pool_option" "opts" {
  node_pool_option_id = "all"
}

locals {
  # Newest Oracle Linux OKE image matching the cluster version, x86, non-GPU
  node_image_id = [
    for s in data.oci_containerengine_node_pool_option.opts.sources : s.image_id
    if length(regexall("Oracle-Linux-8.*-OKE-${trimprefix(local.k8s_version, "v")}-", s.source_name)) > 0
    && length(regexall("aarch64|GPU", s.source_name)) == 0
  ][0]
}

resource "oci_containerengine_cluster" "oke" {
  compartment_id     = var.compartment_ocid
  name               = "${local.name}-oke"
  kubernetes_version = local.k8s_version
  vcn_id             = oci_core_vcn.main.id
  type               = "ENHANCED_CLUSTER"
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

resource "oci_containerengine_node_pool" "default" {
  cluster_id         = oci_containerengine_cluster.oke.id
  compartment_id     = var.compartment_ocid
  name               = "${local.name}-np"
  kubernetes_version = local.k8s_version
  node_shape         = var.node_shape
  freeform_tags      = local.tags

  node_shape_config {
    ocpus         = var.node_ocpus
    memory_in_gbs = var.node_memory_gbs
  }

  node_source_details {
    source_type             = "IMAGE"
    image_id                = local.node_image_id
    boot_volume_size_in_gbs = 60
  }

  node_config_details {
    size = var.node_count
    # spread nodes over every availability domain in the region (high availability)
    dynamic "placement_configs" {
      for_each = local.ads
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
  }
}

# Step 6 (scale): managed Cluster Autoscaler adds/removes worker nodes when pods
# (scaled by the HorizontalPodAutoscaler) don't fit.
resource "oci_containerengine_addon" "cluster_autoscaler" {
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

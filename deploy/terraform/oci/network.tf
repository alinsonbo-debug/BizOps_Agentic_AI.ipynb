# VCN with five tiers (matches the "Access Layer" -> "Application" -> "Data" picture):
#   public : API Gateway, Kubernetes API endpoint
#   private: internal Load Balancer, OKE worker nodes, PostgreSQL
# Security lists follow Oracle's OKE flannel reference configuration.

resource "oci_core_vcn" "main" {
  compartment_id = var.compartment_ocid
  cidr_blocks    = [var.vcn_cidr]
  display_name   = "${local.name}-vcn"
  dns_label      = substr(replace(var.project, "-", ""), 0, 15)
  freeform_tags  = local.tags
}

resource "oci_core_internet_gateway" "igw" {
  compartment_id = var.compartment_ocid
  vcn_id         = oci_core_vcn.main.id
  display_name   = "${local.name}-igw"
}

resource "oci_core_nat_gateway" "nat" {
  compartment_id = var.compartment_ocid
  vcn_id         = oci_core_vcn.main.id
  display_name   = "${local.name}-nat"
}

resource "oci_core_service_gateway" "sgw" {
  compartment_id = var.compartment_ocid
  vcn_id         = oci_core_vcn.main.id
  display_name   = "${local.name}-sgw"
  services {
    service_id = data.oci_core_services.all.services[0].id
  }
}

resource "oci_core_route_table" "public" {
  compartment_id = var.compartment_ocid
  vcn_id         = oci_core_vcn.main.id
  display_name   = "${local.name}-rt-public"
  route_rules {
    destination       = "0.0.0.0/0"
    destination_type  = "CIDR_BLOCK"
    network_entity_id = oci_core_internet_gateway.igw.id
  }
}

resource "oci_core_route_table" "private" {
  compartment_id = var.compartment_ocid
  vcn_id         = oci_core_vcn.main.id
  display_name   = "${local.name}-rt-private"
  route_rules {
    destination       = "0.0.0.0/0" # image pulls from OCIR, LLM APIs, WhatsApp/SMTP
    destination_type  = "CIDR_BLOCK"
    network_entity_id = oci_core_nat_gateway.nat.id
  }
  route_rules {
    destination       = local.osn_cidr # OCI services (Object Storage, Vault, Logging) stay on Oracle's backbone
    destination_type  = "SERVICE_CIDR_BLOCK"
    network_entity_id = oci_core_service_gateway.sgw.id
  }
}

# ---------------------------------------------------------------- security lists
resource "oci_core_security_list" "api_endpoint" {
  compartment_id = var.compartment_ocid
  vcn_id         = oci_core_vcn.main.id
  display_name   = "${local.name}-sl-k8s-api"

  dynamic "ingress_security_rules" {
    for_each = var.admin_cidrs
    content {
      protocol    = "6"
      source      = ingress_security_rules.value
      description = "kubectl / CI access to the Kubernetes API"
      tcp_options {
        min = 6443
        max = 6443
      }
    }
  }
  ingress_security_rules {
    protocol = "6"
    source   = local.cidr_workers
    tcp_options {
      min = 6443
      max = 6443
    }
  }
  ingress_security_rules {
    protocol = "6"
    source   = local.cidr_workers
    tcp_options {
      min = 12250
      max = 12250
    }
  }
  ingress_security_rules {
    protocol = "1"
    source   = local.cidr_workers
    icmp_options {
      type = 3
      code = 4
    }
  }
  egress_security_rules {
    protocol         = "6"
    destination      = local.osn_cidr
    destination_type = "SERVICE_CIDR_BLOCK"
    tcp_options {
      min = 443
      max = 443
    }
  }
  egress_security_rules {
    protocol    = "6"
    destination = local.cidr_workers
  }
  egress_security_rules {
    protocol    = "1"
    destination = local.cidr_workers
    icmp_options {
      type = 3
      code = 4
    }
  }
}

resource "oci_core_security_list" "workers" {
  compartment_id = var.compartment_ocid
  vcn_id         = oci_core_vcn.main.id
  display_name   = "${local.name}-sl-workers"

  ingress_security_rules {
    protocol    = "all"
    source      = local.cidr_workers
    description = "pod-to-pod / node-to-node"
  }
  ingress_security_rules {
    protocol = "6"
    source   = local.cidr_api_endpoint
  }
  ingress_security_rules {
    protocol = "1"
    source   = "0.0.0.0/0"
    icmp_options {
      type = 3
      code = 4
    }
  }
  ingress_security_rules {
    protocol    = "6"
    source      = local.cidr_lb
    description = "load balancer -> NodePorts"
    tcp_options {
      min = 30000
      max = 32767
    }
  }
  ingress_security_rules {
    protocol    = "6"
    source      = local.cidr_lb
    description = "load balancer health checks (kube-proxy)"
    tcp_options {
      min = 10256
      max = 10256
    }
  }
  egress_security_rules {
    protocol    = "all"
    destination = "0.0.0.0/0"
    description = "via NAT: OCIR, LLM providers, WhatsApp/SMTP; via SGW: OCI services"
  }
}

resource "oci_core_security_list" "lb" {
  compartment_id = var.compartment_ocid
  vcn_id         = oci_core_vcn.main.id
  display_name   = "${local.name}-sl-lb"

  ingress_security_rules {
    protocol    = "6"
    source      = local.cidr_apigw
    description = "only the API Gateway may reach the internal load balancer"
    tcp_options {
      min = 80
      max = 80
    }
  }
  egress_security_rules {
    protocol    = "6"
    destination = local.cidr_workers
    tcp_options {
      min = 30000
      max = 32767
    }
  }
  egress_security_rules {
    protocol    = "6"
    destination = local.cidr_workers
    tcp_options {
      min = 10256
      max = 10256
    }
  }
}

resource "oci_core_security_list" "apigw" {
  compartment_id = var.compartment_ocid
  vcn_id         = oci_core_vcn.main.id
  display_name   = "${local.name}-sl-apigw"

  ingress_security_rules {
    protocol    = "6"
    source      = "0.0.0.0/0"
    description = "HTTPS from users (web, Android, iOS, Windows, macOS)"
    tcp_options {
      min = 443
      max = 443
    }
  }
  egress_security_rules {
    protocol    = "6"
    destination = local.cidr_lb
    tcp_options {
      min = 80
      max = 80
    }
  }
}

resource "oci_core_security_list" "db" {
  compartment_id = var.compartment_ocid
  vcn_id         = oci_core_vcn.main.id
  display_name   = "${local.name}-sl-db"

  ingress_security_rules {
    protocol    = "6"
    source      = local.cidr_workers
    description = "PostgreSQL from OKE workers only"
    tcp_options {
      min = 5432
      max = 5432
    }
  }
}

# ---------------------------------------------------------------- subnets (regional)
resource "oci_core_subnet" "api_endpoint" {
  compartment_id    = var.compartment_ocid
  vcn_id            = oci_core_vcn.main.id
  cidr_block        = local.cidr_api_endpoint
  display_name      = "${local.name}-sn-k8s-api"
  dns_label         = "k8sapi"
  route_table_id    = oci_core_route_table.public.id
  security_list_ids = [oci_core_security_list.api_endpoint.id]
}

resource "oci_core_subnet" "lb" {
  compartment_id             = var.compartment_ocid
  vcn_id                     = oci_core_vcn.main.id
  cidr_block                 = local.cidr_lb
  display_name               = "${local.name}-sn-lb"
  dns_label                  = "lb"
  prohibit_public_ip_on_vnic = true
  route_table_id             = oci_core_route_table.private.id
  security_list_ids          = [oci_core_security_list.lb.id]
}

resource "oci_core_subnet" "workers" {
  compartment_id             = var.compartment_ocid
  vcn_id                     = oci_core_vcn.main.id
  cidr_block                 = local.cidr_workers
  display_name               = "${local.name}-sn-workers"
  dns_label                  = "workers"
  prohibit_public_ip_on_vnic = true
  route_table_id             = oci_core_route_table.private.id
  security_list_ids          = [oci_core_security_list.workers.id]
}

resource "oci_core_subnet" "db" {
  compartment_id             = var.compartment_ocid
  vcn_id                     = oci_core_vcn.main.id
  cidr_block                 = local.cidr_db
  display_name               = "${local.name}-sn-db"
  dns_label                  = "db"
  prohibit_public_ip_on_vnic = true
  route_table_id             = oci_core_route_table.private.id
  security_list_ids          = [oci_core_security_list.db.id]
}

resource "oci_core_subnet" "apigw" {
  compartment_id    = var.compartment_ocid
  vcn_id            = oci_core_vcn.main.id
  cidr_block        = local.cidr_apigw
  display_name      = "${local.name}-sn-apigw"
  dns_label         = "apigw"
  route_table_id    = oci_core_route_table.public.id
  security_list_ids = [oci_core_security_list.apigw.id]
}

# Data & Storage: OCI Database with PostgreSQL (managed, multi-AD, automated backups) - production
# profile only. The free profile runs PostgreSQL inside the cluster on a free block volume
# (deploy/k8s/overlays/free/postgres.yaml).

resource "random_password" "db_admin" {
  count            = local.free ? 0 : 1
  length           = 24
  special          = true
  override_special = "_-#"
  min_upper        = 2
  min_lower        = 2
  min_numeric      = 2
  min_special      = 1
}

resource "oci_psql_db_system" "main" {
  count                       = local.free ? 0 : 1
  compartment_id              = var.compartment_ocid
  display_name                = "${local.name}-pg"
  description                 = "BizOps operational database (sales, feedback, reports, agent logs)"
  db_version                  = var.db_version
  shape                       = var.db_shape
  instance_ocpu_count         = var.db_ocpus
  instance_memory_size_in_gbs = var.db_memory_gbs
  instance_count              = var.db_instance_count
  freeform_tags               = local.tags

  network_details {
    subnet_id = oci_core_subnet.db.id
  }

  storage_details {
    is_regionally_durable = true # data replicated across availability domains
    system_type           = "OCI_OPTIMIZED_STORAGE"
  }

  credentials {
    username = var.db_admin_username
    password_details {
      password_type = "PLAIN_TEXT"
      password      = random_password.db_admin[0].result
    }
  }

  management_policy {
    maintenance_window_start = "SUN 03:00"
    backup_policy {
      kind           = "DAILY"
      backup_start   = "02:00"
      retention_days = var.db_backup_retention_days
    }
  }

  lifecycle {
    # the service normalises the shape name (adds a "PostgreSQL." prefix); credentials are write-only
    ignore_changes = [shape, credentials]
  }
}

locals {
  db_host = local.free ? "bizops-postgres (in-cluster)" : oci_psql_db_system.main[0].network_details[0].primary_db_endpoint_private_ip
  database_url = local.free ? "" : format("postgresql://%s:%s@%s:5432/postgres?sslmode=require",
  var.db_admin_username, urlencode(random_password.db_admin[0].result), local.db_host)
}

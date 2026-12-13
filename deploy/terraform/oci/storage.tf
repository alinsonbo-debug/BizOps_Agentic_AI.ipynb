# Data & Storage: Object Storage for the report archive (versioned, encrypted with a
# customer-managed key, archived after 90 days, deleted after the retention period).

resource "oci_objectstorage_bucket" "reports" {
  compartment_id = var.compartment_ocid
  namespace      = local.namespace
  name           = "${local.name}-reports"
  access_type    = "NoPublicAccess"
  storage_tier   = "Standard"
  versioning     = "Enabled"
  kms_key_id     = local.free ? null : oci_kms_key.main[0].id # free: Oracle-managed encryption
  freeform_tags  = local.tags

  depends_on = [oci_identity_policy.objectstorage_service] # service must be allowed to use the key first
}

resource "oci_objectstorage_object_lifecycle_policy" "reports" {
  namespace = local.namespace
  bucket    = oci_objectstorage_bucket.reports.name

  rules {
    name        = "archive-old-reports"
    action      = "ARCHIVE"
    is_enabled  = true
    target      = "objects"
    time_amount = var.report_archive_after_days
    time_unit   = "DAYS"
  }
  rules {
    name        = "delete-after-retention"
    action      = "DELETE"
    is_enabled  = true
    target      = "objects"
    time_amount = var.report_retention_days
    time_unit   = "DAYS"
  }
  rules {
    name        = "expire-old-versions"
    action      = "DELETE"
    is_enabled  = true
    target      = "previous-object-versions"
    time_amount = 30
    time_unit   = "DAYS"
  }

  depends_on = [oci_identity_policy.objectstorage_service]
}

# Step 4 of the pipeline: OCI Container Registry (OCIR) stores the images built by GitHub Actions.
resource "oci_artifacts_container_repository" "api" {
  compartment_id = var.compartment_ocid
  display_name   = "${var.project}/${var.project}-api"
  is_public      = false
  is_immutable   = false # tags are git SHAs; 'latest' is moved on each release

  readme {
    format  = "text/markdown"
    content = "BizOps Agentic Operations Platform API image. Built and pushed by GitHub Actions; tags = git SHA."
  }
}

# Step 4 of the pipeline: OCI Container Registry (OCIR) stores the images built by GitHub Actions.
# The repository (bizops/bizops-api) is created by the pipeline itself
# (oracle-actions/get-ocir-repository = get-or-create) on the first release, and old images are
# pruned by the pipeline. It is deliberately not a Terraform resource, so the two never conflict.

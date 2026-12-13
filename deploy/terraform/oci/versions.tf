terraform {
  required_version = ">= 1.6"
  required_providers {
    oci = {
      source  = "oracle/oci"
      version = ">= 6.0.0, < 8.0.0"
    }
    random = {
      source  = "hashicorp/random"
      version = "~> 3.6"
    }
  }

  # Remote state in an OCI Object Storage bucket via Terraform's native "oci" backend, which
  # authenticates with the same API key as the provider (~/.oci/config). The Infrastructure
  # workflow creates the bucket and passes: bucket, namespace, region, key, auth, profile.
  # Locally: terraform init -backend-config=backend.hcl  (see backend.hcl.example)
  backend "oci" {}
}

provider "oci" {
  region = var.region
  # Credentials: OCI_CLI_* / TF_VAR_* env vars in CI, or ~/.oci/config locally.
}

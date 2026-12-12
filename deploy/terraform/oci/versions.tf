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

  # Remote state in OCI Object Storage (S3-compatible endpoint). Create the bucket once,
  # then initialise with:
  #   terraform init -backend-config=backend.hcl
  # (see backend.hcl.example). State contains secrets - keep the bucket private and encrypted.
  backend "s3" {}
}

provider "oci" {
  region = var.region
  # Credentials: OCI_CLI_* / TF_VAR_* env vars in CI, or ~/.oci/config locally.
}

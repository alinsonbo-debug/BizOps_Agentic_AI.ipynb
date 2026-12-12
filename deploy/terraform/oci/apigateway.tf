# Access layer: DNS + HTTPS + API Gateway (rate limiting, CORS, logging) -> internal Load Balancer -> pods.
# Authentication: the platform's API keys (X-API-Key) + roles are enforced by the app; the gateway adds
# edge rate limiting. (Optionally add an OCI IAM Identity Domains JWT authentication policy here.)

resource "oci_apigateway_gateway" "main" {
  compartment_id = var.compartment_ocid
  display_name   = "${local.name}-gw"
  endpoint_type  = "PUBLIC"
  subnet_id      = oci_core_subnet.apigw.id
  certificate_id = var.api_certificate_ocid != "" ? var.api_certificate_ocid : null
  freeform_tags  = local.tags
}

# Phase 2: created once the OKE internal load balancer IP is known (see docs/08_cloud_deployment_oci.md).
resource "oci_apigateway_deployment" "api" {
  count          = var.api_backend_ip == "" ? 0 : 1
  compartment_id = var.compartment_ocid
  gateway_id     = oci_apigateway_gateway.main.id
  display_name   = "${local.name}-api"
  path_prefix    = "/"
  freeform_tags  = local.tags

  specification {
    logging_policies {
      access_log {
        is_enabled = true
      }
      execution_log {
        is_enabled = true
        log_level  = "WARN"
      }
    }

    request_policies {
      rate_limiting {
        rate_in_requests_per_second = var.gateway_rate_limit_rps
        rate_key                    = "CLIENT_IP"
      }
      cors {
        allowed_origins    = var.cors_allowed_origins
        allowed_methods    = ["GET", "POST", "OPTIONS"]
        allowed_headers    = ["X-API-Key", "Content-Type", "X-Request-ID"]
        max_age_in_seconds = 600
      }
    }

    routes {
      path    = "/{path*}"
      methods = ["ANY"]
      backend {
        type                       = "HTTP_BACKEND"
        url                        = "http://${var.api_backend_ip}/$${request.path[path]}" # $$ = literal for the gateway
        connect_timeout_in_seconds = 10
        read_timeout_in_seconds    = 120 # LLM-backed workflows can take a while
        send_timeout_in_seconds    = 30
      }
    }
  }
}

resource "oci_dns_rrset" "api" {
  count           = var.dns_zone_name != "" && var.api_hostname != "" ? 1 : 0
  zone_name_or_id = var.dns_zone_name
  domain          = var.api_hostname
  rtype           = "CNAME"
  items {
    domain = var.api_hostname
    rtype  = "CNAME"
    rdata  = "${oci_apigateway_gateway.main.hostname}."
    ttl    = 300
  }
}

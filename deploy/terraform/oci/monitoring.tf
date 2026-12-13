# Step 6: logging, monitoring and alerting.

resource "oci_logging_log_group" "main" {
  compartment_id = var.compartment_ocid
  display_name   = "${local.name}-logs"
  freeform_tags  = local.tags
}

resource "oci_logging_log" "apigw_access" {
  count              = var.api_backend_ip == "" ? 0 : 1
  display_name       = "${local.name}-apigw-access"
  log_group_id       = oci_logging_log_group.main.id
  log_type           = "SERVICE"
  is_enabled         = true
  retention_duration = 90
  configuration {
    compartment_id = var.compartment_ocid
    source {
      category    = "access"
      resource    = oci_apigateway_deployment.api[0].id
      service     = "apigateway"
      source_type = "OCISERVICE"
    }
  }
}

resource "oci_logging_log" "apigw_execution" {
  count              = var.api_backend_ip == "" ? 0 : 1
  display_name       = "${local.name}-apigw-execution"
  log_group_id       = oci_logging_log_group.main.id
  log_type           = "SERVICE"
  is_enabled         = true
  retention_duration = 30
  configuration {
    compartment_id = var.compartment_ocid
    source {
      category    = "execution"
      resource    = oci_apigateway_deployment.api[0].id
      service     = "apigateway"
      source_type = "OCISERVICE"
    }
  }
}

resource "oci_ons_notification_topic" "alerts" {
  compartment_id = var.compartment_ocid
  name           = "${local.name}-alerts"
  freeform_tags  = local.tags
}

resource "oci_ons_subscription" "email" {
  count          = var.alert_email == "" ? 0 : 1
  compartment_id = var.compartment_ocid
  topic_id       = oci_ons_notification_topic.alerts.id
  protocol       = "EMAIL"
  endpoint       = var.alert_email
}

locals {
  alarms = {
    "api-5xx" = {
      namespace = "oci_apigateway"
      query     = "HttpResponses[5m]{httpStatusCategory = \"5xx\"}.sum() > 10"
      severity  = "CRITICAL"
      body      = "BizOps API returning 5xx errors through the API Gateway."
    }
    "api-latency" = {
      namespace = "oci_apigateway"
      query     = "Latency[5m].percentile(0.95) > 5000"
      severity  = "WARNING"
      body      = "BizOps API p95 latency above 5 s."
    }
    "db-cpu" = {
      namespace = "oci_postgresql"
      query     = "CpuUtilization[5m].mean() > 80"
      severity  = "WARNING"
      body      = "PostgreSQL CPU above 80% - consider scaling the DB system."
    }
    "nodes-cpu" = {
      namespace = "oci_computeagent"
      query     = "CpuUtilization[5m].mean() > 85"
      severity  = "WARNING"
      body      = "OKE worker CPU above 85% - autoscaler should be adding nodes; check max node count."
    }
  }
}

resource "oci_monitoring_alarm" "this" {
  for_each              = { for k, v in local.alarms : k => v if !(local.free && v.namespace == "oci_postgresql") }
  compartment_id        = var.compartment_ocid
  metric_compartment_id = var.compartment_ocid
  display_name          = "${local.name}-${each.key}"
  namespace             = each.value.namespace
  query                 = each.value.query
  severity              = each.value.severity
  body                  = each.value.body
  is_enabled            = true
  pending_duration      = "PT5M"
  destinations          = [oci_ons_notification_topic.alerts.id]
  message_format        = "ONS_OPTIMIZED"
  freeform_tags         = local.tags
}

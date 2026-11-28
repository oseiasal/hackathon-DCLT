locals {
  prefix = "/${var.project_name}/${var.environment}"

  parameters = {
    rds_address          = var.rds_address
    sqs_queue_url        = var.sqs_queue_url
    elasticache_endpoint = var.elasticache_endpoint
    dynamodb_table       = var.dynamodb_table
    dynamodb_ngo_index   = var.dynamodb_ngo_index
  }
}

resource "aws_ssm_parameter" "this" {
  for_each = local.parameters

  name        = "${local.prefix}/${each.key}"
  description = "Parametro de runtime ${each.key} (${var.project_name}-${var.environment})"
  type        = "String"
  tier        = "Standard"
  value       = each.value
  overwrite   = true

  tags = {
    Name = "${var.project_name}-${var.environment}-ssm-${each.key}"
  }
}

# Parametro de segredo provisionado via IaC (placeholder inicial + ignore_changes no valor).
# Atualize o valor real direto no Console AWS / SSM sem nunca expor a chave no Git ou sobrescrever no apply.
resource "aws_ssm_parameter" "new_relic_license_key" {
  name        = "${local.prefix}/new_relic_license_key"
  description = "New Relic Ingest License Key para OpenTelemetry Collector (${var.project_name}-${var.environment})"
  type        = "SecureString"
  tier        = "Standard"
  value       = "REPLACE_ME_IN_AWS_SSM"

  lifecycle {
    ignore_changes = [value]
  }

  tags = {
    Name = "${var.project_name}-${var.environment}-ssm-new_relic_license_key"
  }
}

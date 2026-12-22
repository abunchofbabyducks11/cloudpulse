data "aws_caller_identity" "current" {}

data "aws_partition" "current" {}

locals {
  account_id  = data.aws_caller_identity.current.account_id
  partition   = data.aws_partition.current.partition
  name_prefix = "${var.project_name}-${var.environment}"

  tags = {
    Project     = var.project_name
    Environment = var.environment
    ManagedBy   = "Terraform"
  }

  state_bucket_name = "${var.project_name}-tfstate-${local.account_id}-${var.aws_region}"
  state_key         = "app/terraform.tfstate"
  state_object_arn  = "arn:${local.partition}:s3:::${local.state_bucket_name}/${local.state_key}"
  state_lock_arn    = "${local.state_object_arn}.tflock"

  github_oidc_sub_claim_prefix = coalesce(
    var.github_oidc_sub_claim_prefix,
    "repo:${var.github_repository}",
  )
  github_oidc_subject = "${local.github_oidc_sub_claim_prefix}:environment:${var.github_environment}"

  # Deterministic ARN so the bootstrap stack does not depend on infra/app.
  table_arn = "arn:${local.partition}:dynamodb:${var.aws_region}:${local.account_id}:table/${var.table_name}"

  log_group_name   = "/${var.project_name}/${var.environment}/app"
  log_group_arn    = "arn:${local.partition}:logs:${var.aws_region}:${local.account_id}:log-group:${local.log_group_name}"
  alarm_arn_prefix = "arn:${local.partition}:cloudwatch:${var.aws_region}:${local.account_id}:alarm:${local.name_prefix}-"
  sns_topic_arn    = "arn:${local.partition}:sns:${var.aws_region}:${local.account_id}:${local.name_prefix}-alerts"

  # Deterministic ECS ARNs matching infra/app naming so the bootstrap stack
  # does not depend on infra/app and can scope ECS actions to these resources.
  ecs_cluster_arn         = "arn:${local.partition}:ecs:${var.aws_region}:${local.account_id}:cluster/${local.name_prefix}-cluster"
  ecs_service_arn         = "arn:${local.partition}:ecs:${var.aws_region}:${local.account_id}:service/${local.name_prefix}-cluster/${local.name_prefix}-app"
  ecs_task_definition_arn = "arn:${local.partition}:ecs:${var.aws_region}:${local.account_id}:task-definition/${local.name_prefix}-app:*"
  ecs_task_arn_prefix     = "arn:${local.partition}:ecs:${var.aws_region}:${local.account_id}:task/${local.name_prefix}-cluster/"
}

output "state_bucket_name" {
  description = "S3 bucket for infra/app Terraform remote state."
  value       = aws_s3_bucket.tfstate.bucket
}

output "state_key" {
  description = "S3 key for infra/app Terraform remote state."
  value       = local.state_key
}

output "state_lock_key" {
  description = "S3 key used by Terraform for the state lockfile."
  value       = "${local.state_key}.tflock"
}

output "ecr_repository_name" {
  description = "ECR repository name."
  value       = aws_ecr_repository.app.name
}

output "ecr_repository_url" {
  description = "ECR repository URL for pushing images."
  value       = aws_ecr_repository.app.repository_url
}

output "github_oidc_provider_arn" {
  description = "ARN of the GitHub Actions OIDC provider."
  value       = aws_iam_openid_connect_provider.github.arn
}

output "github_deploy_role_arn" {
  description = "ARN of the GitHub Actions deployment role."
  value       = aws_iam_role.github_deploy.arn
}

output "github_oidc_subject" {
  description = "Expected GitHub OIDC sub claim allowed to assume the deployment role."
  value       = local.github_oidc_subject
}

output "ecs_task_execution_role_arn" {
  description = "ARN of the ECS task execution role."
  value       = aws_iam_role.ecs_task_execution.arn
}

output "ecs_task_role_arn" {
  description = "ARN of the ECS task role."
  value       = aws_iam_role.ecs_task.arn
}

output "dynamodb_table_arn" {
  description = "Deterministic DynamoDB table ARN used by the task role and future app stack."
  value       = local.table_arn
}

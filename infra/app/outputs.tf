output "vpc_id" {
  description = "ID of the application VPC."
  value       = aws_vpc.main.id
}

output "public_subnet_ids" {
  description = "IDs of the public subnets in the application VPC."
  value       = aws_subnet.public[*].id
}

output "task_security_group_id" {
  description = "Security group ID for the ECS Fargate task."
  value       = aws_security_group.task.id
}

output "dynamodb_table_name" {
  description = "Name of the DynamoDB check-results table."
  value       = aws_dynamodb_table.checks.name
}

output "dynamodb_table_arn" {
  description = "ARN of the DynamoDB check-results table."
  value       = aws_dynamodb_table.checks.arn
}

output "log_group_name" {
  description = "CloudWatch log group used by the application container."
  value       = aws_cloudwatch_log_group.app.name
}

output "log_group_arn" {
  description = "ARN of the CloudWatch log group."
  value       = aws_cloudwatch_log_group.app.arn
}

output "sns_topic_arn" {
  description = "ARN of the SNS topic for CloudPulse alarms."
  value       = aws_sns_topic.alerts.arn
}

output "ecs_cluster_name" {
  description = "Name of the ECS cluster."
  value       = aws_ecs_cluster.main.name
}

output "ecs_cluster_arn" {
  description = "ARN of the ECS cluster."
  value       = aws_ecs_cluster.main.arn
}

output "ecs_service_name" {
  description = "Name of the ECS service."
  value       = aws_ecs_service.app.name
}

output "ecs_task_definition_arn" {
  description = "ARN of the ECS task definition."
  value       = aws_ecs_task_definition.app.arn
}

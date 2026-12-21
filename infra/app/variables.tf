variable "aws_region" {
  description = "AWS region for the CloudPulse application stack."
  type        = string
  default     = "us-east-1"

  validation {
    condition     = can(regex("^[a-z]{2}-[a-z-]+-[0-9]$", var.aws_region))
    error_message = "aws_region must look like an AWS region, for example us-east-1."
  }
}

variable "project_name" {
  description = "Short lowercase project name used in resource names."
  type        = string
  default     = "cloudpulse"

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{1,20}$", var.project_name))
    error_message = "project_name must be 2-21 lowercase letters, digits or hyphens."
  }
}

variable "environment" {
  description = "Deployment environment name."
  type        = string
  default     = "dev"

  validation {
    condition     = can(regex("^[a-z][a-z0-9-]{0,10}$", var.environment))
    error_message = "environment must be 1-11 lowercase letters, digits or hyphens."
  }
}

variable "table_name" {
  description = "DynamoDB table name used by the application; must match infra/bootstrap."
  type        = string
  default     = "cloudpulse-checks"

  validation {
    condition     = can(regex("^[A-Za-z0-9_.-]{3,255}$", var.table_name))
    error_message = "table_name must be 3-255 letters, digits, underscores, dots or hyphens."
  }
}

variable "vpc_cidr_block" {
  description = "CIDR block for the application VPC."
  type        = string
  default     = "10.20.0.0/16"

  validation {
    condition     = can(cidrnetmask(var.vpc_cidr_block))
    error_message = "vpc_cidr_block must be a valid IPv4 CIDR block."
  }
}

variable "allowed_ingress_cidr" {
  description = "IPv4 CIDR allowed to reach TCP 8000 on the task; use your public IP /32. Must not be 0.0.0.0/0 or ::/0."
  type        = string
  sensitive   = true

  validation {
    condition = (
      can(cidrnetmask(var.allowed_ingress_cidr)) &&
      var.allowed_ingress_cidr != "0.0.0.0/0" &&
      var.allowed_ingress_cidr != "::/0"
    )
    error_message = "allowed_ingress_cidr must be a valid IPv4 CIDR and must not be 0.0.0.0/0 or ::/0."
  }
}

variable "alarm_email" {
  description = "Email address subscribed to CloudPulse SNS alarm notifications."
  type        = string
  sensitive   = true

  validation {
    condition     = can(regex("^[^@\\s]+@[^@\\s]+\\.[^@\\s]+$", var.alarm_email))
    error_message = "alarm_email must be a valid email address."
  }
}

variable "log_retention_days" {
  description = "CloudWatch log retention period in days."
  type        = number
  default     = 14

  validation {
    condition = contains(
      [1, 3, 5, 7, 14, 30, 60, 90, 120, 150, 180, 365, 400, 545, 731, 1096, 1827, 2192, 2557, 2922, 3288, 3653],
      var.log_retention_days,
    )
    error_message = "log_retention_days must be one of the CloudWatch Logs supported retention values."
  }
}

variable "task_execution_role_arn" {
  description = "ARN of the ECS task execution role from the bootstrap stack."
  type        = string

  validation {
    condition     = can(regex("^arn:aws[a-z-]*:iam::[0-9]{12}:role/.+$", var.task_execution_role_arn))
    error_message = "task_execution_role_arn must be an IAM role ARN."
  }
}

variable "task_role_arn" {
  description = "ARN of the ECS task role from the bootstrap stack."
  type        = string

  validation {
    condition     = can(regex("^arn:aws[a-z-]*:iam::[0-9]{12}:role/.+$", var.task_role_arn))
    error_message = "task_role_arn must be an IAM role ARN."
  }
}

variable "container_image" {
  description = "Immutable ECR image URI (for example, repository URL plus a Git SHA tag)."
  type        = string

  validation {
    condition     = length(trimspace(var.container_image)) > 0
    error_message = "container_image must not be empty."
  }
}

variable "app_version" {
  description = "Application version, normally the Git commit SHA of the container image."
  type        = string
  default     = "dev"
}

variable "app_log_level" {
  description = "Application log level passed as CLOUDPULSE_LOG_LEVEL."
  type        = string
  default     = "INFO"

  validation {
    condition     = contains(["CRITICAL", "ERROR", "WARNING", "INFO", "DEBUG"], var.app_log_level)
    error_message = "app_log_level must be one of CRITICAL, ERROR, WARNING, INFO or DEBUG."
  }
}

variable "app_retention_days" {
  description = "Check-result retention period in days passed as CLOUDPULSE_RETENTION_DAYS."
  type        = number
  default     = 30

  validation {
    condition     = var.app_retention_days >= 1 && var.app_retention_days <= 365
    error_message = "app_retention_days must be between 1 and 365."
  }
}

variable "max_concurrency" {
  description = "Maximum simultaneous checks passed as CLOUDPULSE_MAX_CONCURRENCY."
  type        = number
  default     = 8

  validation {
    condition     = var.max_concurrency >= 1
    error_message = "max_concurrency must be at least 1."
  }
}

variable "shutdown_timeout" {
  description = "Graceful shutdown timeout in seconds passed as CLOUDPULSE_SHUTDOWN_TIMEOUT."
  type        = number
  default     = 10

  validation {
    condition     = var.shutdown_timeout >= 0
    error_message = "shutdown_timeout must not be negative."
  }
}

variable "cpu_alarm_threshold" {
  description = "CPUUtilization percentage at which the ECS CPU alarm fires."
  type        = number
  default     = 80

  validation {
    condition     = var.cpu_alarm_threshold >= 0 && var.cpu_alarm_threshold <= 100
    error_message = "cpu_alarm_threshold must be between 0 and 100."
  }
}

variable "memory_alarm_threshold" {
  description = "MemoryUtilization percentage at which the ECS memory alarm fires."
  type        = number
  default     = 85

  validation {
    condition     = var.memory_alarm_threshold >= 0 && var.memory_alarm_threshold <= 100
    error_message = "memory_alarm_threshold must be between 0 and 100."
  }
}

variable "alarm_period_seconds" {
  description = "CloudWatch alarm period in seconds."
  type        = number
  default     = 60

  validation {
    condition     = var.alarm_period_seconds >= 10
    error_message = "alarm_period_seconds must be at least 10."
  }
}

variable "alarm_evaluation_periods" {
  description = "Number of consecutive periods evaluated before an alarm fires."
  type        = number
  default     = 2

  validation {
    condition     = var.alarm_evaluation_periods >= 1
    error_message = "alarm_evaluation_periods must be at least 1."
  }
}

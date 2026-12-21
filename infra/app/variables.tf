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

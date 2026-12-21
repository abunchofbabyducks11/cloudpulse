variable "aws_region" {
  description = "AWS region for bootstrap resources and future application resources."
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
  description = "DynamoDB table name used by the application; must match infra/app."
  type        = string
  default     = "cloudpulse-checks"

  validation {
    condition     = can(regex("^[A-Za-z0-9_.-]{3,255}$", var.table_name))
    error_message = "table_name must be 3-255 letters, digits, underscores, dots or hyphens."
  }
}

variable "github_repository" {
  description = "GitHub repository allowed to assume the deployment role, in owner/name form."
  type        = string
  default     = "abunchofbabyducks11/cloudpulse"

  validation {
    condition     = can(regex("^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$", var.github_repository))
    error_message = "github_repository must use owner/repository form."
  }
}

variable "github_environment" {
  description = "GitHub Actions Environment subject allowed to assume the deployment role."
  type        = string
  default     = "production"

  validation {
    condition     = length(trimspace(var.github_environment)) > 0
    error_message = "github_environment must not be empty."
  }
}

variable "github_oidc_sub_claim_prefix" {
  description = <<-EOT
    Prefix of the GitHub OIDC sub claim before ":environment:<env>".
    Leave null to use the legacy derived value "repo:<github_repository>".
    For repositories using GitHub's immutable subject format, set this to the
    exact prefix from your OIDC token, for example:
    "repo:OWNER@OWNER-ID/REPO@REPO-ID".
  EOT
  type        = string
  default     = null

  validation {
    condition = (
      var.github_oidc_sub_claim_prefix == null ||
      can(regex("^repo:[^:]+/[^:]+$", var.github_oidc_sub_claim_prefix))
    )
    error_message = "github_oidc_sub_claim_prefix must be null or start with 'repo:' and contain owner/repository before ':environment:<env>'."
  }
}

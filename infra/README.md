# CloudPulse infrastructure

Terraform is split into two roots:

- `infra/bootstrap` — applied once by the account owner with an administrative identity: S3 state bucket, GitHub OIDC provider and deploy role, ECR repository, ECS task roles.
- `infra/app` — application stack (Step 2 data, network and observability implemented; ECS arrives in Step 3), using the S3 backend with Terraform native lockfile support and the bootstrap outputs.

Terraform `>= 1.11.0` is required.

The OIDC trust policy allows one environment-scoped subject. By default it derives the legacy prefix `repo:<github_repository>`; set `github_oidc_sub_claim_prefix` to your exact immutable subject prefix (for example `repo:OWNER@OWNER-ID/REPO@REPO-ID`) before Stage 7 if required. `thumbprint_list` is omitted because it is optional in AWS provider `~> 6.0` and AWS trusts GitHub's root CA directly.

## Current status (Steps 1–2, offline)

No AWS credentials were configured and no resources have been applied or planned. CI runs `terraform fmt -check` and `terraform validate` against Terraform roots without a backend or AWS credentials.

- `infra/bootstrap`: S3 state bucket, GitHub OIDC provider/deploy role, ECR repository and ECS task roles.
- `infra/app`: VPC, two public subnets, Internet Gateway and routing, task security group, DynamoDB table and TTL, CloudWatch log group, SNS topic and email subscription.
- Not yet implemented: `infra/app/ecs.tf`, alarms and deployment workflow.

Bootstrap keeps its own state locally (`terraform.tfstate` is ignored). Keep that file secure and backed up; never commit it.

## App-stack constraints (Step 2 applied; Step 3 next)

- S3 backend key: `app/terraform.tfstate`; lockfile object: `app/terraform.tfstate.tflock`. Bucket, key and region are supplied with `-backend-config` at deployment time.
- DynamoDB table `cloudpulse-checks` with TTL on `expires_at`, on-demand billing, no GSIs, no PITR and no deletion protection.
- No ALB and no Route 53/ACM; private, IP-restricted Fargate task endpoint.
- Task security group inbound TCP 8000 only from `allowed_ingress_cidr` (validation rejects `0.0.0.0/0` and `::/0`); outbound TCP 80 and 443 plus UDP/TCP 53 to the VPC resolver.
- ECS container health check will use Python to call `/health/live`; do not assume `curl` exists in the image.
- `allowed_ingress_cidr` and `alarm_email` are placeholders in `infra/app/terraform.tfvars.example` and must be replaced at deployment time.

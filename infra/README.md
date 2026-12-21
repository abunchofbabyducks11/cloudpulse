# CloudPulse infrastructure

Terraform is split into two roots:

- `infra/bootstrap` — applied once by the account owner with an administrative identity: S3 state bucket, GitHub OIDC provider and deploy role, ECR repository, ECS task roles.
- `infra/app` — future application stack (Step 2), using the S3 backend with Terraform native lockfile support and the bootstrap outputs.

Terraform `>= 1.11.0` is required.

The OIDC trust policy allows one environment-scoped subject. By default it derives the legacy prefix `repo:<github_repository>`; set `github_oidc_sub_claim_prefix` to your exact immutable subject prefix (for example `repo:OWNER@OWNER-ID/REPO@REPO-ID`) before Stage 7 if required. `thumbprint_list` is omitted because it is optional in AWS provider `~> 6.0` and AWS trusts GitHub's root CA directly.

## Current status (Step 1)

Only `infra/bootstrap` is implemented. No AWS credentials were configured and no resources have been applied. CI runs `terraform fmt -check` and `terraform validate` against the bootstrap root without a backend or AWS credentials.

Bootstrap keeps its own state locally (`terraform.tfstate` is ignored). Keep that file secure and backed up; never commit it.

## Planned app-stack constraints (Step 2)

- S3 backend key: `app/terraform.tfstate`; lockfile object: `app/terraform.tfstate.tflock`.
- DynamoDB table `cloudpulse-checks` with TTL on `expires_at`.
- No ALB and no Route 53/ACM; private, IP-restricted Fargate task endpoint.
- Task security group outbound: TCP 80 and 443 (HTTP and HTTPS monitoring targets), plus DNS.
- ECS container health check uses Python to call `/health/live`; do not assume `curl` exists in the image.
- `allowed_ingress_cidr` and `alarm_email` are placeholders in `infra/app/terraform.tfvars.example` and must be replaced at deployment time.

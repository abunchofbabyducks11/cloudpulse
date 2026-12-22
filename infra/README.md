# CloudPulse infrastructure

Terraform is split into two roots:

- `infra/bootstrap` — applied once by the account owner with an administrative identity: S3 state bucket, GitHub OIDC provider and deploy role, ECR repository, ECS task roles.
- `infra/app` — application stack (network, DynamoDB, observability, ECS Fargate service and alarms), using the S3 backend with Terraform native lockfile support and the bootstrap outputs.

Terraform `>= 1.11.0` is required.

The OIDC trust policy allows one environment-scoped subject. By default it derives the legacy prefix `repo:<github_repository>`; set `github_oidc_sub_claim_prefix` to your exact immutable subject prefix (for example `repo:OWNER@OWNER-ID/REPO@REPO-ID`) before Stage 7 if required. `thumbprint_list` is omitted because it is optional in AWS provider `~> 6.0` and AWS trusts GitHub's root CA directly.

## Current status

- `infra/bootstrap` has been applied by the account owner: the S3 state bucket, GitHub OIDC provider and deploy role, ECR repository (`cloudpulse-dev`) and ECS task roles remain in place for future deployments.
- `infra/app` was deployed to AWS (`us-east-1`) through the manual GitHub Actions OIDC workflow and verified live: `/health/live`, `/health/ready`, `/metrics`, DynamoDB persistence across task replacement (12 → 16 checks), and the CloudWatch `LiveTaskCount` SNS email alarm.
- `infra/app` was subsequently destroyed cleanly through the same workflow (`destroy=true`, `confirm_deploy=DESTROY`). No app-stack AWS resources remain.
- `.github/workflows/deploy.yml` is a manual-only deployment/teardown workflow using GitHub OIDC.
- CI runs `terraform fmt -check`, `terraform validate`, and offline Trivy IaC config scanning against Terraform roots without a backend or AWS credentials.

Bootstrap keeps its own state locally (`terraform.tfstate` is ignored). Keep that file secure and backed up; never commit it.

## App-stack implementation notes

- S3 backend key: `app/terraform.tfstate`; lockfile object: `app/terraform.tfstate.tflock`. Bucket, key and region are supplied with `-backend-config` at deployment time.
- DynamoDB table `cloudpulse-checks` with TTL on `expires_at`, on-demand billing, no GSIs, no PITR and no deletion protection.
- No ALB and no Route 53/ACM; private, IP-restricted Fargate task endpoint.
- Task security group inbound TCP 8000 only from `allowed_ingress_cidr` (validation rejects `0.0.0.0/0` and `::/0`); outbound TCP 80 and 443 plus UDP/TCP 53 to the VPC resolver.
- ECS task definition: Fargate, `awsvpc`, 256 CPU units / 512 MiB, one essential container on port 8000, `awslogs` to `/cloudpulse/<env>/app`, and Python `CMD` exec-form health check against `/health/live` (no curl or shell dependency).
- ECS service: desired count 1, public subnets, public IP, rolling deployment with circuit breaker rollback, no ALB.
- Alarms: `LiveTaskCount < 1` (`treat_missing_data = "breaching"`), CPU `>= 80%`, Memory `>= 85%`, all published to the SNS topic.
- `allowed_ingress_cidr` and `alarm_email` are placeholders in `infra/app/terraform.tfvars.example`; real values must only be supplied through untracked tfvars or GitHub Environment secrets.
- Trivy config scan baseline exceptions are documented with rationale in `.trivyignore.yaml`.

## Least-privilege IAM lessons learned

Real AWS deploy and teardown runs surfaced provider/API calls that are not obvious from the Terraform configuration alone. Keep adding only the specific action reported by the `AccessDenied` response, scoped to the narrowest resource ARN the API supports, rather than broadening to service wildcards.

- `dynamodb:DescribeContinuousBackups` — required by the AWS provider v6 refresh of `aws_dynamodb_table` even though PITR was intentionally not configured.
- `ec2:DescribeNetworkInterfaces` — required during `terraform destroy` when deleting the security group and subnets, even though the service has no load balancer.
- CloudWatch Logs tagging uses the current `ListTagsForResource`/`TagResource`/`UntagResource` actions instead of the deprecated log-group tagging actions.

### Deploy role IAM scope

The GitHub OIDC deploy role in `infra/bootstrap/github_oidc.tf` is resource-scoped where AWS IAM supports it:

- S3 state objects and `.tflock` lock object, ECR repository, DynamoDB table, CloudWatch log group, alarm name prefix, SNS topic/subscription ARNs, and `iam:PassRole` for the two ECS task roles only.
- ECS cluster, service, task definition registration (`task-definition/<name>:*`) and tasks are scoped to the deterministic ARNs of the `infra/app` stack. `ecs:DescribeTaskDefinition` and `ecs:DeregisterTaskDefinition` are exceptions and stay on `*` (see below).
- EC2 network write and tag actions are limited to `vpc`, `subnet`, `internet-gateway`, `route-table` and `security-group` ARNs in this account and region (resource IDs are generated during apply, so resource-type wildcards are used).

The following actions stay on `Resource = "*"` because AWS IAM does not support resource-level permissions for them:

- `ec2:Describe*` — read-only EC2 describes.
- `ecs:List*` — account-level ECS list APIs.
- `ecs:DescribeTaskDefinition` — scoping it to the task-definition ARN causes Terraform's post-create read of `aws_ecs_task_definition` to fail with "couldn't find resource"; AWS requires `*` for this action.
- `ecs:DeregisterTaskDefinition` — scoping it to the task-definition ARN fails task definition replacement with `AccessDeniedException ... on resource: *`; AWS requires `*` for this action too.
- `ecr:GetAuthorizationToken` — account-level registry token.
- `logs:DescribeLogGroups` and `cloudwatch:DescribeAlarms` — account-level discovery calls.
- `sts:GetCallerIdentity` — no resource exists before the call.

This is targeted narrowing rather than blanket least privilege: the deploy role can still create and destroy the network, ECS, DynamoDB, logging, alarm and SNS resources above within the account/region.

## Manual deploy workflow

`.github/workflows/deploy.yml` is triggered only by `workflow_dispatch`; it never runs on push or pull request.

- Confirmation input `confirm_deploy`: type `DEPLOY` for a normal deployment, or `DESTROY` when the `destroy` boolean input is enabled.
- The job uses GitHub Environment `production`, `contents: read` and `id-token: write`; there are no static AWS keys.
- Configure GitHub Environment `production` variables (non-sensitive):
  - `AWS_REGION` — `us-east-1`
  - `AWS_DEPLOY_ROLE_ARN` — bootstrap `github_deploy_role_arn` output
  - `TF_STATE_BUCKET` — bootstrap `state_bucket_name` output
  - `TF_STATE_KEY` — `app/terraform.tfstate`
  - `ECR_REPOSITORY` — `cloudpulse-dev` (repository name, not full URL)
  - `TASK_EXECUTION_ROLE_ARN` — bootstrap `ecs_task_execution_role_arn` output
  - `TASK_ROLE_ARN` — bootstrap `ecs_task_role_arn` output
- Configure GitHub Environment `production` secrets (never committed):
  - `ALLOWED_INGRESS_CIDR` — your real public IP `/32` (never `0.0.0.0/0` or `::/0`)
  - `ALARM_EMAIL` — your real alert email address
- The workflow builds and Trivy-scans the image, pushes an immutable `${{ github.sha }}` tag to ECR, runs Terraform init/plan/apply through OIDC, polls the ECS PRIMARY deployment until it completes on the Terraform-applied task definition with steady task counts (failing on failure, rollback or timeout), and prints `/health/live`, `/health/ready` and version verification instructions. It does not print secret values.
- With `destroy=true` and confirmation `DESTROY`, it applies a Terraform destroy plan for `infra/app` only. Bootstrap teardown remains manual.

## Deployment preflight checklist (reference for future deployments)

1. **Account and credits:** verify the AWS Free account plan permits ECS Fargate, ECR, DynamoDB, CloudWatch, SNS, S3, IAM OIDC/roles and Budgets in `us-east-1`; confirm promotional credit coverage and the one-month post-redemption expiry before redeeming the $100 credit window. Do not redeem credits until ready to deploy and verify within the window.
2. **Budgets first:** create AWS Budget alerts (for example at $10, $25 and $50) before any Terraform apply, and verify the alert email.
3. **Exact OIDC subject prefix:** inspect the repository's subject prefix and set it in untracked `infra/bootstrap/terraform.tfvars`:
   ```bash
   gh api /repos/abunchofbabyducks11/cloudpulse/actions/oidc/customization/sub --jq .sub_claim_prefix
   ```
   Set `github_oidc_sub_claim_prefix` to that prefix (do not commit `terraform.tfvars`). If the command reports the legacy prefix, the variable may be omitted.
4. **GitHub Environment protection:** on GitHub Free, required reviewers/environment protection rules require a **public** repository (or a paid plan for private repositories). Configure Environment `production`, branch restriction `main`, and confirmation protection as available.
5. **Secrets hygiene:** supply the real IP `/32` and email only in untracked `infra/bootstrap/terraform.tfvars` / `infra/app/terraform.tfvars` for manual Terraform, or in GitHub Environment secrets for the workflow. Never commit a real `terraform.tfvars`, credentials or state.
6. **Bootstrap (already applied; repeat only when recreating from scratch):** with an MFA-protected administrative identity, copy `infra/bootstrap/terraform.tfvars.example` to untracked `terraform.tfvars`, run `terraform init`, review `terraform plan`, then `terraform apply`. Record outputs for the GitHub Environment variables and keep local bootstrap state secure.
7. **Confirm SNS subscription:** after the first app apply, confirm the email subscription sent by SNS; alarms will not notify until confirmed.
8. **Deploy manually:** run the manual workflow with `confirm_deploy=DEPLOY`; verify `/health/live`, `/health/ready` (exact version SHA), `/api/v1/services` and `/metrics` from an address inside `ALLOWED_INGRESS_CIDR`, and confirm ECS task and alarm state in the console.
9. **ECS scale-to-zero caveat:** scaling `desired_count` to `0` (or stopping the service) intentionally trips the `LiveTaskCount < 1` alarm because missing data is `breaching`. Do not treat that as a silent maintenance mode; disable/adjust the alarm before planned downtime.

## Teardown runbook

1. **Destroy `infra/app` first:** run the manual workflow with `destroy=true` and `confirm_deploy=DESTROY` (or manually run `terraform init` with the same `-backend-config` values and `terraform destroy` using real non-secret variables). This was used to destroy the initial PoC app stack cleanly. Do not destroy bootstrap while app resources exist.
2. **Verify app teardown:** confirm ECS service/tasks, DynamoDB `cloudpulse-checks`, CloudWatch log group and alarms, SNS topic/subscription, VPC/subnets/IGW/route tables and security group are gone.
3. **Optional bootstrap teardown:** only after app is gone, use the admin identity. Before `terraform destroy` in `infra/bootstrap`, remove ECR images from `cloudpulse-dev` and empty versioned state objects (including `.tflock`) if necessary; the S3 state bucket and ECR repository do not force-delete non-empty contents by default. Destroying bootstrap removes the state bucket, OIDC provider/deploy role, ECR repository and task roles.
4. **Verify zero billable resources:** check Billing/Cost Explorer the next day and list resources by tag (`Project=cloudpulse`) or service: ECS clusters/services/tasks, EC2 VPCs/IGW/security groups, DynamoDB tables, CloudWatch log groups/alarms, SNS topics/subscriptions, ECR repositories, IAM roles/OIDC provider and the S3 state bucket. Remove leftover budget alerts if desired.


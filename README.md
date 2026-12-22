# CloudPulse

CloudPulse is a cloud-native service health monitoring platform. It periodically checks configured public HTTP(S) services, records availability, latency and HTTP status, and exposes the results through a REST API and Prometheus-compatible metrics.

![CloudPulse Overview dashboard in Grafana](docs/images/grafana.png)

*The pre-provisioned Grafana dashboard showing total checks (34 up), check rate over time, p50/p95 latency, service status (UP), and 1h uptime (100.0%) for `python-org` and `example` — see [Local monitoring](#local-monitoring-prometheus--grafana).*

The application runs locally for development and was deployed to AWS for a live PoC run that was subsequently torn down cleanly; see [Verified AWS Deployment](#verified-aws-deployment).

## Architecture

```text
config/services.yaml
        │
        ▼
FastAPI application (one process)
├── REST API, /health, /metrics
├── asyncio scheduler ──► HttpChecker ──► UrlGuard + pinned-IP transport
│       │                                  │
│       │                                  └──► monitored public HTTP(S) targets
│       └── CheckRecord ──► CheckRepository
│                              ├── DynamoDBCheckRepository (local DynamoDB)
│                              └── InMemoryCheckRepository (quick local demo/tests)
├── JSON structured logs
└── Prometheus metrics
```

The scheduler and API run in one Uvicorn process with one worker. The scheduler is intentionally a singleton: when an API slot is due, any still-running check causes that slot to be skipped rather than overlapped or queued.

## Local quick start (no Docker required)

Python 3.12+ is required.

```bash
python3 -m venv .venv
.venv/bin/pip install -e '.[dev]'

CLOUDPULSE_STORAGE=memory \
CLOUDPULSE_CONFIG_PATH=config/services.yaml \
.venv/bin/uvicorn cloudpulse.main:app --host 127.0.0.1 --port 8000
```

Open <http://127.0.0.1:8000/docs> for the interactive OpenAPI documentation. The sample configuration monitors `https://example.com/` and `https://www.python.org/`, so outbound internet access is needed.

The in-memory backend is for quick local demonstration and tests; its data is lost when the process stops.

## Docker Compose (DynamoDB Local)

The application and DynamoDB Local ports are bound to `127.0.0.1` only.

```bash
docker compose up --build
```

This starts:

- `dynamodb` — DynamoDB Local on `127.0.0.1:8001` (in-memory inside the container)
- `dynamodb-init` — one-shot table creation and TTL setup
- `app` — CloudPulse on `127.0.0.1:8000`

The app container reads `./config` read-only. Stop and remove containers with `docker compose down`.

### Local monitoring (Prometheus + Grafana)

Launch the full stack with local Prometheus and Grafana (no AWS resources, zero cost):

```bash
docker compose --profile monitoring up --build
```

Then open:

- <http://localhost:3000> — Grafana, provisioned with the Prometheus datasource and the **CloudPulse Overview** dashboard (see screenshot at the top of this README). Anonymous view access is enabled for local development; to edit dashboards, sign in with Grafana's default local credentials `admin` / `admin`.
- <http://localhost:9090> — Prometheus, scraping `app:8000/metrics` every 15 seconds. The query UI confirms active scraping of `app:8000` for `cloudpulse_checks_total` and `cloudpulse_service_up`:

![Prometheus query UI scraping app:8000](docs/images/prometheus.png)

All ports bind to `127.0.0.1` only. Stop the stack with `docker compose --profile monitoring down`; add `-v` to remove the Prometheus and Grafana data volumes. Configs live under `monitoring/`.

## API

| Method | Path | Description |
|---|---|---|
| `GET` | `/health/live` | Liveness; no dependency checks |
| `GET` | `/health/ready` | Storage and scheduler readiness; `503` when not ready |
| `GET` | `/metrics` | Prometheus text exposition |
| `GET` | `/api/v1/services` | Configured services with latest status; optional `enabled` and `status` filters |
| `GET` | `/api/v1/services/{id}` | One service and its latest check |
| `GET` | `/api/v1/services/{id}/checks` | Paginated history: `from`, `to`, `limit` (max 1000), `cursor` |
| `GET` | `/api/v1/services/{id}/summary` | Summary for `window=1h\|6h\|24h` |

Example checks:

```bash
curl http://127.0.0.1:8000/health/ready
curl http://127.0.0.1:8000/api/v1/services
curl 'http://127.0.0.1:8000/api/v1/services/example/checks?limit=5'
curl 'http://127.0.0.1:8000/api/v1/services/example/summary?window=24h'
curl http://127.0.0.1:8000/metrics
```

Behaviour and limits:

- Timestamps are UTC ISO 8601. History requires timezone-aware bounds and is limited to the retention window (`CLOUDPULSE_RETENTION_DAYS`, default 30). This matches the DynamoDB TTL.
- A summary window is inclusive of its start and end boundaries. At the 30-second minimum interval, 24 hours contains at most about 2,880 checks per service.
- Errors use `application/problem+json` and include `request_id`. `X-Request-ID` is echoed on every response.
- Availability is `(up + degraded) / total * 100`. Latency statistics cover successful (`up`/`degraded`) checks only; p95 uses nearest-rank.
- DynamoDB may return a cursor on a page that ends exactly at the limit. Following it returns an empty final page with `next_cursor: null`.

## Configuration

`config/services.yaml`:

| Field | Rules |
|---|---|
| `id` | Required unique slug: 1–32 lowercase letters, digits or hyphens |
| `name` | Required, non-empty, max 100 characters |
| `url` | Required `http`/`https` URL without credentials or fragment |
| `method` | `GET` (default) or `HEAD` |
| `expected_status_codes` | Optional list of integers; absent means any 2xx |
| `interval_seconds` | 30–3600, default 60 |
| `timeout_seconds` | 1–30, default 5, and less than the interval |
| `degraded_latency_ms` | Optional positive latency threshold |
| `enabled` | Default `true` |
| `follow_redirects` | Default `false`; when `true`, every redirect is revalidated by the URL guard |

Environment variables (`CLOUDPULSE_*`):

| Variable | Default | Purpose |
|---|---|---|
| `CLOUDPULSE_CONFIG_PATH` | `config/services.yaml` | Service configuration file |
| `CLOUDPULSE_STORAGE` | `dynamodb` | `dynamodb` or `memory` |
| `CLOUDPULSE_TABLE_NAME` | `cloudpulse-checks` | DynamoDB table |
| `CLOUDPULSE_AWS_REGION` | `us-east-1` | AWS region for the DynamoDB client |
| `CLOUDPULSE_DYNAMODB_ENDPOINT_URL` | unset | Set to DynamoDB Local endpoint for Compose |
| `CLOUDPULSE_LOG_LEVEL` | `INFO` | Logging level |
| `CLOUDPULSE_RETENTION_DAYS` | `30` | TTL and maximum API history window |
| `CLOUDPULSE_MAX_CONCURRENCY` | `8` | Maximum simultaneous checks |
| `CLOUDPULSE_SHUTDOWN_TIMEOUT` | `10` | Grace period for in-flight checks on shutdown |
| `CLOUDPULSE_APP_VERSION` | `dev` | Version reported by readiness and OpenAPI |

## Tests and checks

```bash
.venv/bin/pytest -q
.venv/bin/ruff check src tests
.venv/bin/ruff format --check src tests
.venv/bin/bandit -q -r src
.venv/bin/pip-audit
```

The test suite uses local HTTP/HTTPS fixture servers, fake resolvers and Moto's DynamoDB mock. It does not call the public internet or AWS.

## Continuous integration

`.github/workflows/ci.yml` runs on pull requests, pushes to `main` and manual `workflow_dispatch`:

- **quality:** Python 3.12 setup, dependency installation, Ruff lint and format checks, Bandit, pip-audit and pytest.
- **container:** Docker build and Trivy image scan for fixable HIGH/CRITICAL vulnerabilities.
- **terraform:** detects Terraform files and runs `terraform fmt -check` and `terraform validate` against each Terraform root. It currently validates `infra/bootstrap` without a backend or AWS credentials and will automatically include future Terraform roots.

No AWS credentials, OIDC, registry pushes or deployments are configured in the workflow. Third-party actions are pinned to release commit SHAs.

## Verified AWS Deployment

CloudPulse was deployed to AWS (`us-east-1`) as a single-task ECS Fargate service using the Terraform stacks in `infra/` and the manual GitHub Actions OIDC workflow. The live PoC was verified end to end and then torn down cleanly.

**Initial live smoke test** — `/health/live`, `/health/ready`, Prometheus `/metrics` output, DynamoDB item count (12), and container startup logs:

![Initial live smoke test](docs/images/logs_2.png)

**Stateless replacement task after a 0 → 1 scale cycle** — graceful shutdown of the first task, a new task on a new ephemeral public IP, and DynamoDB items growing from 12 to 16 with no data loss:

![Stateless replacement task after scale cycle](docs/images/final.png)

**Live CloudWatch alarm and SNS email** — `LiveTaskCount` missing-data alarm transitioning from `INSUFFICIENT_DATA` to `ALARM` and delivered via SNS email (redacted). *Screenshot pending replacement with a true `OK` → `ALARM` capture after a redeploy and scale-to-zero.*

![LiveTaskCount missing-data alarm email](docs/images/alarm_2.png)

## Real-World IAM & Deployment Lessons Learned

- **`dynamodb:DescribeContinuousBackups`:** required by the Terraform AWS provider v6 `aws_dynamodb_table` post-create read even without point-in-time recovery enabled.
- **`ec2:DescribeNetworkInterfaces`:** required during security group and subnet teardown so EC2 can check for attached network interfaces (ENIs).
- **CloudWatch Logs resource-tagging permissions:** AWS provider v6 uses the current `*ForResource` / `*Resource` actions (`logs:ListTagsForResource`, `logs:TagResource`, `logs:UntagResource`) instead of the deprecated `ListTagsLogGroup` / `TagLogGroup` / `UntagLogGroup` actions.
- **ECS rollout completion race:** `aws ecs wait services-stable` can exit `0` while the PRIMARY deployment's `rolloutState` is still `IN_PROGRESS`, so the workflow now polls for a `COMPLETED` deployment on the expected task definition with steady task counts rather than using a one-shot rollback check.

## Security notes

- **SSRF / DNS rebinding:** `UrlGuard` permits only `http`/`https`, ports 80/443 by default, and globally routable destination addresses. `PinnedNetworkBackend` connects only to the validated addresses instead of resolving the hostname again. The original hostname is still used for the HTTP `Host` header, TLS SNI and certificate verification.
- Local fixture tests use explicit injected resolver, address policy and port allowlist; production defaults are never relaxed.
- Response bodies are not downloaded. Redirects are not followed by default; redirect targets are revalidated when enabled.
- Probe URLs are not logged by the `httpx` client logger; request logs omit query strings.
- There is no admin API in this version: monitored services are configured in version control. Plain HTTP is for localhost only; public deployment will require HTTPS.
- **Deploy role IAM scope:** the GitHub OIDC deploy role in `infra/bootstrap` is scoped to the specific state objects, ECR repository, DynamoDB table, ECS cluster/service/task definitions/tasks, log group, alarms, SNS topic and task roles it manages; EC2 network writes are limited to network resource types in the account/region. Actions where AWS IAM requires `Resource = "*"` (for example `ec2:Describe*`, `ecs:List*`, `ecs:DescribeTaskDefinition`, `ecs:DeregisterTaskDefinition`, `ecr:GetAuthorizationToken`, `logs:DescribeLogGroups`, `cloudwatch:DescribeAlarms` and `sts:GetCallerIdentity`) remain unscoped — see `infra/README.md`.

## Project status

- **Complete and verified locally:** application, scheduler, storage backends, REST API, Prometheus metrics, JSON logging, tests, Docker image build and Docker Compose with real DynamoDB Local (table schema, TTL, conditional writes and persisted checks across scheduled slots verified). Ruff lint/format, pytest, Bandit, pip-audit, the Docker build and a Trivy image scan were run locally with no findings. The DynamoDB repository is also verified against Moto's DynamoDB implementation.
- **Verified in GitHub Actions and on AWS:** CI lint/security/test, container build/scan and Terraform fmt/validate/config scan jobs pass. The manual OIDC workflow deployed the full `infra/app` stack, verified health, metrics and DynamoDB persistence, tested stateless task replacement and the `LiveTaskCount` SNS alarm, and destroyed the app stack cleanly.
- **Infrastructure as code:** `infra/bootstrap` (S3 state bucket, GitHub OIDC provider/deploy role, ECR repository and ECS task roles) remains in place for future deployments; `infra/app` (network, DynamoDB table, observability, ECS Fargate service and baseline alarms) was validated live and torn down. See `infra/README.md` for deployment and manual bootstrap teardown steps.

DynamoDB Local currently runs with `-inMemory`; stopping and removing its container deletes all stored checks. The Compose stack uses `amazon/dynamodb-local:latest` (observed version 3.3.2) and should be pinned to a tested tag before CI or shared use.

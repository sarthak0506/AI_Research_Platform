# AWS target (design only)

**Nothing here has been provisioned, planned or applied.** No AWS account is used by this
project. This page and the code in [infrastructure/terraform/](../../infrastructure/terraform/) are
the plan for the day you decide to move, and the cost of that move. The design reasons are in
[plan §30](../plan/11-aws-migration.md). This page covers what was built from it and what is still
missing.

## What was checked

```bash
make iac-check   # OpenTofu fmt + init (no backend) + validate, for envs/dev and envs/prod
```

- `tofu fmt -check` and `tofu validate` pass for both environments, with OpenTofu 1.13.11 and the
  AWS provider 6.75.0 (2026-12-16). CI runs the same checks in the `iac` job.
- No `plan` has been run. A plan needs AWS credentials, and its output depends on the account.
  Validation proves the code is well-formed and consistent with the provider's schema, not that
  AWS will accept every value.

**Why OpenTofu.** Terraform has been under the Business Source License since 1.6. OpenTofu is the
MPL-2.0 fork, and the brief asks for open-source tools first. The code is plain HCL and works
with either (≥ 1.10, which S3 state locking needs). The committed lock files list providers from
OpenTofu's registry, so a Terraform user's first `init` adds Terraform's own entries.

## Layout

```
infrastructure/terraform/
  modules/       13 modules, one concern each (below)
  stack/         the whole deployment, wired from the modules
  envs/dev/      sizes for dev; S3 state backend; tfvars and backend examples
  envs/prod/     sizes for prod
```

| Module | Creates |
|---|---|
| `network` | VPC over two AZs: public subnets (ALB, NAT), private (tasks), isolated (RDS, Valkey; no route out); the default security group emptied |
| `ecr` | Repositories for api, ml-service, gateway, searxng, sec-runner: immutable tags, scan on push, old images expired |
| `rds` | PostgreSQL 17, encrypted, TLS forced, master password generated and kept by RDS in Secrets Manager, final snapshot on delete |
| `elasticache` | Valkey with TLS and encryption at rest, `volatile-lru` as locally; replicas and failover when `nodes > 1` |
| `ecs-cluster` | Fargate and Fargate Spot, and a Service Connect namespace so services keep their Compose names (`http://gateway:8080`) |
| `ecs-service` | One container: task definition, security group, service with rollback on failed deploys, optional autoscaling; or a task definition only |
| `alb` | HTTPS only (HTTP redirects); `/api/*` to the api, anything else 404; WAF with AWS's common rules and a per-IP rate limit |
| `s3` | Private bucket: no public access, TLS-only policy, SSE-S3, optional expiry, optional CloudFront read |
| `cdn` | CloudFront for the UI. `/api/*` goes to the ALB, so UI and API are one site, as the `SameSite=Strict` refresh cookie needs. Security headers; client-side routes get `index.html` |
| `secrets` | Secrets Manager entries, **created empty** |
| `iam` | Task execution role (reads only the listed secrets); an api role (the exports bucket only); a role with no permissions for every other service; a GitHub OIDC deploy role for the main branch of one repository |
| `observability` | Log groups (30 days dev, 90 prod), error-count metrics from the JSON logs, an AWS Budgets alert at 80 % forecast and 100 % actual |
| `scheduler` | EventBridge Scheduler for the weekly security evaluation, **created disabled** |

### Security choices

- **No secret value is in this code or its state, with one exception.** Secrets Manager entries
  are created empty, and you put the values with `aws secretsmanager put-secret-value`. RDS keeps
  its own master password.
  - **The exception:** the ElastiCache auth token must be an argument. It comes from
    `TF_VAR_valkey_auth_token` in your shell and is stored in the state. The state bucket must
    therefore be private, encrypted and versioned.
- **The LLM provider keys reach the gateway task only.** This is the same split as in
  `docker-compose.prod.yml`, and a repo test checks it.
- **Network.** Tasks get no public IP. The database and Valkey sit in subnets with no route out.
  Only the ALB and CloudFront are public.
- **Deploys.** CI deploys through OIDC, so no AWS keys are stored in GitHub. The role accepts only
  `repo:<owner>/<name>:ref:refs/heads/main`.
- **Never applied by automation.** Nothing in the repository runs `apply`; a repo test enforces
  that.

## Code changes before a move

The application runs on AWS only after these changes. None of them is needed locally, so none is
built yet.

| # | Change | Why |
|---|---|---|
| 1 | TLS for Valkey (a `VALKEY_TLS` setting passed to `make_valkey`) | ElastiCache has transit encryption on |
| 2 | `sslmode=require` in `Settings.database_url` | `rds.force_ssl = 1` |
| 3 | Create the application roles and schemas on RDS: a one-off task that runs what `infrastructure/postgres/initdb/01-init.sh` does, with the RDS master secret | RDS does not run init scripts |
| 4 | Store PDF and DOCX exports in S3 instead of `EXPORT_DIR` | Tasks have no shared disk |
| 5 | Gateway and SearXNG images with their configuration built in | Compose mounts their config files |
| 6 | Bake the ml-service models into its image (or use EFS) | `models-init` fills a local volume |
| 7 | Publish `jobs_pending_per_worker` to CloudWatch | Worker autoscaling tracks it; today it is a Prometheus metric |
| 8 | Container health checks in the task definitions (the worker's `/tmp/worker-ready`, the others' `/health/live`) | Compose has them; the module does not yet |
| 9 | Optional: a Bedrock Guardrails provider | `GUARDRAILS_PROVIDER` accepts `bedrock` and `composite`, but only `local` is implemented |
| 10 | Decide where Langfuse runs (Langfuse Cloud or self-hosted) | Not in the skeleton |

## First apply, when you decide to

1. **Account and budget.**
   - Create an AWS Organization with separate dev, prod and security-eval accounts.
   - Set up IAM Identity Center users; never use root keys.
   - Create a budget alert before anything else.
2. **State bucket.** Create it once, by hand: versioning on, encryption on, public access blocked.
   Copy `backend.hcl.example` to `backend.hcl` (git-ignored).
3. **Variables.**
   - Copy `terraform.tfvars.example` to `terraform.tfvars` (git-ignored) and fill it.
   - Request the ACM certificates.
   - Point `api_origin_domain` at the ALB after the first apply.
4. **Plan and review.**

   ```bash
   cd infrastructure/terraform/envs/dev
   export TF_VAR_valkey_auth_token=...   # from a password manager, never a file
   tofu init -backend-config=backend.hcl
   tofu plan -out=dev.tfplan
   ```

   Read the plan in full. Apply it yourself, by hand, only if every line is what you expect.
5. **Secret values.** Put each value into Secrets Manager. Then push the images to ECR, pinned by
   digest in `images`.
6. **Database.** Run the role-creation task (change 3), then the `migrate` task. Restore a
   `make backup` dump with `pg_restore` if you are moving data. Valkey data is not migrated.
7. **Cut-over.** Publish the UI build to the UI bucket, then point DNS at CloudFront.

### Deploy job (designed, not written)

A `deploy.yml` workflow on `main`, after CI passes:

1. Assume the deploy role with `aws-actions/configure-aws-credentials`, pinned by SHA, with
   `id-token: write` on that job only.
2. Push the images to ECR, tagged with the git SHA.
3. Run the `migrate` task and wait for it to succeed.
4. Register new task definitions and update the services. A deployment that does not become
   healthy rolls back automatically.
5. Sync the UI build to S3 and invalidate CloudFront.

Database changes must follow expand-contract, so a rollback never meets an incompatible schema.

## Rough monthly cost

From [plan §30.4](../plan/11-aws-migration.md): always-on, demo scale, before free-tier credits,
not re-checked against current prices. Check with the AWS Pricing Calculator before deciding.

| Item | dev (as sized in `envs/dev`) | prod (as sized in `envs/prod`) |
|---|---|---|
| ALB + WAF | ~$25–35 | ~$25–35 |
| NAT gateway(s) + data | ~$35–45 (one) | ~$70–90 (two) |
| RDS | ~$15–25 (t4g.micro, single-AZ) | ~$50–70 (t4g.small, Multi-AZ) |
| ElastiCache for Valkey | ~$10–15 (one t4g.micro) | ~$45–60 (two t4g.small) |
| Fargate: api, worker, gateway, searxng, ml-service (2 vCPU / 6 GB) | ~$90–140 (worker on Spot) | ~$110–170 |
| CloudFront, S3, CloudWatch, Secrets Manager, public IPv4, ECR | ~$10–20 | ~$15–30 |
| **Total, before Langfuse** | **≈ $185–280** | **≈ $315–455** |

The dev column is close to the plan's estimate of about $180–290 a month. Langfuse self-hosted on AWS adds
about $60–120.

**Cost levers:**
- Scale services to zero outside demo hours.
- Use Spot for workers (dev already does).
- Use a NAT instance instead of a NAT gateway in dev.
- Use VPC endpoints for ECR, S3, Logs and Secrets Manager, to cut NAT traffic.
- Use Langfuse Cloud instead of self-hosting.

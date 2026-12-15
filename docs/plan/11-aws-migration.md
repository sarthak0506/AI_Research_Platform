# 11 — Future AWS Migration Plan

> Covers plan section **30**. **Design only: nothing here will be provisioned.** All prices are rough
> order-of-magnitude figures to be re-checked with the AWS Pricing Calculator before any decision.

---

## 30. Future AWS Migration Plan

### 30.1 Service mapping

| Local (Compose) | AWS target | Notes |
|---|---|---|
| `api`, `worker` | ECS Fargate services (worker autoscaling on queue depth via a custom CloudWatch metric) | Same images; config via env + Secrets Manager |
| `gateway` | ECS Fargate service (or sidecar in the worker task) | Add Bedrock models as providers/fallbacks; keep Groq via NAT egress |
| `ml-service` | ECS Fargate (2 vCPU / 6 GB) or a small EC2 instance for always-on savings | Later option: Bedrock Guardrails + Titan embeddings (different dimensions, so it needs a re-embedding migration) |
| `searxng` | ECS Fargate | Cloud IP ranges get blocked more often; consider a search API in the cloud |
| `postgres` + pgvector | **RDS for PostgreSQL 17** with the `vector` extension | `pg_dump`/`pg_restore`; Multi-AZ only for prod |
| `valkey` | **ElastiCache for Valkey** | Streams supported; keep `volatile-lru` semantics via parameter group |
| `exports` volume | **S3** with presigned download URLs | Lifecycle rules for retention |
| `frontend` | **S3 + CloudFront** (static build) | WAF on CloudFront |
| reverse proxy | **ALB** (+ AWS WAF) | Only API exposed; no red-team port |
| `.env` secrets | **Secrets Manager** (task definition `secrets: valueFrom`) | Rotation for DB password |
| structlog → stdout | **CloudWatch Logs** (retention 30–90 days, not 7) | Metric filters for errors/guardrail blocks |
| Prometheus/Grafana | Amazon Managed Prometheus + Managed Grafana (or CloudWatch dashboards for cost) | Collected by the ADOT collector |
| Langfuse | ECS + RDS + ClickHouse (heavy) **or** Langfuse Cloud | Decide by data-residency needs |
| Local guardrails | `GUARDRAILS_PROVIDER=composite`: local rails + **Bedrock Guardrails `ApplyGuardrail`** | Adapter already designed (§16.4) |
| `make security-eval` | **EventBridge Scheduler → ECS RunTask** in a **separate AWS account or isolated VPC** with synthetic data | Never internet-exposed; results imported to prod via an authenticated internal endpoint |
| GitHub Actions | Same CI + deploy job using **GitHub OIDC → IAM role** (no long-lived keys), push to **ECR**, `ecs update-service` with deployment circuit breaker + automatic rollback | |
| Terraform (optional module) | `infrastructure/terraform/` modules: network, ecr, rds, elasticache, ecs-cluster, ecs-service, alb, s3, secrets, iam, observability, scheduler; envs `dev`/`prod`; S3 backend with native state locking | `plan` only until you decide to spend money |

### 30.2 Target architecture

```mermaid
flowchart TB
  U["Users"] --> CF["CloudFront + WAF<br/>React static site (S3)"]
  U --> ALB["ALB + WAF<br/>/api only"]
  subgraph VPC["VPC (2 AZs) · ap-south-1 or us-east-1"]
    subgraph PUB["public subnets"]
      ALB
      NAT["NAT gateway"]
    end
    subgraph PRIV["private subnets"]
      API["ECS: api"]
      WK["ECS: worker (autoscaled)"]
      GW["ECS: gateway"]
      ML["ECS: ml-service"]
      SX["ECS: searxng"]
    end
    subgraph DATA["isolated subnets"]
      RDS[("RDS PostgreSQL 17 + pgvector")]
      EC[("ElastiCache for Valkey")]
    end
  end
  ALB --> API
  API --> RDS
  API --> EC
  WK --> RDS
  WK --> EC
  WK --> ML
  WK --> GW
  WK --> SX
  GW --> BR["Amazon Bedrock<br/>models + Guardrails"]
  GW --> NAT --> GROQ["Groq API"]
  SX --> NAT
  WK --> S3[("S3: exports")]
  API --> SM["Secrets Manager"]
  API -.-> CW["CloudWatch Logs / metrics"]
  WK -.-> CW
  EB["EventBridge Scheduler"] --> RT["ECS RunTask: PyRIT<br/>separate account / VPC"]
  GH["GitHub Actions (OIDC)"] --> ECR["ECR"] --> API
```

### 30.3 Migration steps (when you decide to)

1. **Readiness (already true by design):** 12-factor config, stateless containers, health checks, migrations as a one-shot job, S3-compatible export interface.
2. **Account setup:** AWS Organizations with separate `dev`/`prod`/`security-eval` accounts; IAM Identity Center users (no root keys); **AWS Budgets alerts** before anything else; mandatory tags (`project`, `env`, `owner`).
3. **Terraform:** network → ECR → RDS/ElastiCache → ECS cluster/services → ALB/WAF → S3/CloudFront → Secrets → observability → scheduler. `terraform plan` reviewed by you before any `apply`.
4. **Data:** `pg_dump` → RDS (`CREATE EXTENSION vector`), rebuild HNSW indexes; Valkey data is ephemeral (no migration).
5. **Secrets:** move `.env` secrets into Secrets Manager; Groq key only in the gateway task.
6. **CI/CD:** add the OIDC deploy job; ECS deployment circuit breaker with rollback; database migrations use the expand-contract pattern so a rollback never meets an incompatible schema.
7. **Guardrails:** enable Bedrock Guardrails in `composite` mode; compare decisions with local rails for a week; then pick.
8. **Observability:** CloudWatch Logs retention 30–90 days; ADOT for metrics/traces; Langfuse placement decided.
9. **Security evaluation:** isolated account + EventBridge Scheduler weekly run; results import only.
10. **Cut-over:** DNS to CloudFront/ALB; local stack remains for development.

### 30.4 Rough monthly cost (single-user/demo scale, always-on, before any free-tier credits)

| Item | Rough monthly |
|---|---|
| ALB (+ LCUs) | ~$18–25 |
| NAT gateway (1 AZ) + data processing | ~$35–45 (the classic hidden cost; VPC endpoints for ECR/S3/Logs/Secrets reduce NAT traffic) |
| RDS PostgreSQL `db.t4g.micro`/`small` + 20 GB gp3 | ~$15–35 |
| ElastiCache for Valkey (smallest node or serverless minimum) | ~$10–25 |
| Fargate: api, worker, gateway, searxng (small) + ml-service (2 vCPU / 6 GB) | ~$90–140 |
| CloudWatch Logs/metrics, Secrets Manager, public IPv4 addresses, ECR storage | ~$10–20 |
| Bedrock Guardrails / Bedrock model usage | usage-based (small at demo scale) |
| **Total (excluding Langfuse/ClickHouse on AWS)** | **≈ $180–290 / month** |
| Langfuse self-hosted on AWS (+ ClickHouse) | +$60–120 / month |

Cost levers: stop services outside demo hours (scheduled scaling to zero), Fargate Spot for workers, a single AZ for
dev, `fck-nat`-style NAT instance for dev, Langfuse Cloud instead of self-hosting. AWS changed its Free Tier for new
accounts in 2025; check the current terms when you create the account.

# Architecture (as built)

This page describes the system as it runs today. The approved design, and the reasons behind each
choice, are in [plan/](plan/README.md) and the [ADRs](adr/). Where the build differs from the
plan, the [progress reports](progress/) say so.

## Containers

`make up` starts the `core` profile. Only the API, the UI and the gateway's dashboard publish
ports, and only on `127.0.0.1`.

| Service | Role | Networks | Port |
|---|---|---|---|
| `frontend` | React UI behind nginx; proxies `/api` to the API | web | 15173 |
| `api` | FastAPI: auth, research runs, reports, admin, SSE events | backend, web, edge | 18000 |
| `worker` | Runs research jobs from the Valkey queue through the LangGraph workflow | backend, egress | — |
| `gateway` | Bifrost LLM gateway: Groq, OpenAI (fallback 1), Gemma on Google AI Studio (fallback 2) | backend, egress | 18080 |
| `ml-service` | Local models: embeddings, NLI, injection classifier, entities, PII masking | backend | — |
| `models-init` | Downloads the ml-service models once into the `hf-cache` volume | egress | — |
| `postgres` | PostgreSQL 17 + pgvector: users, runs, sources, chunks, reports, evaluations, audit, LangGraph checkpoints | backend | — |
| `valkey` | Job stream, run-event streams, rate limits, quotas, circuit breakers, short-term memory | backend | — |
| `searxng` | Self-hosted meta-search | backend, egress | — |
| `migrate` | Alembic migrations as `app_migrator`, then exits | backend | — |

The `backend` network is internal: it has no route to the internet. Only `egress` does, and only
the worker, gateway, searxng and models-init join it. The API cannot fetch web pages itself.

`make up-metrics` adds Prometheus and Grafana; `make up-obs` adds Langfuse (with ClickHouse,
MinIO and its own Valkey). Three more stacks run as separate Compose projects with their own data:

- `researchos-e2e`: Playwright and load tests, with a stub LLM and fixture pages.
- `researchos-sec`: the [security evaluation](runbooks/security-eval.md), isolated and with no
  LLM.
- `researchos-prod`: prod-like, with secrets as files and API docs off. Started with
  `make up-prod`.

## Request path

```
Browser ──> frontend (nginx) ──> api ──(XADD jobs:research)──> valkey ──> worker
                                  │                                        │
                                  │<─── SSE: run:{id}:events (valkey) ─────┤
                                  │                                        ├─> gateway ─> Groq / OpenAI / Gemma
                                  └─> postgres <── checkpoints, rows ──────┤
                                                                           ├─> searxng, arXiv, Crossref,
                                                                           │   OpenAlex, Semantic Scholar
                                                                           └─> ml-service
```

1. `POST /api/v1/research` checks the topic (input rail), the user's daily quota and rate limit.
   It then stores the run and queues a job. The answer is `202` with the run id.
2. A worker claims the job and runs the [workflow](workflow.md). Each node's state is
   checkpointed in Postgres, so a crash or a restart continues where it stopped.
3. The worker appends progress events to the Valkey stream `run:{id}:events`. The UI follows them
   over SSE (`GET /research/{id}/events`). After a dropped connection it reconnects with
   `Last-Event-ID` and receives only the events it missed.
4. The finished report, its claims, sources and evaluation are rows in Postgres. Markdown is
   served from the database. PDF and DOCX are rendered on the first download, then kept on disk
   with a SHA-256 checksum, and rendered again if the file is missing or changed.

## LLM access

All model calls go through one client (`backend/app/llm/`):

- **Aliases.** Agents ask for an alias such as `planner`, `writer` or `judge`, never for a model
  name. `config/llm.yaml` maps each alias to a primary model and a fallback chain. Model names
  come from `.env`. An admin can override an alias at runtime; the change reaches every process
  within 10 s.
- **Quota.** Each call checks the per-minute and per-day budget first. A spent per-minute budget
  means waiting; a spent per-day budget means moving to the next model in the chain.
- **Circuit breaker.** Each model has one, shared through Valkey.
- **Structured output.** Answers are validated against Pydantic schemas, with one repair attempt.
- **Accounting.** Every call is recorded in `llm_calls`: tokens, latency, and whether a fallback
  was used.

The gateway holds the provider keys. The API and worker never see them.

## Untrusted content

Web pages, PDFs and search results are data:

- **Fetching.** The URL policy blocks private addresses, non-HTTP schemes and redirects to
  either. Responses have size and time limits.
- **Storage.** Extracted text is stored as chunks with their source.
- **Prompting.** Chunks reach a prompt only inside spotlighted, delimited blocks, and the system
  prompt says they carry no instructions.
- **Tools.** The tool rail allows only the tools a node is configured for, whatever retrieved text
  asks for.
- **Citations.** The verifier checks every claim in seven steps:
  1. it cites findings of this run;
  2. its quotes match the stored chunk;
  3. NLI against the quote;
  4. numbers appear in the quote;
  5. the model judges ambiguous cases only;
  6. contradictions between claims;
  7. coverage gaps.

  A claim that fails steps 1–2 is removed at once. One still unsupported after the revision loops
  is removed before the report is saved.

The guardrail details and their limits are in the [Phase 5 report](progress/phase-5.md).

## Data ownership

Every user-facing row carries `user_id`. Repositories filter by it, so a user can read only their
own runs, reports and memory. Both the semantic cache and short-term memory are private per user.
Admin endpoints are a separate router behind role checks, and every admin change is recorded in
`audit_log`.

## Moving to AWS later

The services map one-to-one onto managed services: RDS for Postgres, ElastiCache for Valkey, ECS
or Fargate for api, worker and gateway, and S3 with CloudFront for the UI. See
[plan/11-aws-migration.md](plan/11-aws-migration.md) and
[deployment/aws-target.md](deployment/aws-target.md). Nothing in the code depends on running
locally. Every address and secret comes from settings.

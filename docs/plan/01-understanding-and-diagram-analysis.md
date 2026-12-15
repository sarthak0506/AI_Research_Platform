# 01 — Project Understanding & Architecture Diagram Analysis

> Covers plan sections **1** (understanding) and **2** (diagram analysis).
> Status: **PLANNING — awaiting approval.** Nothing here is implemented yet.

---

## 1. Understanding of the Project

### 1.1 What we are building

**ResearchOS** is a self-hosted, multi-agent research platform. A signed-in user types a research
topic (e.g. *"Impact of Generative AI on Employment in India"*), picks a depth (Quick / Standard / Deep),
and watches four cooperating agents work in real time:

1. **Search agent** plans the research, runs web and academic searches, fetches and cleans sources.
2. **Summarization agent** turns raw sources into atomic, source-linked findings and flags conflicts.
3. **Writing agent** composes a structured report in which every factual sentence carries citation markers.
4. **Verification agent** checks each claim against the stored evidence, sends gaps back to search
   and wording problems back to the writer, and openly lists whatever it could not resolve.

The output is a report with credible sources, verifiable citations, per-claim confidence indicators,
a quality score and Markdown / PDF / DOCX downloads.

### 1.2 Why (the real goals)

| Goal | What it means in practice |
|---|---|
| **Portfolio-quality, production-oriented** | Real auth, RBAC, migrations, tests, CI, observability, and security testing: built properly at small scale, not toy scripts. |
| **Learning the engineering** | Each component is a recognisable industry pattern (LLM gateway, semantic cache, guardrails, LLM-as-judge, red teaming) built so it can be explained in an interview. |
| **Zero / near-zero cost** | Runs on your laptop with free/open-source software and Groq's free tier; no AWS bill. |
| **Cloud-ready** | Every local component maps 1:1 to an AWS service, so migration is a deployment change, not a rewrite. |

### 1.3 Non-goals (for v1)

- Multi-tenant SaaS billing, organisations/teams, SSO.
- Real-time collaborative editing of reports.
- Training or fine-tuning models.
- Guaranteeing factual truth. We guarantee **traceability** (every claim → stored evidence) and
  **disclosure** (unsupported claims are labelled), which is the honest maximum.
- Provisioning any paid cloud resource.

### 1.4 Anti-goals (these would make it a failure even if it "works")

- A report that **invents** a citation, URL, statistic or finding. Prevented structurally (see §15/§16).
- Showing an **LLM judge score as if it were proof** of accuracy.
- One user's research, memory or cached report **leaking** to another user.
- Retrieved web content being able to **change agent instructions or trigger tools**.
- Fake/hard-coded AI output anywhere in the product path (test doubles live only in the test suite).
- Silent truncation, silent fallback, or silent quality degradation. Every degradation is recorded and shown.

### 1.5 Success criteria (definition of "done" for v1)

1. A Standard-depth report on a supported topic completes end-to-end on your laptop using Groq's free tier,
   with ≥ 8 unique sources, ≥ 80 % of claims evidence-supported, and **zero** fabricated citations.
2. Killing the worker mid-run and restarting it resumes the run from its last checkpoint.
3. Groq outage / rate-limit → the run continues on Ollama (slower) and the UI shows "fallback active".
4. A semantically equivalent repeat query by the same user is served from cache in < 2 s; a different user
   does **not** get that cached report (unless the shared-cache policy explicitly allows it).
5. The security dashboard shows a full PyRIT evaluation run executed in the isolated security profile.
6. CI is green: lint, type-check, unit + integration tests, dependency and secret scans, image builds.

### 1.6 Environment facts that shape the plan (inspected on your machine)

| Fact | Impact |
|---|---|
| CPU: Intel i5-6200U, **2 cores / 4 threads**, no NVIDIA GPU | Ollama fallback will be **slow** (≈ 3–8 tok/s on a 3–4 B model). Fallback = "degraded but working" mode, not a peer of Groq. Local ML models must be small (≤ ~200 M params) and loaded **once**. |
| RAM: 23 GiB total, ~14 GiB available (22 other containers running) | Core profile fits; the full profile (Langfuse + ClickHouse + Grafana + Ollama) is tight. Stop unrelated stacks while running `full`. |
| Disk: **24 GB free** (drive 88 % full); Docker reports ~24 GB reclaimable | Not enough for the full stack plus models. **Free space until ≥ 45 GB is free before Phase 3** (see §10). Use CPU-only PyTorch wheels (saves ~2–3 GB per image). |
| Ports **3000, 5432, 6379, 8000, 9000, 9001** already in use | Every host port is configurable in `.env`, with non-conflicting defaults (§27). Internal services are not published to the host at all. |
| Python 3.12.3, uv 0.13, Node 22, Docker 29 + Compose 2.40, git, make | Good baseline: Python 3.12 is the target runtime; Node 22 LTS satisfies current Vite. |
| Ollama not installed | Install natively (recommended on this machine) or run in Compose (§10). |
| Project path contains spaces (`AI Research Platform`) | Works, but some tooling breaks on spaced paths. Recommend a space-free path such as `~/Documents/research-os` (decision for you, §28). |

---

## 2. Analysis of the Supplied Architecture Diagram

The diagram **was received** and is a reasonably complete AWS-targeted reference. It is analysed below
as-is; findings are numbered (`D1`…) so later sections can reference them.

### 2.1 Component inventory (as drawn)

| # | Diagram component | Role in diagram | Verdict for ResearchOS | Local replacement |
|---|---|---|---|---|
| 1 | User (browser / API client) | Sends HTTPS requests | Keep | React SPA + API clients |
| 2 | ALB (`:80 → App`, `:8001 → Red Team`) | Ingress | Keep concept; **remove public red-team port** (D12) | Caddy/Vite dev proxy (optional) |
| 3 | API Key check (`X-API-Key`, 401) | Auth | **Replace**: a shared key has no user identity (D1) | JWT auth + RBAC (+ optional per-user API keys) |
| 4 | Rate limiter (10 req / 60 s per IP, Redis counter) | Abuse control | Keep, extend with per-user + token budgets (D2) | Valkey sliding window + budget counters |
| 5 | Bedrock Guardrail — input check | Hate / PII / weapons / prompt attacks | Keep concept, swap implementation | NeMo Guardrails + Presidio + classifier + rules |
| 6 | Redis Stream job queue | Async processing | Keep | Valkey Streams + consumer group |
| 7 | Redis semantic cache (cos ≥ 0.95) | Instant return | **Merge** into one pgvector cache tier (D3, D4) | pgvector `semantic_cache_entries` (+ Valkey exact-hash L1) |
| 8 | pgvector "exact LTM match" (≥ 0.90) | Return stored report | **Merge** with #7; 0.90 is unsafe for direct serving (D3) | Same table, stricter eligibility |
| 9 | pgvector "related LTM" (0.8–0.9) → writer context | Memory enrichment | Keep, and also feed the planner | `memory_items` retrieval |
| 10 | SentenceTransformer `all-MiniLM-L6-v2` (384-d, in-process) | Embeddings | Keep (model configurable); host it once (D13) | `ml-service` embeddings endpoint |
| 11 | ① Search agent "finds key facts, uses session history" | Research | Keep; **add actual search/fetch tools** (D5) | SearXNG + academic APIs + safe fetcher |
| 12 | ② Summarizer "condenses into bullet points" | Summaries | Keep; **must preserve citations** (D6) | Source-linked `Finding` objects |
| 13 | ③ Writer "uses LTM context" | Report | Keep; structured output, citations as IDs | Section-by-section JSON → renderer |
| 14 | ④ Critic "fact checks, retries if fails" → always back to Search | Verification | Keep; **route by failure type, cap loops** (D7) | Verifier + conditional routing |
| 15 | Bedrock Guardrail — output check | Block harmful output | Keep concept | Output rails (moderation, PII, secrets, grounding) |
| 16 | TensorZero `:3000` sidecar | LLM gateway | Keep the gateway pattern; **product needs a decision**: TensorZero was archived in June 2026 (§3.2) | `gateway` container (Bifrost recommended) |
| 17 | OpenAI GPT-4o primary / Groq `llama-3.1-8b-instant` fallback | Providers | **Change**: Groq primary, Ollama fallback (your constraint) | Groq → Ollama |
| 18 | LangSmith (`@traceable`, 4 eval scores) | Tracing / eval | **Replace** (paid SaaS; data leaves machine) (D10) | Self-hosted Langfuse + DeepEval |
| 19 | Save + Evaluate: store results, LLM-as-judge | Persistence / eval | Keep; **gate what gets stored** (D8) | Evaluation node + eligibility rules |
| 20 | Redis ElastiCache (cache, session, queue) | STM + queue | Keep; **fix eviction-policy conflict** (D11) | Valkey with `volatile-lru` |
| 21 | RDS PostgreSQL 15 + pgvector | LTM | Keep; use PG 17 | `pgvector/pgvector:pg17` |
| 22 | ECS Fargate: App task (FastAPI + worker + TensorZero) | Compute | Keep shape; split API/worker processes | Compose services `api`, `worker`, `gateway` |
| 23 | ECS: Red Team task (PyRIT 0.14.0) | Security testing | Keep; **isolate from production** (D12) | `security` Compose profile, isolated network & data |
| 24 | EventBridge weekly red-team trigger | Scheduling | Keep for AWS; locally a Make target / cron | `make security-eval` (+ optional cron) |
| 25 | Secrets Manager | Secrets | Future AWS | `.env` (git-ignored) + Docker secrets |
| 26 | CloudWatch (logs, 7 days) | Logs | Future AWS; add metrics + traces | structlog JSON → stdout; Prometheus; Langfuse |
| 27 | ECR (3 images) | Registry | Future | Local images; optional GHCR |
| 28 | Terraform (VPC, ECS, ALB, RDS, …, S3 lock) | IaC | Keep as **optional future module** | `infrastructure/terraform/` (not applied) |
| 29 | GitHub Actions (build 3 images, push, deploy, auto-rollback) | CI/CD | Keep; **add quality & security gates** (D15) | Lint, types, tests, scans, image build |

### 2.2 Request flow as drawn

`User → ALB → API key → rate limit → Bedrock input guardrail → Redis Stream → Redis semantic cache
→ (miss) pgvector exact LTM → (miss) pgvector related LTM → Search → Summarizer → Writer → Critic
→ (fail → Search | pass) → Bedrock output guardrail → Store results + LLM-as-judge`, with every agent
calling TensorZero (`POST /inference`) and LangSmith tracing each node.

### 2.3 What the diagram gets right

- **Gateway pattern**: every model call goes through one place (TensorZero), which makes fallback, metrics and model swaps easy.
- **Cheapest checks first**: cache and memory are consulted before expensive agents run.
- **Async queue**: long-running research is decoupled from the HTTP request.
- **Guardrails on both sides** of the pipeline.
- **Security testing is a first-class workload** (PyRIT categories: jailbreak, XPIA, Crescendo, Skeleton Key).
- **Infrastructure as code and automated rollback** are planned from the start.

### 2.4 Issues, risks and missing components

Severity: 🔴 critical (breaks a core requirement) · 🟠 major (quality/safety/reliability risk) · 🟡 minor.

| ID | Sev | Finding | Why it matters | Fix in this plan |
|---|---|---|---|---|
| **D1** | 🔴 | Auth is a single shared `X-API-Key`. | No user identity means no per-user memory isolation, no RBAC, no admin dashboard, no history, no cache scoping. | JWT access/refresh tokens, `user`/`admin`/`security_analyst` roles; optional hashed per-user API keys (§16, §18). |
| **D2** | 🟠 | Rate limit is *requests per IP* only. | One Deep request can burn 100 k+ tokens; Groq's free tier is limited by **tokens/day**, not requests. Per-IP limits also break behind proxies/NAT. | Per-user request limits + per-run and per-user-per-day **token budgets** + a global per-model quota mirror of Groq limits (§15). |
| **D3** | 🔴 | Semantic cache serves a stored report at cos ≥ 0.95 (Redis) and an "exact LTM match" at ≥ 0.90 (pgvector) with **no user, freshness, version or quality checks**. | Cross-user data leakage; stale reports; reports produced by old prompts/models; and **false hits**: "…employment in India" vs "…employment in the US" can score > 0.9 with small embedding models. | One cache tier with eligibility filters (owner/scope, TTL + freshness, pipeline/prompt/model version, quality score, approval) **plus an entity/constraint guard** (geography, time-frame, named entities must match) and thresholds calibrated per embedding model (§14). |
| **D4** | 🟠 | Vector search in Redis needs a vector-capable Redis (Redis Stack / Redis 8 query engine / valkey-search). | Extra module dependency and a second vector store to keep consistent with pgvector. | Keep vectors only in pgvector; Valkey holds exact-hash L1 lookups, sessions, queue, counters. |
| **D5** | 🔴 | The Search agent has **no search or fetch tool** in the diagram. | Without retrieval the "research" comes from model memory, so there are no real sources and citations cannot be checked. This is the biggest gap. | SearXNG + academic APIs (arXiv, OpenAlex, Semantic Scholar, Crossref) + SSRF-safe fetcher + extraction + source store (§3, §5). |
| **D6** | 🔴 | Summarizer outputs "bullet points"; nothing carries source IDs forward. | The citation chain breaks at step ②, so the verifier cannot check anything. | Typed `Finding{statement, source_id, chunk_id, quote}` objects; the writer may only cite IDs that exist. |
| **D7** | 🟠 | Critic failure always loops back to Search, with no retry cap. | Writing problems (mis-attributed citation, overclaiming) don't need new research; the uncapped loop risks infinite cost. | Verifier classifies issues → `research_gap` → targeted search; `writing_issue` → writer revision; configurable max loops; unresolved claims disclosed (§5, §6). |
| **D8** | 🟠 | Every result is stored to cache and LTM, and evaluation runs *after* storage. | Low-quality or adversarially influenced reports get cached and fed into future runs (memory poisoning). | Evaluate → output-guard → **then** persist; only reports meeting the quality/grounding/safety gate enter cache/LTM (§14, §17). |
| **D9** | 🔴 | No defence against **indirect prompt injection** in retrieved web pages (input guardrail only sees the user's prompt). | XPIA is exactly the attack the red-team box tests, yet no layer defends against it. | Retrieved-content rails (sanitise, classify, spotlight/delimit), capability separation (agents that read web text have **no tools**), tool allow-lists (§16). |
| **D10** | 🟠 | LangSmith is a hosted SaaS (paid beyond the free developer tier); prompts and outputs leave your machine. | Conflicts with the free/local constraint and with PII hygiene. | Self-hosted Langfuse with redaction; Prometheus + Grafana for metrics (§10). |
| **D11** | 🟠 | One Redis is used as **cache + session store + job queue**. | With an `allkeys-*` eviction policy Redis may silently evict queued jobs; with `noeviction` the cache fills memory and writes fail. | Valkey with `maxmemory-policy volatile-lru`: cache/session keys always carry a TTL, so only they are evictable, and queue streams carry none. Memory alerts. |
| **D12** | 🔴 | Red-team task attacks the **production** app through a **public ALB port** (`:8001`) on a weekly schedule. | Adversarial prompts pollute prod memory/cache/LTM, consume production quotas, skew guardrail metrics, and expose an attack tool on the internet. | Separate `security` profile: isolated network, separate database/Valkey index, synthetic users/data, fixture search provider, restricted tools, never publicly exposed (§16, §20). |
| **D13** | 🟡 | Embedding model drawn as an external box; in reality in-process in each container. | Loading models in both API and worker doubles RAM. On this laptop that matters. | One `ml-service` container hosts embeddings, NLI, PII and injection models once, shared by API, worker and security runs. |
| **D14** | 🟠 | No progress streaming, job status, cancellation, or result-delivery path. | Users wait blind for minutes; a crashed worker loses the run. | SSE progress backed by a per-run Valkey Stream (resumable with `Last-Event-ID`), status API, cancel/resume, LangGraph Postgres checkpointing (§6). |
| **D15** | 🟠 | CI builds and deploys but shows no tests, lint, type checks or security scans. | Broken or vulnerable images can be auto-deployed. | CI gates: ruff, mypy, pytest, frontend checks, pip-audit/npm audit, secret scanning, image scan, then build (§21). |
| **D16** | 🟠 | TensorZero is shown alone, but its observability features need a database (ClickHouse, or Postgres with `pg_cron`/`pg_trgm`/`pgvector`) that is missing from the diagram. TensorZero itself has since been archived (§3.2). | Hidden dependency; unmaintained component. | Gateway is swappable; gateway-side observability optional; the app records its own `llm_calls` (§15). |
| **D17** | 🟡 | Fallback `llama-3.1-8b-instant` is a large quality drop from GPT-4o, with no per-agent model choice. | Writer/verifier quality collapses on fallback without anyone noticing. | Per-agent model aliases in `config/llm.yaml`; fallback marked on the run and shown in the UI; evaluation notes it (§15). |
| **D18** | 🟡 | PostgreSQL 15; logs kept 7 days only; no audit log; no data-retention or deletion path. | Compliance/learning gap; can't honour "delete my data". | PG 17, `audit_log`, retention jobs, user data-deletion API (§13, §18). |
| **D19** | 🟡 | No frontend or admin console in the diagram. | Requirements specify both. | React user + admin shells (§19). |
| **D20** | 🟡 | Output guardrail "blocks harmful responses" but defines no user-facing outcome. | The user gets an unexplained failure. | Blocked/masked outcomes are explicit run states with a user-safe explanation and a logged security event. |

### 2.5 Dependencies implied by the diagram (made explicit)

```
LangGraph pipeline ─┬─> LLM gateway ──> Groq / Ollama     (+ gateway DB only if gateway observability on)
                    ├─> Embeddings (ml-service) ──> pgvector
                    ├─> Search tools ──> SearXNG / academic APIs / public web (egress)
                    ├─> Postgres (sources, reports, LTM, checkpoints)
                    └─> Valkey (STM, progress events, counters)
API ──> Valkey (queue, rate limits) ──> Worker ──> LangGraph pipeline
Guardrails (ml-service + NeMo) ──> LLM gateway (for LLM-based rails only)
Evaluation (DeepEval) ──> LLM gateway ;  Langfuse ──> Postgres + ClickHouse + MinIO + its own Valkey
PyRIT (isolated) ──> API under test ;  PyRIT attacker/scorer LLM ──> isolated gateway (Ollama route)
```

**Bottom line:** the diagram is a sound skeleton for a RAG-less "LLM pipeline". Turning it into a
research platform needs, at a minimum, **D5 + D6 (real evidence and an unbroken citation chain)**,
**D1 + D3 (identity-scoped memory and cache)**, **D9 (indirect-injection defences)** and **D12 (isolated
red teaming)**. The rest are reliability and quality upgrades.

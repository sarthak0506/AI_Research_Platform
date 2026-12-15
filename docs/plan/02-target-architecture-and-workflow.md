# 02 — Recommended Architecture & End-to-End Workflow

> Covers plan sections **3** (recommended architecture & improvements) and **4** (end-to-end workflow with Mermaid).

---

## 3. Recommended Architecture

### 3.1 Design principles

1. **Evidence first.** Every factual sentence is traceable: `claim → citation id → source → chunk → stored text`.
   The LLM never writes URLs or reference lists. Those are rendered from the database.
2. **Capability separation.** Components that *read untrusted web text* (summarizer, writer, verifier) have **no
   tools**. Components that *have tools* (search) never act on web text, only on the user's topic and the plan.
   Tool calls are made by deterministic graph code, not by free-form LLM tool selection.
3. **Gateway-agnostic LLM access.** All model calls go to one OpenAI-compatible gateway endpoint through one
   backend module (`app/llm/`). Prompts, output schemas and per-agent model choices live **in this repo**, versioned.
   The gateway does provider adapters, keys, retries, fallback and metrics, and can be swapped by config.
4. **Quota-aware by design.** Groq's free tier is limited per model by requests/day, tokens/minute and tokens/day.
   Fewer, well-packed LLM calls; deterministic work wherever possible (ranking, references, methodology,
   citation checks); local NLI for verification; LLM only where judgement is needed.
5. **Load each ML model once.** A single `ml-service` hosts embeddings, NLI, PII and injection models and the NeMo
   rails runtime, shared by API, worker and security runs (matters on a 23 GB laptop).
6. **Durable, observable runs.** Every run has a `run_id` (also the LangGraph `thread_id`) and a `trace_id`;
   state is checkpointed to Postgres after every step; progress events go to a per-run Valkey stream.
7. **Isolation for adversarial testing.** Red-team runs use a separate Compose project with its own data, network
   and quotas. Their content never reaches production memory or cache.
8. **Cloud-portable.** Each container maps to one AWS service (§30). No local-only shortcuts in the code paths.

### 3.2 Key decision needed first: the LLM gateway

**Verification result (2026-12-15):** the TensorZero GitHub repository was **archived on 2026-06-12** and is
read-only; the last release is `2026.6.0` (2026-06-04). It is still Apache-2.0, still runs, and is
compatible with our providers (native `groq` provider; Ollama via its OpenAI-compatible provider with
`api_key_location = "none"`). But it will receive **no security fixes, provider updates or bug fixes**.

| Option | Status | Fit | Risks | Verdict |
|---|---|---|---|---|
| **A. Bifrost** (maximhq/bifrost) | Active (releases this week), Apache-2.0, Go | Native **Groq, Ollama, Bedrock** providers; automatic fallbacks, retries, load balancing; budgets / rate limits; native Prometheus metrics; tracing; OpenAI-compatible API; single small container | Younger project (~10 k★); some features (guardrails, clustering, adaptive LB) are enterprise-only (we don't need them) | ✅ **Recommended** |
| **B. TensorZero 2026.6.0** pinned | **Archived**, Apache-2.0, Rust | Exactly what was specified; native Groq; Ollama via OpenAI-compatible; retries/fallbacks/timeouts; rate limiting (Valkey/Postgres); `/metrics`; observability optional (Postgres needs `pg_cron`, `pg_trgm`, `pgvector`) | No patches ever again (last release itself fixed a high-risk vuln); portfolio signal of using a dead project | ⚠️ Acceptable only if you want TensorZero specifically for learning |
| **C. LiteLLM Proxy** | Active, MIT core + enterprise dir | Most widely used; native Groq/Ollama; fallbacks, cooldowns, budgets, Langfuse callbacks | **Two release-pipeline compromises in 2026** (PyPI 1.82.7/1.82.8 in March, PyPI+Docker 1.107.0 on 21 Oct); some ops features enterprise-only | ⚠️ Viable with strict digest pinning, but not first choice for a credential-holding component |
| D. No gateway (in-app router only) | n/a | Fewest moving parts | Loses the "central gateway" pattern you want to demonstrate | ❌ |

**The design below works with A, B or C unchanged.** The backend talks to `{GATEWAY_BASE_URL}/chat/completions`
(`GATEWAY_BASE_URL` already ends in `/v1`) with a model chosen from a per-agent alias. Only `infrastructure/gateway/` config differs. Throughout this plan "**the gateway**" means
whichever you pick. **Bifrost is assumed in examples until you decide (question Q1, §28).**

### 3.3 Approaches considered for the other big choices

| Decision | Options considered | Pick | Why |
|---|---|---|---|
| Where local ML models run | (a) in-process in API and worker; (b) one shared `ml-service` | **(b)** | Models load once (~1.5–2 GB saved); keeps torch/spaCy/NeMo out of the API image; same HTTP shape as a future Bedrock Guardrails / SageMaker endpoint. |
| Background execution | (a) Celery; (b) Taskiq/arq; (c) thin Valkey Streams consumer | **(c)** | Matches the diagram; ~200 lines; we need custom semantics anyway (cancel flags, resume from checkpoint, heartbeat via `XCLAIM`, dead-letter stream). Celery is heavy and not asyncio-native; arq is in maintenance mode. |
| Vector store for cache and memory | (a) Redis/Valkey vectors + pgvector; (b) pgvector only | **(b)** | One source of truth, transactional with reports, metadata filters in SQL, no extra module. Valkey keeps an exact-hash L1 only. |
| Where prompts live | (a) in gateway config (TensorZero style); (b) in repo, rendered by backend | **(b)** | Gateway-agnostic; versioned with code; prompt hash stamped on every call and cache entry. |
| Frontend | (a) two separate apps; (b) one Vite app with separate user/admin shells | **(b)** | Shared design system and auth; admin bundle lazy-loaded and RBAC-enforced on the server; one build/deploy. |
| Real-time progress | (a) WebSockets; (b) SSE | **(b)** | One-directional, works through proxies, auto-reconnect with `Last-Event-ID`; cancel/approve use normal POSTs. |

### 3.4 Component view

```mermaid
flowchart LR
  subgraph Client["Browser"]
    U["User dashboard<br/>Admin dashboard<br/>React + TS + Tailwind"]
  end

  subgraph Core["Compose profile: core"]
    FE["frontend<br/>Vite dev / nginx"]
    API["api<br/>FastAPI + Pydantic<br/>auth · RBAC · rate limit · SSE"]
    WK["worker<br/>LangGraph runner<br/>4 agents + eval"]
    ML["ml-service<br/>embeddings · NLI · Presidio<br/>injection classifier · NeMo rails"]
    GW["gateway<br/>LLM gateway<br/>Bifrost recommended"]
    SX["searxng<br/>metasearch"]
    PG[("postgres 17 + pgvector<br/>app data · sources · LTM<br/>semantic cache · checkpoints")]
    VK[("valkey<br/>job stream · run events<br/>STM · rate limits · L1 cache")]
    MIG["migrate<br/>Alembic one-shot"]
  end

  subgraph Obs["Compose profile: observability"]
    LF["Langfuse web + worker"]
    CH[("ClickHouse")]
    S3[("MinIO")]
    PR["Prometheus"]
    GF["Grafana"]
  end

  subgraph Ext["Internet"]
    GROQ["Groq API<br/>primary LLM"]
    WEB["Public web<br/>arXiv · OpenAlex · Semantic Scholar · Crossref"]
  end

  OL["Ollama on host<br/>fallback LLM"]

  U --> FE
  FE -->|"REST + SSE"| API
  API --> PG
  API --> VK
  API -->|"input rails"| ML
  VK -->|"jobs"| WK
  WK --> PG
  WK --> VK
  WK -->|"embed · NLI · rails"| ML
  WK -->|"chat completions"| GW
  ML -->|"LLM-based rails"| GW
  WK -->|"queries"| SX
  SX --> WEB
  WK -->|"SSRF-safe fetch"| WEB
  GW -->|"primary"| GROQ
  GW -->|"fallback"| OL
  MIG --> PG

  API -.->|"traces"| LF
  WK -.->|"traces + scores"| LF
  LF --- CH
  LF --- S3
  PR -.->|"scrape /metrics"| API
  PR -.-> WK
  PR -.-> GW
  PR -.-> ML
  GF --> PR
```

The **security profile** is a *separate Compose project* (`researchos-sec`) with its own Postgres/Valkey volumes,
an internal-only network, a fixture web server serving synthetic (poisoned) pages, and a PyRIT runner. See §16 and §20.

### 3.5 Component responsibilities

| Component | Responsibilities | Does **not** do |
|---|---|---|
| `frontend` | UI, auth token handling, SSE consumption, charts | Business rules (server is the authority) |
| `api` | Auth (JWT), RBAC, request validation, rate limiting + quota checks, **synchronous input guardrails**, run creation, enqueue, SSE relay, report/export/memory/cache/admin endpoints | Long-running work, LLM calls (except via ml-service rails) |
| `worker` | Consume jobs, execute LangGraph with Postgres checkpointer, call tools, gateway, ml-service; emit progress events; enforce budgets/timeouts; handle cancel/resume | Accept HTTP traffic |
| `ml-service` | `/embed`, `/nli`, `/pii/analyze`, `/pii/anonymize`, `/injection/classify`, `/rails/{input,retrieved,output}`; batch endpoints; model warm-up | Persist anything (stateless) |
| `gateway` | Provider adapters (Groq, Ollama, later Bedrock/OpenAI/Gemini), API keys, retries/backoff, fallback chains, timeouts, gateway-level rate limits, Prometheus metrics | Prompts, business budgets (app owns them) |
| `searxng` | Aggregate results from configured engines; JSON API | Fetch full pages (worker does) |
| `postgres` | System of record: users, runs, sources, chunks, claims, reports, evaluations, guardrail events, LTM, semantic cache, LangGraph checkpoints, audit | Queueing |
| `valkey` | Job stream + consumer group, per-run event streams, STM sessions, rate-limit/budget counters, circuit-breaker state, exact-hash L1 cache, fetched-page cache | Durable records (everything important is in Postgres) |
| Langfuse | Per-run traces, spans per node, generations per LLM call, eval scores | Being required: the app works with it off |
| Prometheus/Grafana | Time-series metrics, dashboards, alerts | Per-request debugging (Langfuse does) |

### 3.6 Improvements over the supplied diagram (summary)

| Diagram finding | Improvement |
|---|---|
| D1 shared API key | JWT + RBAC (`user`, `admin`, `security_analyst`) + optional hashed personal API keys |
| D2 per-IP limit only | Per-user request limits, per-run token budgets, per-user daily token quota, global per-model quota mirror |
| D3/D4 two loose cache tiers | One pgvector cache with owner/scope, freshness, version, quality and entity-guard checks; Valkey exact-hash L1 |
| D5 no search tools | SearXNG + academic APIs + SSRF-safe fetcher + extraction + chunking + embeddings + source store |
| D6 citations lost | Typed `Finding`/`Claim` objects carry `source_id`/`chunk_id` end to end; references rendered from DB |
| D7 blind retry loop | Issue-typed routing (research gap → search, writing issue → writer), capped loops, disclosure |
| D8 store everything | Evaluate → output-guard → gated persistence (quality ≥ threshold, grounded, safe) |
| D9 no indirect-injection defence | Retrieved-content rails, spotlighting, tool-less readers, tool allow-lists, URL policy |
| D10 LangSmith | Self-hosted Langfuse (optional profile) + Prometheus/Grafana |
| D11 eviction conflict | Valkey `volatile-lru`, TTL on every cache/session key, none on streams |
| D12 public red-team port | Isolated `researchos-sec` project, internal network, synthetic data |
| D13 duplicate models | `ml-service` |
| D14 no progress/resume | SSE + per-run event stream + Postgres checkpoints + cancel/resume |
| D15 ungated CI | Lint, types, tests, audits, secret scan, image scan before build/publish |
| D16 hidden gateway DB | Gateway observability optional; app records its own `llm_calls` |
| D17 silent quality drop on fallback | Per-agent model aliases; fallback flagged on run, shown in UI, reflected in score |

---

## 4. End-to-End Workflow

### 4.1 Request lifecycle (sequence)

```mermaid
sequenceDiagram
  autonumber
  actor U as User (browser)
  participant A as api
  participant M as ml-service
  participant V as valkey
  participant W as worker (LangGraph)
  participant P as postgres
  participant G as gateway
  participant S as searxng / web

  U->>A: POST /api/v1/research {topic, mode}
  A->>A: JWT auth, RBAC, rate limit, daily token quota
  A->>M: POST /rails/input (length, secrets, PII, injection, moderation)
  M-->>A: allow | mask | block (+ findings)
  alt blocked
    A->>P: guardrail_event (redacted)
    A-->>U: 422 with user-safe reason
  else allowed
    A->>P: insert research_run (status=queued, trace_id)
    A->>V: XADD jobs:research {run_id}
    A-->>U: 202 {run_id, events_url}
  end
  U->>A: GET /research/{id}/events (SSE)
  A->>V: XREAD run:{id}:events (from Last-Event-ID)
  W->>V: XREADGROUP jobs:research
  W->>P: load or create checkpoint (thread_id = run_id)
  W->>M: embed topic
  W->>P: semantic cache + LTM lookup (scoped to user)
  alt eligible cache hit
    W->>M: re-run output rails on cached report
    W->>P: link run to cached report (status=completed, cache_hit)
  else miss
    W->>G: plan research (JSON)
    par per sub-question
      W->>S: search queries
      W->>S: fetch + extract pages (SSRF-safe)
      W->>M: retrieved-content rails + embeddings
    end
    W->>P: store sources, chunks, embeddings
    W->>G: summarize evidence batches (JSON findings)
    W->>G: write report sections (JSON, citation ids only)
    W->>M: NLI claim vs evidence
    W->>G: LLM-verify ambiguous claims
    opt gaps or writing issues and loops left
      W->>G: targeted search / revise sections
    end
    W->>G: LLM-judge rubric metrics
    W->>M: output rails (PII, moderation, secrets)
    W->>P: report, claims, evaluation, then gated LTM + cache write
  end
  W->>V: XADD run:{id}:events (progress at every step)
  V-->>A: events
  A-->>U: SSE progress, then completed
  W->>V: XACK jobs:research
```

### 4.2 LangGraph workflow (nodes and routing)

```mermaid
flowchart TD
  START(["START<br/>run_id = thread_id"]) --> CL["cache_lookup<br/>embed · L1 hash · pgvector · eligibility"]
  CL -->|"eligible hit"| OGC["output_guard<br/>re-check cached report"]
  OGC --> FIN
  CL -->|"miss"| MR["memory_retrieval<br/>STM session + LTM related items"]
  MR --> PL["plan_research<br/>Search agent: intent, sub-questions, queries"]
  PL --> HPA{"plan approval<br/>required?"}
  HPA -->|"yes"| INT1[["interrupt: user edits or approves plan"]]
  INT1 --> FAN
  HPA -->|"no"| FAN
  FAN["fan-out via Send<br/>one branch per sub-question"] --> SQ["search_subquestion ×N<br/>search · fetch · extract · rails · chunk · embed"]
  SQ --> RS["rank_and_select<br/>dedupe · credibility · relevance · diversity"]
  RS --> SM["summarize ×batches<br/>Summarization agent: findings + quotes"]
  SM --> SY["synthesize<br/>merge findings · conflicts · gaps"]
  SY --> WR["write_report<br/>Writing agent: section-by-section JSON"]
  WR --> VF["verify<br/>Verification agent: citations · NLI · LLM check"]
  VF --> RT{"route_after_verify"}
  RT -->|"research_gap and search loops left"| TS["targeted_search<br/>gap queries"]
  TS --> RS
  RT -->|"writing_issue and write loops left"| WR
  RT -->|"pass, or limits reached"| EV["evaluate<br/>deterministic + LLM judge"]
  EV --> OG["output_guard<br/>PII · moderation · secrets · grounding gate"]
  OG -->|"blocked"| BLK["finalize_blocked"]
  OG -->|"allowed"| HRV{"human review<br/>required?"}
  HRV -->|"yes"| INT2[["interrupt: reviewer approves or rejects"]]
  INT2 --> PS
  HRV -->|"no"| PS["persist<br/>report · claims · eval<br/>gated LTM + cache write · STM update"]
  PS --> FIN(["END<br/>final event"])
  BLK --> FIN
```

Every node: (1) checks the cancel flag, (2) checks wall-clock and token budget, (3) emits `node_started` /
`node_completed` events, (4) writes an `agent_executions` row, (5) opens a Langfuse span when tracing is enabled.

### 4.3 Run status state machine

```mermaid
stateDiagram-v2
  [*] --> queued
  queued --> running: worker picks job
  running --> awaiting_input: interrupt (plan approval / review)
  awaiting_input --> running: resume with decision
  running --> completed: passed all gates
  running --> completed_with_warnings: unresolved claims, fallback used, or budget-truncated
  running --> blocked: output guardrail block
  running --> failed: unrecoverable error after retries
  running --> cancelling: user cancels
  cancelling --> cancelled: node boundary reached
  failed --> queued: user resumes from checkpoint
  cancelled --> queued: user resumes from checkpoint
  completed --> [*]
  completed_with_warnings --> [*]
  blocked --> [*]
```

A cache hit ends in `completed` with `cache_hit = true` and a link to the source report.

### 4.4 Progress events (SSE contract)

Events are appended to Valkey stream `run:{run_id}:events` (capped, TTL 24 h after completion) and mirrored
to Postgres only as `agent_executions` summaries. The SSE endpoint replays from `Last-Event-ID`, so a browser
refresh loses nothing.

```json
{ "id": "1734251234567-0", "type": "node_completed", "run_id": "…", "trace_id": "…",
  "node": "search_subquestion", "agent": "search", "branch": "sq-2",
  "ts": "2026-12-15T10:21:04Z", "data": { "sources_found": 14, "sources_kept": 6 },
  "usage": { "llm_calls": 1, "input_tokens": 1830, "output_tokens": 412 }, "fallback": false }
```

Event types: `run_queued`, `run_started`, `cache_hit`, `node_started`, `node_progress`, `node_completed`,
`llm_fallback`, `guardrail_flag`, `awaiting_input`, `retry`, `budget_warning`, `run_completed`, `run_failed`,
`run_cancelled`, `run_blocked`.

### 4.5 Research modes (defaults; all configurable)

| Setting | Quick | Standard | Deep |
|---|---|---|---|
| Sub-questions | 3 | 5 | 8 |
| Sources kept (initial cap + extra allowed for gap loops) | 6 (+0) | 12 (+2) | 24 (+4) |
| Pages fetched (max) | 12 | 30 | 60 |
| Verify → search loops | 0 | 1 | 2 |
| Verify → writer loops | 1 | 2 | 2 |
| Plan approval (HITL) | off | optional | on by default |
| LLM-judge metrics | 1 call | 2 calls | 3 calls |
| Tokens: typical / hard cap per run | ~40 k / 60 k | ~110 k / 150 k | ~250 k / 320 k |
| LLM calls: typical / hard cap per run | ~10 / 15 | ~20 / 30 | ~40 / 60 |
| Wall-clock limit | 5 min | 15 min | 40 min |

> **Free-tier reality check:** with planning limits of ~200 k tokens/day and possibly as few as ~100
> requests/day **per model** (verify yours at console.groq.com/settings/limits), you can expect roughly
> **3–5 Standard runs per day**, or one Deep run, before overflow goes to the slow local fallback. The
> quota manager (§15) makes this visible instead of failing mysteriously.

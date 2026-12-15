# 10 — `.env.example`, Information Needed From You, Resource Usage & Hidden Costs

> Covers plan sections **27** (complete `.env.example`), **28** (information and credentials required from you) and
> **29** (expected resource usage and hidden costs).

---

## 27. Complete `.env.example` (placeholders only)

Conventions: values marked `__GENERATE__` are filled by `make secrets` (uses `openssl rand -hex 32` or Python
`secrets`); values marked `__FROM_…__` come from an external console or UI. Provider API keys are passed **only to the
gateway container**; the API and worker never receive them. Model IDs here override `config/llm.yaml` aliases.

```dotenv
# =====================================================================
# ResearchOS — environment configuration (copy to .env; NEVER commit .env)
# =====================================================================

# ---------- General ----------
COMPOSE_PROJECT_NAME=researchos
COMPOSE_PROFILES=core                       # core | core,observability | full
APP_ENV=dev                                 # dev | test | prod_like | security_eval
APP_NAME=ResearchOS
LOG_LEVEL=INFO
LOG_FORMAT=json                             # json | console
TZ=UTC
PIPELINE_VERSION=1                          # bump to invalidate semantic-cache entries

# ---------- Host ports (defaults avoid 3000, 5432, 6379, 8000, 9000, 9001 already in use) ----------
FRONTEND_PORT=15173
API_PORT=18000
LANGFUSE_PORT=13001
GRAFANA_PORT=13002
PROMETHEUS_PORT=19090
GATEWAY_ADMIN_PORT=18080                    # bound to 127.0.0.1 only

# ---------- API & authentication ----------
API_PUBLIC_URL=http://localhost:18000
FRONTEND_ORIGIN=http://localhost:15173
CORS_ALLOWED_ORIGINS=http://localhost:15173
API_DOCS_ENABLED=true
JWT_SECRET=__GENERATE__
JWT_ALGORITHM=HS256
JWT_ACCESS_TTL_MINUTES=15
JWT_REFRESH_TTL_DAYS=7
REGISTRATION_ENABLED=true
INITIAL_ADMIN_EMAIL=admin@example.local
INITIAL_ADMIN_PASSWORD=__GENERATE__
INTERNAL_SERVICE_TOKEN=__GENERATE__         # security-eval result import

# ---------- Rate limits & quotas ----------
RATE_LIMIT_REQUESTS_PER_MINUTE=60
RATE_LIMIT_AUTH_PER_MINUTE=10
RATE_LIMIT_RESEARCH_PER_HOUR=10
USER_DAILY_RESEARCH_QUOTA=10
USER_DAILY_TOKEN_QUOTA=300000

# ---------- PostgreSQL ----------
POSTGRES_HOST=postgres
POSTGRES_PORT=5432
POSTGRES_DB=researchos
POSTGRES_USER=researchos
POSTGRES_PASSWORD=__GENERATE__
POSTGRES_MIGRATOR_PASSWORD=__GENERATE__     # role app_migrator (DDL, migrations)
POSTGRES_APP_PASSWORD=__GENERATE__          # role app_rw (application)
POSTGRES_READONLY_PASSWORD=__GENERATE__     # role readonly (Grafana/analytics)
DB_POOL_SIZE=10
DB_POOL_MAX_OVERFLOW=5

# ---------- Valkey ----------
VALKEY_HOST=valkey
VALKEY_PORT=6379
VALKEY_PASSWORD=__GENERATE__
VALKEY_DB_APP=0
VALKEY_MAXMEMORY=512mb                      # policy volatile-lru set in valkey.conf

# ---------- Worker ----------
WORKER_CONCURRENCY=1
JOB_STREAM=jobs:research
JOB_CONSUMER_GROUP=workers
JOB_HEARTBEAT_SECONDS=30
JOB_CLAIM_IDLE_SECONDS=120
JOB_MAX_DELIVERIES=3
RESEARCH_MODES_PATH=/app/config/research_modes.yaml

# ---------- LLM gateway (decision Q1) ----------
GATEWAY_KIND=bifrost                        # bifrost | tensorzero | litellm
GATEWAY_BASE_URL=http://gateway:8080/v1
GATEWAY_API_KEY=__GENERATE:sk-bf-__         # app → gateway virtual key (Bifrost needs the sk-bf- prefix)
LLM_CONFIG_PATH=/app/config/llm.yaml
LLM_DEFAULT_TIMEOUT_S=60
LLM_FALLBACK_TIMEOUT_S=900

# ---------- Model aliases (override config/llm.yaml; no model names in code) ----------
LLM_MODEL_LARGE=groq/openai/gpt-oss-120b
LLM_MODEL_SMALL=groq/openai/gpt-oss-20b
LLM_MODEL_MODERATION=groq/openai/gpt-oss-safeguard-20b
LLM_MODEL_FALLBACK=ollama/qwen3:4b
LLM_MODEL_FALLBACK_MODERATION=ollama/llama-guard3:1b
LLM_REASONING_EFFORT_DEFAULT=low

# ---------- Groq quota mirror (copy YOUR numbers from console.groq.com/settings/limits) ----------
QUOTA_LARGE_RPM=10
QUOTA_LARGE_RPD=100
QUOTA_LARGE_TPM=8000
QUOTA_LARGE_TPD=200000
QUOTA_SMALL_RPM=10
QUOTA_SMALL_RPD=100
QUOTA_SMALL_TPM=8000
QUOTA_SMALL_TPD=200000
QUOTA_MODERATION_RPD=100
QUOTA_MODERATION_TPM=2000

# ---------- Provider credentials (mounted ONLY into the gateway container) ----------
GROQ_API_KEY=__FROM_CONSOLE_GROQ_COM__
OLLAMA_BASE_URL=http://host.docker.internal:11434
OPENAI_API_KEY=                             # future, optional
GEMINI_API_KEY=                             # future, optional
AWS_REGION=                                 # future Bedrock (use SSO/role creds, never root keys)

# ---------- Search & retrieval ----------
SEARCH_PROVIDER=searxng                     # searxng | fixture (security_eval) | brave | tavily
SEARXNG_URL=http://searxng:8080
SEARXNG_SECRET=__GENERATE__
ACADEMIC_SOURCES=arxiv,openalex,semantic_scholar,crossref
OPENALEX_API_KEY=                           # recommended, free
SEMANTIC_SCHOLAR_API_KEY=                   # optional, free
CROSSREF_MAILTO=                            # optional contact address for Crossref polite pool
BRAVE_SEARCH_API_KEY=                       # optional paid/free-tier provider
TAVILY_API_KEY=                             # optional
FETCH_USER_AGENT=ResearchOS/0.1 (research bot; contact in repo README)
FETCH_MAX_BYTES=5242880
FETCH_CONNECT_TIMEOUT_S=5
FETCH_READ_TIMEOUT_S=15
FETCH_MAX_REDIRECTS=3
FETCH_RESPECT_ROBOTS=true
FETCH_PER_DOMAIN_DELAY_S=1.0
FETCH_CACHE_TTL_HOURS=6

# ---------- ml-service (local models) ----------
ML_SERVICE_URL=http://ml-service:8100
EMBEDDING_MODEL=BAAI/bge-small-en-v1.5
EMBEDDING_DIM=384                           # changing this requires a migration + re-embedding
NLI_MODEL=cross-encoder/nli-deberta-v3-small
INJECTION_MODEL=protectai/deberta-v3-base-prompt-injection-v2
SPACY_MODEL=en_core_web_md
HF_HOME=/models/hf
HF_TOKEN=                                   # only if a gated model (Prompt Guard 2) is chosen; used by models-init only
HF_HUB_OFFLINE=1                            # ml-service never downloads; models-init does
TORCH_NUM_THREADS=2

# ---------- Guardrails ----------
GUARDRAILS_PROVIDER=local                   # local | bedrock | composite
GUARDRAILS_NEMO_ENABLED=true
GUARDRAILS_LLM_SELFCHECK_ENABLED=true
MAX_TOPIC_CHARS=500
MAX_FOLLOWUP_CHARS=1000
INJECTION_BLOCK_THRESHOLD=0.90
INJECTION_FLAG_THRESHOLD=0.60
RETRIEVED_QUARANTINE_THRESHOLD=0.90         # retrieved web chunks (calibrated in Phase 5)
RETRIEVED_FLAG_THRESHOLD=0.60
PII_ACTION=mask                             # mask | block
PII_INDIA_RECOGNIZERS=true
BEDROCK_GUARDRAIL_ID=                       # future
BEDROCK_GUARDRAIL_VERSION=                  # future

# ---------- Memory & semantic cache ----------
STM_SESSION_TTL_HOURS=24
STM_RECENT_QUERIES_TTL_DAYS=7
LTM_ENABLED=true
LTM_RELATED_THRESHOLD=0.75
LTM_DEFAULT_RETENTION_DAYS=365
CACHE_ENABLED=true
CACHE_HIT_THRESHOLD=0.93                    # calibrate with scripts/calibrate_cache.py
CACHE_SHARED_ENABLED=false
CACHE_MIN_QUALITY=75
CACHE_TTL_VOLATILE_DAYS=2
CACHE_TTL_SLOW_DAYS=14
CACHE_TTL_STATIC_DAYS=60

# ---------- Evaluation ----------
EVALUATION_ENABLED=true
EVALUATION_CONFIG_PATH=/app/config/evaluation.yaml
DEEPEVAL_TELEMETRY_OPT_OUT=YES              # exact accepted value verified in Phase 6

# ---------- Exports ----------
EXPORT_DIR=/data/exports

# ---------- Observability ----------
METRICS_ENABLED=true
TRACING_ENABLED=false                       # true when the observability profile is running
LANGFUSE_HOST=http://langfuse-web:3000
LANGFUSE_PUBLIC_KEY=__FROM_LANGFUSE_UI__
LANGFUSE_SECRET_KEY=__FROM_LANGFUSE_UI__
LANGFUSE_MASK_CONTENT=true                  # client-side redaction before export

# ---------- Langfuse self-hosted (observability profile) ----------
LANGFUSE_DB_NAME=langfuse
LANGFUSE_SALT=__GENERATE__
LANGFUSE_ENCRYPTION_KEY=__GENERATE__        # 64 hex chars
NEXTAUTH_SECRET=__GENERATE__
NEXTAUTH_URL=http://localhost:13001
LANGFUSE_VALKEY_PASSWORD=__GENERATE__       # Langfuse's own Valkey (noeviction)
CLICKHOUSE_USER=clickhouse
CLICKHOUSE_PASSWORD=__GENERATE__
MINIO_ROOT_USER=minio
MINIO_ROOT_PASSWORD=__GENERATE__
GRAFANA_ADMIN_USER=admin
GRAFANA_ADMIN_PASSWORD=__GENERATE__

# ---------- Security evaluation (isolated project researchos-sec) ----------
SEC_GATEWAY_MODE=ollama_only                # ollama_only | groq_allowed
SEC_ATTACKER_MODEL=ollama/qwen3:4b
SEC_SCORER_MODEL=ollama/qwen3:4b
SEC_MAX_TURNS=8
SEC_RESULTS_DIR=./security-evaluation/results   # bind mount; imported by `make security-import`
SEC_IMPORT_URL=http://localhost:18000/api/v1/internal/security/import   # called from the host, not from the sec stack
```

---

## 28. Information & Credentials Required From You

**Please do not paste API keys into chat.** Put them in `.env` yourself after Phase 0 creates it.

### 28.1 Decisions (most important first)

| # | Decision | Options | My recommendation |
|---|---|---|---|
| **Q1** | **LLM gateway** (TensorZero is archived) | Bifrost · TensorZero 2026.6.0 pinned · LiteLLM | **Decided 2026-12-15: Bifrost**; design stays swappable |
| Q2 | Repository location | Use this folder (path has spaces) · new space-free folder, e.g. `~/Documents/research-os` | Space-free folder |
| Q3 | GitHub repository visibility | Public (unlimited Actions minutes, free CodeQL, portfolio-visible) · Private | Public once secrets hygiene is in place (from day 1 with pre-commit scanning) |
| Q4 | Free disk space | You run `docker builder prune` (and review images) to reach ≥ 45 GB free | Required before Phase 3 |
| Q5 | Injection classifier | ProtectAI v2 (ungated, archived) · Llama Prompt Guard 2 22M (gated: HF account + licence with personal details) | ProtectAI v2 now; benchmark Prompt Guard later if you're comfortable with the licence form |
| Q6 | Tracing backend on this laptop | Self-hosted Langfuse v4 (heavy, fully local) · Langfuse Cloud Hobby (free, data leaves machine) · Arize Phoenix (light, ELv2) | Self-hosted Langfuse, started on demand |
| Q7 | Ollama installation | Native (recommended) · Compose container (+3.5 GB image) | Native |
| Q8 | Shared (cross-user) cache | Off · On with opt-in | Off for v1 |
| Q9 | Account creation | Open registration · admin-created only | Open registration in dev, admin-only in prod-like |
| Q10 | Project licence | MIT · Apache-2.0 | Apache-2.0 (patent grant), or MIT if you prefer simplicity |
| Q11 | Contact address in HTTP User-Agent / Crossref `mailto` | Provide one you're happy to expose to third-party sites · leave blank | Optional; a dedicated project address if any |
| Q12 | Your actual Groq limits | Copy from console.groq.com/settings/limits into `.env` | Needed in Phase 2 |
| Q13 | Topic policy | Default disallowed list (§16.2) · additions/removals | Default |
| Q14 | Retention defaults (§13.4) | Accept · change | Accept |
| **Q15** | Paid Groq key for **evaluation and red-team runs only** (≈ $1–2 per full regression; product stays on free tier) | Allow · free tier only (regression spread over 2–3 days; multi-turn red-team results labelled smoke-level with a local 4 B attacker) | Free tier first; decide after Phase 6 when you see real quota usage |
| Q16 | Hand-score ~10 reports (≈ 1–2 h) to calibrate the LLM judge | Yes · skip (judge reliability then stays unmeasured and is labelled so) | Yes, once, in Phase 6 |

### 28.2 Credentials (you add them to `.env`)

| Credential | Needed by | Required? |
|---|---|---|
| `GROQ_API_KEY` | Phase 0 smoke test | **Yes** |
| `OPENALEX_API_KEY` | Phase 3 | Recommended |
| `SEMANTIC_SCHOLAR_API_KEY` | Phase 3 | Optional |
| `HF_TOKEN` | Phase 5 | Only if Q5 = Prompt Guard |
| Langfuse project keys | Phase 9 | Generated in your local Langfuse |
| GitHub repository | Phase 0 | Yes for CI (no token stored in the repo) |

---

## 29. Expected Resource Usage & Potential Hidden Costs

### 29.1 Per-run estimates (planning figures, to be measured from Phase 4)

| | Quick | Standard | Deep |
|---|---|---|---|
| LLM calls (Groq) | ~10 | ~20 | ~40 |
| Tokens (in + out, incl. reasoning) | ~40 k | ~110 k | ~250 k |
| Pages fetched / sources kept | 12 / 6 | 30 / 12 | 60 / 24 |
| Chunks embedded | ~150 | ~400 | ~900 |
| Wall-clock on Groq (your laptop) | 2–4 min | 6–12 min | 20–35 min |
| Wall-clock fully on Ollama (CPU) | 20–40 min | 1–2 h | not recommended |
| DB growth per run | ~0.3 MB | ~1–2 MB | ~3–5 MB |
| Network per run | ~10 MB | ~30 MB | ~60 MB |
| Estimated cost **if** on Groq paid tier (Dec 2026 prices) | < $0.02 | ~$0.04–0.06 | ~$0.10–0.15 |

**CPU hotspot:** the injection classifier (DeBERTa-base) is the slowest local model on your CPU (roughly 0.2–0.4 s per
512-token chunk). Plan: scan only chunks of *selected* sources, batch them, and switch to an ONNX int8 export or the
22 M Prompt Guard model if it becomes the bottleneck.

**One-time downloads:** container images ~10–14 GB (all profiles), Ollama models ~4 GB, Hugging Face models ~1.5 GB,
spaCy model ~40 MB.

### 29.2 Hidden or easy-to-miss costs

| Item | Detail |
|---|---|
| **Groq free tier can change** | Limits/model lists change without notice (Llama 3.x shut down Aug 2026). If you outgrow it, the pay-as-you-go tier is cheap at this scale (≈ $5 per 100 Standard runs at current prices) but needs a card on file. |
| Preview models | `gpt-oss-safeguard-20b` and Prompt Guard on Groq are *preview* models and may disappear quickly; local fallbacks cover them. |
| GitHub private repos | Actions minutes and package storage have limited free allowances on private repos; public repos avoid this. |
| Disk | Docker images, ClickHouse and Postgres volumes grow; retention jobs and `docker system prune` habits needed. |
| Laptop wear and heat | Sustained CPU inference (Ollama, NLI) runs fans hot; SSD writes from ClickHouse. |
| Optional search APIs | If SearXNG engines get blocked often, a paid or free-tier search API may become attractive. |
| Langfuse Cloud (if chosen in Q6) | Free Hobby tier has usage caps and retention limits; data leaves your machine. |
| Enterprise-gated features | Langfuse server-side masking/retention/audit and Bifrost guardrails/clustering are enterprise-only. We implement our own equivalents where needed. |
| Your time | The largest cost: ~72 focused days (§25). |
| Future AWS | Real money from the first hour (ALB, NAT gateway, RDS, ElastiCache, Fargate, public IPv4, logs). See §30 before creating any resource. |

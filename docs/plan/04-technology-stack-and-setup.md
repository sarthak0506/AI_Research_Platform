# 04 — Technology Stack, Free Alternatives, API Keys, Software & Hardware

> Covers plan sections **7** (stack + justification), **8** (free alternatives), **9** (API keys),
> **10** (software & installation) and **11** (hardware).
> Versions and licences were checked against PyPI/npm/GitHub/official docs on **2026-12-15**. They will be pinned
> in lockfiles (`uv.lock`, `package-lock.json`) and image digests in Phase 0, and re-checked at each phase start.

---

## 7. Technology Stack with Justification

### 7.1 Runtime choices

| Decision | Choice | Why |
|---|---|---|
| Python version | **3.12** | Every dependency supports it. NeMo Guardrails' Presidio extra (`sdd`) requires Python < 3.13, and NeMo itself needs < 3.14. 3.12 is already on your machine. |
| Package manager | **uv** (0.13.x) | Fast, lockfile-based, manages Python versions; matches your installed toolchain. |
| Node version | **22 LTS** (you have 22.23.1) | Vite 8 needs ≥ 22.12; React Router 8 needs ≥ 22.22. |
| DB driver | **psycopg 3** (async) for both SQLAlchemy and the LangGraph checkpointer | One driver instead of psycopg + asyncpg; the official Postgres checkpointer requires psycopg 3. |

### 7.2 Backend & AI stack

| Layer | Choice (version Dec 2026) | Licence | Justification | Alternatives considered |
|---|---|---|---|---|
| API framework | FastAPI 0.168 + Pydantic 2.14 + pydantic-settings 2.16 | MIT | Async, typed, automatic OpenAPI/Swagger | Litestar (smaller ecosystem) |
| ORM / migrations | SQLAlchemy 2.1 (async) + Alembic 1.20 | MIT | Mature, typed 2.x API, first-class migrations | SQLModel (thin layer, less control) |
| Database | PostgreSQL 17 + **pgvector 1.0.0** (`pgvector/pgvector:1.0.0-pg17`) | PostgreSQL | One store for relational data, vectors, checkpoints. RDS supports it. pgvector 1.0 enables HNSW iterative scans by default, so filtered vector queries return enough rows | Qdrant/Chroma (a second store to keep consistent) |
| Cache / queue / STM | **Valkey 9.2** (`valkey/valkey:9.2-alpine`) + `valkey` (valkey-py 6.2) client | BSD-3 | Truly open-source Redis fork; Streams for queues; maps to ElastiCache for Valkey | Redis 8 (AGPL/SSPL/RSAL tri-licence) |
| Orchestration | **LangGraph 1.3.3** + `langgraph-checkpoint-postgres` 3.3.0 | MIT | Required. Typed state, `Send`, `interrupt`, `RetryPolicy`, `TimeoutPolicy`, durable checkpoints. Runs standalone (no LangSmith / paid server) | CrewAI, AutoGen (less control over state/routing) |
| LLM gateway | **Bifrost** (decided 2026-12-15; version pinned in Phase 0, ADR-001) or TensorZero 2026.6.0 (archived) | Apache-2.0 | See §3.2. OpenAI-compatible endpoint, native Groq/Ollama/Bedrock, fallbacks, retries, Prometheus | LiteLLM (2026 supply-chain incidents) |
| LLM client | `openai` Python SDK pointed at the gateway (SDK retries disabled) | Apache-2.0 | Standard protocol, `response_format` JSON schema, raw headers for rate-limit info | raw httpx |
| Primary LLM | **Groq**: `openai/gpt-oss-120b` (writer, planner, verifier), `openai/gpt-oss-20b` (extraction, synthesis, judge), `openai/gpt-oss-safeguard-20b` (moderation, preview) | provider ToS | Free tier, very fast, strict `json_schema` structured outputs on gpt-oss models. **Llama 3.x models were shut down on Groq on 2026-08-16**; aliases keep us insulated from such churn | — |
| Fallback LLM | **Ollama 0.40** with `qwen3:4b` (2.5 GB, instruct) and `llama-guard3:1b` (1.6 GB); `llama3.2:3b` as lighter alternative | MIT | Runs on CPU; OpenAI-compatible `/v1`. **Slow on your CPU**, so it is a continuity mode | gemma3:4b, phi4-mini |
| Web search | **SearXNG** (`searxng/searxng`, pinned date tag) with JSON format enabled | AGPL-3.0 (run unmodified as a separate service) | Free, self-hosted metasearch; arXiv/PubMed/Semantic Scholar engines built in | Brave/Tavily APIs (optional pluggable providers) |
| Academic APIs | arXiv API, OpenAlex, Semantic Scholar, Crossref (direct clients) | free | Reliable structured metadata (DOI, dates, citations) | Google Scholar (fragile scraping) |
| Extraction | trafilatura 2.4 (HTML), pypdf (PDF) | Apache-2.0 / BSD | Best open-source main-content extraction. trafilatura is now Apache-2.0 | readability-lxml |
| Embeddings | sentence-transformers 6.3 + **`BAAI/bge-small-en-v1.5`** (384-d) | Apache-2.0 / MIT | Small and CPU-friendly with good retrieval quality; 384-d keeps indexes small. `all-MiniLM-L6-v2` (diagram's choice) and `intfloat/multilingual-e5-small` (Indic languages) are drop-in alternatives (same dimension) | API embeddings (cost, data egress) |
| NLI (verification) | `cross-encoder/nli-deberta-v3-small` (base optional) | Apache-2.0 | Deterministic, local entailment signal independent of the LLM | LLM-only verification (costly, less reproducible) |
| PII | Microsoft **Presidio** 2.2.366 + spaCy `en_core_web_md` (configurable to `lg`) | MIT | Includes Indian recognisers (Aadhaar, PAN, Voter ID, passport, GSTIN, vehicle registration); **disabled by default, so we enable them** | — |
| Injection classifier | `protectai/deberta-v3-base-prompt-injection-v2` (default, ungated) **or** `meta-llama/Llama-Prompt-Guard-2-22M` (faster, gated) | Apache-2.0 / Llama 4 Community | Local, no quota. The ProtectAI project is archived (weights still usable); Prompt Guard needs a Hugging Face login + licence acceptance (your decision, §28) | Groq-hosted Prompt Guard (preview; daily request cap too low for per-chunk scanning) |
| Guardrails framework | **NeMo Guardrails 0.25** (IORails engine, no Colang needed) | Apache-2.0 | Required. Input/output/tool rails, Presidio integration, YARA injection detection, LLM self-check via our gateway. It no longer pulls LangChain. **Its perplexity jailbreak heuristic (needs `gpt2-large`) is skipped on this hardware** | Guardrails AI |
| Secret filtering | `detect-secrets` 1.5 plugins + custom regexes | Apache-2.0 | In-process scanning of inputs/outputs/logs. Slow-moving project, so regexes are kept in our repo too | — |
| Evaluation | **DeepEval 4.3** (custom `DeepEvalBaseLLM` → gateway; telemetry opted out) + textstat | Apache-2.0 / MIT | Required. GEval rubric metrics + our deterministic metrics wrapped as custom DeepEval metrics. No Confident AI cloud | Ragas |
| Tracing | **Langfuse v4** self-hosted + Python SDK v5 | MIT (core) | Required. Per-run traces, generations, scores. Optional profile because of its resource needs (§11) | Arize Phoenix (lighter; ELv2) |
| Metrics | Prometheus 3.17 + Grafana 13.4 + `prometheus-client` | Apache-2.0 / AGPL-3.0 (unmodified) | Standard metrics stack. The gateway already exposes `/metrics` | CloudWatch (later) |
| Logging | structlog 26 (JSON) with redaction processor | MIT/Apache | Structured logs with `trace_id`/`run_id` on every line | loguru |
| Security testing | **PyRIT 1.2.1** | MIT | Required. `CrescendoAttack`, `SkeletonKeyAttack`, `RedTeamingAttack`, `PromptSendingAttack`, `XPIAWorkflow`; `OpenAIChatTarget` / `HTTPTarget`; SQLite memory | garak (complementary, later) |
| Auth | PyJWT 2.15 + pwdlib (argon2) | MIT | Simple, standard, auditable | fastapi-users (maintenance mode) |
| SSE | sse-starlette 3.8 | BSD-3 | Proper SSE with ping/keep-alive | native StreamingResponse |
| HTTP client | httpx 0.29 (+ custom SSRF-safe transport) | BSD-3 | Async, timeouts, transport hooks | aiohttp |
| Export | WeasyPrint 70 (needs Pango in the image), python-docx 1.2, markdown-it-py | BSD / MIT | Pure-Python pipeline from one HTML/Markdown source | Pandoc (GPL, large) |
| Testing | pytest, pytest-asyncio, respx, Hypothesis (selected), Playwright (e2e) | MIT/BSD/Apache | — | — |
| Quality | ruff (lint + format), mypy (strict on `app/`), pre-commit | MIT | Requirement + fast feedback | pyright |

### 7.3 Frontend stack

| Choice (version Dec 2026) | Why |
|---|---|
| React 19.3 + TypeScript 5 + **Vite 8.4** | Requirement; fast dev server |
| **Tailwind CSS 4.3** (`@tailwindcss/vite`, CSS-first config, no `tailwind.config.js`) | Requirement; dark/light via CSS variables |
| shadcn/ui (CLI 4.x, Tailwind v4 + React 19 compatible) | Accessible, copy-in components, no runtime lock-in |
| TanStack Query 5 | Server-state caching, retries, polling fallbacks |
| React Router 8.5 | Routing with role-guarded layouts (needs Node ≥ 22.22, which you have) |
| Recharts 3 | Admin charts |
| zod | Runtime validation of API payloads; types generated from the OpenAPI spec (`openapi-typescript`) |
| Vitest + Testing Library + Playwright | Unit/component/e2e tests |

---

## 8. Free Alternatives for Every Paid Service

| Paid service (diagram / common) | Free or open-source replacement used | Notes |
|---|---|---|
| OpenAI GPT-4o | Groq free tier (gpt-oss-120b/20b) → Ollama local | Free tier limits are per model per day; see §15 |
| AWS Bedrock Guardrails | NeMo Guardrails + Presidio + local classifiers + gpt-oss-safeguard (Groq) / llama-guard3:1b (Ollama) | Adapter interface keeps Bedrock `ApplyGuardrail` pluggable later |
| LangSmith | Langfuse self-hosted | If your laptop can't host it, Langfuse Cloud's free Hobby tier is a fallback (data leaves the machine, so it is opt-in) |
| AWS ElastiCache | Valkey container | — |
| AWS RDS PostgreSQL | Postgres + pgvector container | — |
| ECS Fargate / ALB | Docker Compose (+ optional Caddy reverse proxy) | — |
| ECR | Local images; GHCR (free for public repos) | — |
| Secrets Manager | `.env` (git-ignored) + Docker Compose secrets for prod-like runs | Never committed; secret scanning in CI and pre-commit |
| CloudWatch Logs/Metrics | structlog JSON → Docker logs; Prometheus + Grafana | — |
| EventBridge schedule | `make security-eval` + optional user cron/systemd timer | — |
| S3 (report files) | Local volume `exports/` | MinIO already exists in the observability profile if S3 semantics are wanted |
| Paid search APIs (Bing, SerpAPI, Tavily, Brave) | SearXNG + arXiv/OpenAlex/Semantic Scholar/Crossref | Paid providers stay optional plug-ins |
| Pinecone / managed vector DB | pgvector | — |
| OpenAI / Cohere embeddings | sentence-transformers (local) | — |
| Confident AI (DeepEval cloud) | Local DeepEval + Postgres + Langfuse scores | Telemetry opt-out set |
| Azure OpenAI / Azure Blob (PyRIT examples) | `OpenAIChatTarget` → gateway (Ollama variant); local fixture web server for XPIA | — |
| Sentry | structlog + Langfuse + Grafana alerts | — |
| Terraform Cloud | Local Terraform files (plan only, never applied) | — |
| GitHub Actions (private-repo minutes are limited) | Public repo = unlimited minutes; or keep heavy jobs manual | Decision in §28 |

---

## 9. Required API Keys and Where to Obtain Them

| Credential | Required? | Where to get it | Notes |
|---|---|---|---|
| **Groq API key** | **Yes** | https://console.groq.com/keys | Free tier. Check your real limits at https://console.groq.com/settings/limits (limits are per organisation, so extra keys don't add quota). |
| OpenAlex API key | Recommended (free) | https://developers.openalex.org/guides/authentication | Raises the free daily budget from $0.10 to $1/day per network. |
| Semantic Scholar API key | Optional (free) | https://www.semanticscholar.org/product/api (request form) | Without a key you share a public pool; with a key you get a dedicated 1 req/s. |
| Crossref | No key | — | Polite pool needs a contact `mailto` address in requests (your choice of address, §28). |
| arXiv | No key | — | Max 1 request per 3 s. |
| Hugging Face token | Only if you choose Llama Prompt Guard 2 | https://huggingface.co/settings/tokens (read-only), then accept the licence on the model page | Gated model: asks for legal name, date of birth, organisation. |
| GitHub | For CI | https://github.com | Workflows use the built-in `GITHUB_TOKEN`; no personal token stored. |
| Langfuse project keys | If observability profile used | Generated **locally** in your self-hosted Langfuse UI → Project → API keys | Not an external account. |
| Future: OpenAI / Gemini / AWS | No (later) | platform.openai.com/api-keys · aistudio.google.com/apikey · AWS IAM Identity Center | Gateway config only; never in app code. |

**Secrets you generate yourself** (commands in §27): `JWT_SECRET`, `POSTGRES_PASSWORD`, `VALKEY_PASSWORD`,
gateway admin token, `LANGFUSE_SALT`, `LANGFUSE_ENCRYPTION_KEY`, `NEXTAUTH_SECRET`, MinIO and ClickHouse
passwords, Grafana admin password, initial admin user password.

---

## 10. Required Software & Installation Steps (Ubuntu 24.04, your machine)

**Already present:** Docker 29.1 + Compose 2.40, Python 3.12.3, uv 0.13.0, Node 22.23.1, npm 10.9, git 2.43, make, psql 16 client.

### 10.1 One-time preparation

1. **Free disk space (blocking).** You have 24 GB free; the full stack needs roughly 20–25 GB on top of normal use.
   Docker reports ~11.5 GB of unused build cache and ~12.9 GB of reclaimable images. Review first, then prune
   (this affects other projects' caches, so it's your call):
   ```bash
   docker system df -v
   ```
   ```bash
   docker builder prune
   ```
   Target: **≥ 45 GB free** before Phase 3.
2. **Update uv.**
   ```bash
   uv self update
   ```
3. **Install Ollama natively** (recommended on this laptop: no 3.5 GB image, direct CPU access). Read the official
   installer before running it, or use the manual tarball from https://docs.ollama.com:
   ```bash
   curl -fsSL https://ollama.com/install.sh -o /tmp/ollama-install.sh && less /tmp/ollama-install.sh
   ```
   ```bash
   sh /tmp/ollama-install.sh
   ```
   Configure it for container access and CPU limits (`sudo systemctl edit ollama`):
   ```ini
   [Service]
   Environment="OLLAMA_HOST=0.0.0.0:11434"
   Environment="OLLAMA_CONTEXT_LENGTH=8192"
   Environment="OLLAMA_NUM_PARALLEL=1"
   Environment="OLLAMA_MAX_LOADED_MODELS=1"
   Environment="OLLAMA_KEEP_ALIVE=10m"
   ```
   Then block the port from your LAN while allowing Docker networks (`ufw`), and pull models:
   ```bash
   ollama pull qwen3:4b && ollama pull llama-guard3:1b
   ```
   > Gotcha: Ollama's default context is **4 k tokens** on machines without a large GPU. Prompts longer than the
   > context are cut. `OLLAMA_CONTEXT_LENGTH=8192` plus the app's own prompt-size checks prevent silent truncation.
4. **Developer tools:**
   ```bash
   uv tool install pre-commit
   ```
   ```bash
   uv tool install ruff
   ```
   Optional: `jq`, `httpie`, a Mermaid preview extension in your editor.
5. **Accounts:** Groq (required), GitHub (CI), OpenAlex key (recommended), Semantic Scholar key (optional), Hugging Face (only for Prompt Guard).

### 10.2 What runs inside containers (no host install needed)

PostgreSQL + pgvector, Valkey, SearXNG, the gateway, ml-service (PyTorch CPU wheels from
`https://download.pytorch.org/whl/cpu`, spaCy model, Hugging Face models downloaded once by a one-shot `models-init` job into a named volume; ml-service itself runs offline), WeasyPrint's Pango
libraries, Langfuse, ClickHouse, MinIO, Prometheus, Grafana, PyRIT.

### 10.3 Day-to-day commands (planned Makefile targets)

| Command | Does |
|---|---|
| `make setup` | Copy `.env.example` → `.env`, generate local secrets, install pre-commit hooks, `uv sync`, `npm ci` |
| `make up` / `make down` | Start/stop the **core** profile |
| `make up-obs` | Core + observability |
| `make up-full` | Everything except the isolated security stack |
| `make migrate` | Alembic upgrade + LangGraph checkpointer setup |
| `make test` / `make lint` / `make typecheck` | Quality gates (same as CI) |
| `make eval-regression` | Run the golden-topic evaluation suite |
| `make security-eval` | Bring up `researchos-sec`, run PyRIT suite, import results, tear down |
| `make logs s=worker` | Tail a service |

---

## 11. Minimum & Recommended Hardware

### 11.1 Estimated footprint (planning figures; measured and updated in Phase 0 and Phase 5)

> **Measured, Phase 0 (2026-12-15), idle:** postgres 19 MiB, valkey 4 MiB, searxng 88 MiB, gateway 342 MiB RAM
> (≈ 0.45 GiB total). Images: pgvector 686 MB, Bifrost 503 MB, SearXNG 408 MB, Valkey 75 MB (≈ 1.7 GB).

| Service | RAM (idle → busy) | Image / data on disk |
|---|---|---|
| postgres | 150 → 400 MB | 0.5 GB + data |
| valkey | 20 → 100 MB | 50 MB |
| gateway (Bifrost) | 50 → 150 MB | ~100 MB |
| searxng | 150 → 250 MB | ~250 MB |
| ml-service (bge-small, NLI-small, injection classifier, spaCy md, NeMo) | 1.5 → 2.5 GB | ~2.5–3 GB incl. CPU torch + models |
| api | 150 → 250 MB | ~400 MB (no torch) |
| worker | 300 → 600 MB | ~700 MB (WeasyPrint, DeepEval) |
| frontend (dev server) | 300 → 500 MB | node_modules ~400 MB |
| **Core subtotal** | **~3–5 GB** | **~6–8 GB** |
| Ollama native, `qwen3:4b` loaded at 8 k context | +3.5 → 4.5 GB | 2.5 GB (+1.6 GB guard model) |
| Langfuse web + worker | 0.8 → 1.6 GB | ~1.5 GB |
| ClickHouse | 1 → 2+ GB | ~0.7 GB + data |
| MinIO, Prometheus, Grafana | 0.4 → 0.7 GB | ~0.8 GB |
| **Observability subtotal** | **~2.5–4.5 GB** | **~3–4 GB** |
| Security stack (own postgres/valkey/api/worker/gateway/ml-service + fixture-web + PyRIT; run it with the main stack stopped) | 3.5 → 5 GB | ~2–3 GB extra (PyRIT pulls transformers, datasets, scipy; ml-service image and model volume are reused) |

Langfuse's own documentation states a minimum of **4 cores, 16 GiB RAM and 100 GiB disk** for its Docker
Compose deployment. That figure is sized for sustained production use; a single-user dev instance runs lighter, but
expect pressure on your laptop.

### 11.2 Recommendations

| Tier | CPU | RAM | Free disk | GPU | What works |
|---|---|---|---|---|---|
| **Minimum** | 4 threads | 16 GB | 40 GB SSD | none | Core profile with Groq; Ollama 1–4 B models for slow fallback; observability started only when needed |
| **Your laptop** | i5-6200U, 2C/4T | 23 GB | 24 GB → **free to ≥ 45 GB** | none | Core ✅ · core + observability ⚠️ (stop unrelated containers first) · full + Ollama under load ❌ concurrently. Ollama fallback ≈ 3–8 tok/s, so a fully local Standard run could take 1–2 h |
| **Recommended** | 8 cores / 16 threads | 32 GB | 100 GB NVMe | NVIDIA 8–12 GB VRAM (optional) | Full profile comfortably; Ollama 7–9 B models at interactive speed on GPU |

**Practical guidance for your machine:** develop with the core profile; turn on observability for tracing sessions;
run the security stack with the observability profile off; keep `WORKER_CONCURRENCY=1`.

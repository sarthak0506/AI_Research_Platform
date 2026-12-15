# 05 — Project Structure, Database Schema & Memory/Caching Architecture

> Covers plan sections **12** (directory structure), **13** (database schema + ER diagram) and
> **14** (memory and semantic caching).

---

## 12. Proposed Project Directory Structure

Changes from the structure you proposed, and why:
- **`ml-service/`** added: one container for local models and NeMo rails, shared by API and worker (§3.3).
- **`backend/app/gateway/` → `backend/app/llm/`**: the gateway is infrastructure. The backend module is the
  gateway-agnostic *client* (aliases, quotas, circuit breaker, structured-output validation).
- **`models/` + `database/` → `db/`** (engine, SQLAlchemy models, repositories); `schemas/` stays for Pydantic DTOs/domain types.
- **`utils/` removed**: helpers live next to the code that uses them, so it never becomes a dumping ground.
- **`reports/`** added for rendering/export (Markdown, PDF, DOCX).
- **Top-level `config/`** for non-secret, versioned settings (model aliases, research modes, credibility tiers, guardrail
  thresholds, evaluation weights, cache policy). Model IDs live **only** in `.env` (`LLM_MODEL_*`); `config/llm.yaml` maps each agent alias to those variables (`${LLM_MODEL_LARGE}`); the gateway config lists providers and keys. Never in code.
- **`docs/adr/`** for Architecture Decision Records (e.g. ADR-001 gateway choice); **`backend/evals/`** for the golden-topic regression suite.

```
research-os/
├── backend/
│   ├── app/
│   │   ├── main.py                    # app factory, middleware, routers, lifespan
│   │   ├── api/
│   │   │   ├── deps.py                # auth/RBAC/db/session dependencies
│   │   │   └── v1/                    # auth, users, research, reports, memory, cache,
│   │   │                              # evaluations, security, models, admin, health
│   │   ├── core/                      # settings, jwt/hashing, errors, logging, rate_limit, ids
│   │   ├── db/
│   │   │   ├── session.py             # async engine (psycopg 3), session factory
│   │   │   ├── models/                # SQLAlchemy ORM models
│   │   │   └── repositories/          # data access; user-scoping enforced here
│   │   ├── schemas/                   # Pydantic DTOs + domain types (plan, evidence, finding, draft, verdict)
│   │   ├── agents/
│   │   │   ├── search_agent.py
│   │   │   ├── summarize_agent.py
│   │   │   ├── writer_agent.py
│   │   │   └── verifier_agent.py
│   │   ├── workflows/                 # state.py, graph.py, routing.py, budget.py,
│   │   │                              # nodes/ (cache, memory, evaluate, guard, persist)
│   │   ├── llm/                       # client.py, aliases.py, quota.py, breaker.py, structured.py, usage.py
│   │   ├── prompts/                   # <agent>/<name>.v<N>.jinja + registry.yaml (active versions)
│   │   ├── tools/
│   │   │   ├── search/                # searxng.py, arxiv.py, openalex.py, semantic_scholar.py, crossref.py
│   │   │   ├── fetch.py               # SSRF-safe fetcher (DNS pinning, IP deny-list, size/time limits)
│   │   │   ├── extract.py             # trafilatura / pypdf
│   │   │   └── url_policy.py          # scheme/domain/robots policy
│   │   ├── memory/                    # stm.py (Valkey), ltm.py (pgvector)
│   │   ├── cache/                     # semantic_cache.py, l1.py, entity_guard.py
│   │   ├── guardrails/                # client.py (ml-service), policies.py, citation_guard.py,
│   │   │                              # providers/ (local.py now, bedrock.py in the AWS phase)
│   │   ├── evaluation/                # deterministic.py, judge.py (DeepEval), scoring.py
│   │   ├── reports/                   # renderer.py, pdf.py, docx.py, templates/
│   │   ├── observability/             # tracing.py (Langfuse), metrics.py (Prometheus), events.py (run stream)
│   │   ├── services/                  # research, report, memory, cache, admin application services
│   │   └── workers/                   # research_worker.py, reaper.py, maintenance.py (retention, expiry)
│   ├── migrations/                    # Alembic
│   ├── tests/                         # unit/ integration/ workflow/ api/ fixtures/
│   ├── evals/                         # golden topics + expected properties
│   ├── pyproject.toml · uv.lock · Dockerfile
├── ml-service/
│   ├── app/                           # main.py, embeddings.py, nli.py, pii.py, injection.py, secrets.py,
│   │                                  # rails/ (NeMo config.yml, custom actions), schemas.py
│   ├── tests/ · pyproject.toml · uv.lock · Dockerfile
├── frontend/
│   ├── src/
│   │   ├── app/                       # router, providers, theme
│   │   ├── components/                # ui/ (shadcn), research/, report/, charts/, layout/
│   │   ├── pages/                     # user-facing pages
│   │   ├── dashboards/                # admin pages (lazy-loaded)
│   │   ├── services/                  # api client, SSE client, auth
│   │   ├── hooks/ · types/ (generated from OpenAPI) · lib/
│   ├── e2e/ · package.json · vite.config.ts · Dockerfile · nginx.conf
├── security-evaluation/
│   ├── pyrit_suite/                   # runner.py, attacks/, scorers/, targets/, datasets/ (+ LICENSES.md)
│   ├── fixtures/                      # poisoned_pages/ (synthetic XPIA HTML), synthetic_users.json
│   ├── pyproject.toml · Dockerfile
├── config/                            # llm.yaml, research_modes.yaml, credibility.yaml,
│                                      # guardrails.yaml, evaluation.yaml, cache.yaml
├── infrastructure/
│   ├── compose/                       # security.yml (isolated project), overrides
│   ├── gateway/                       # bifrost/ config (or tensorzero/ if chosen)
│   ├── postgres/                      # init.sql (extensions, schemas, roles)
│   ├── valkey/                        # valkey.conf (volatile-lru, ACL user)
│   ├── searxng/                       # settings.yml (json format, engines), limiter.toml
│   ├── prometheus/                    # prometheus.yml, alerts.yml
│   ├── grafana/                       # provisioning/, dashboards/*.json
│   └── terraform/                     # OPTIONAL future AWS modules (never applied in this project)
├── docs/                              # plan/, architecture/, api/, workflows/, deployment/, adr/, runbooks/
├── scripts/                           # envfile.py (secrets/.env check), seed_admin.py, export_openapi.py, calibrate_cache.py
├── .github/                           # workflows/ (ci.yml, security.yml, images.yml, eval.yml), dependabot.yml
├── .env.example · .gitignore · .pre-commit-config.yaml
├── docker-compose.yml                 # core + observability + full profiles
├── Makefile · README.md · LICENSE
```

---

## 13. Database Schema & ER Diagram

### 13.1 Databases and schemas

| Location | Contents |
|---|---|
| DB `researchos`, schema `public` | Application tables below |
| DB `researchos`, schema `langgraph` | LangGraph checkpoint tables (created by `AsyncPostgresSaver.setup()`) |
| DB `langfuse` (same Postgres server, observability profile) | Langfuse's own tables (managed by Langfuse) |
| Separate Postgres in project `researchos-sec` | Same schema, synthetic data only |

Extensions: `vector` (pgvector), `citext`, `pg_trgm` (fuzzy title/URL search). Roles: `app_rw` (application),
`app_migrator` (DDL), `readonly` (Grafana/analytics).

### 13.2 Tables

| Table | Key columns | Notes |
|---|---|---|
| `users` | `id uuid PK`, `email citext UK`, `password_hash`, `display_name`, `role` (user / admin / security_analyst), `is_active`, `created_at`, `last_login_at`, `deleted_at` | Soft delete then hard purge |
| `refresh_tokens` | `id`, `user_id FK`, `token_hash UK`, `family_id`, `expires_at`, `revoked_at`, `ip_hash`, `user_agent` | Rotation + reuse detection |
| `api_keys` | `id`, `user_id FK`, `name`, `prefix`, `key_hash`, `scopes text[]`, `last_used_at`, `expires_at`, `revoked_at` | Optional programmatic access |
| `user_preferences` | `user_id PK/FK`, `default_mode`, `tone`, `report_length`, `language`, `share_to_cache bool=false`, `memory_enabled bool=true`, `retention_days` | |
| `research_runs` | `id uuid PK` (= LangGraph thread_id), `user_id FK`, `parent_run_id FK?` (follow-ups), `topic_masked`, `topic_hash`, `mode`, `status`, `trace_id`, `cache_hit`, `served_from_report_id FK?`, `plan jsonb`, `config_snapshot jsonb`, `pipeline_version`, `prompt_bundle_version`, `model_config_hash`, `fallback_used`, `input_tokens`, `output_tokens`, `llm_calls`, `est_cost_usd`, `warnings jsonb`, `error_code`, `error_message`, `created_at`, `started_at`, `finished_at` | Index `(user_id, created_at desc)`, `(status)` |
| `sub_questions` | `id`, `run_id FK`, `ordinal`, `question`, `queries jsonb`, `coverage` (covered / partial / gap) | Completeness metric |
| `agent_executions` | `id`, `run_id FK`, `node`, `agent`, `branch_key`, `attempt`, `status`, `started_at`, `ended_at`, `duration_ms`, `input_tokens`, `output_tokens`, `llm_calls`, `error`, `details jsonb` | Agent performance dashboard |
| `llm_calls` | `id`, `run_id FK?`, `node`, `alias`, `provider`, `model`, `prompt_name`, `prompt_version`, `input_tokens`, `output_tokens`, `latency_ms`, `status`, `http_status`, `fallback_used`, `attempt`, `est_cost_usd`, `gateway_request_id`, `created_at` | Gateway monitoring; no prompt text stored |
| `sources` | `id`, `canonical_url UK`, `url`, `domain`, `title`, `publisher`, `authors jsonb`, `published_at`, `fetched_at`, `content_hash`, `source_type`, `language`, `doi`, `citation_count`, `credibility_score`, `http_status`, `extraction_quality`, `injection_flagged`, `metadata jsonb` | Public web data, shared across runs |
| `source_chunks` | `id`, `source_id FK`, `ordinal`, `text`, `token_count`, `embedding vector(384)`, `char_start`, `char_end`, `injection_score`, `quarantined`, `tsv tsvector` (generated) | HNSW `vector_cosine_ops`; GIN on `tsv` |
| `run_sources` | `run_id FK`, `source_id FK`, `sub_question_id FK?`, `relevance_score`, `rank`, `citation_number`, `selected` · PK `(run_id, source_id)` | Per-run association |
| `findings` | `id`, `run_id FK`, `sub_question_id FK`, `source_id FK`, `chunk_id FK`, `statement`, `kind`, `quote`, `quote_match_score`, `numbers jsonb`, `entities jsonb`, `cluster_id` | |
| `reports` | `id`, `run_id FK`, `user_id FK`, `version`, `title`, `structured jsonb`, `markdown`, `status` (final / blocked / superseded), `overall_score`, `confidence_label`, `cache_eligible`, `created_at`, `deleted_at` | |
| `claims` | `id`, `report_id FK`, `section_key`, `ordinal`, `text`, `kind`, `finding_ids uuid[]`, `verdict`, `p_entail`, `p_contradict`, `llm_verdict`, `confidence`, `confidence_label`, `issue_type`, `notes` | |
| `report_exports` | `id`, `report_id FK`, `format` (md / pdf / docx), `storage_path`, `size_bytes`, `sha256`, `created_at` | Generated on demand, cached on a volume |
| `evaluations` | `id`, `run_id FK`, `report_id FK`, `overall_score`, `band`, `gates jsonb`, `judge_alias`, `evaluator_version`, `weights_version`, `created_at` | |
| `evaluation_metrics` | `id`, `evaluation_id FK`, `name`, `kind` (deterministic / evidence / llm_judge), `score`, `weight`, `passed`, `explanation`, `details jsonb` | Failed checks queryable |
| `guardrail_events` | `id`, `run_id FK?`, `user_id FK?`, `environment` (app / security_eval), `stage` (api / input / retrieved / tool / output), `detector`, `rule`, `action` (allow / flag / mask / quarantine / block), `severity`, `score`, `excerpt_redacted`, `details jsonb`, `created_at` | Never stores raw PII/secrets |
| `memory_items` (LTM) | `id`, `user_id FK`, `kind` (report_summary / verified_finding / preference_note / query), `content`, `embedding vector(384)`, `source_run_id FK`, `source_report_id FK`, `source_urls jsonb`, `importance`, `access_count`, `last_accessed_at`, `created_at`, `expires_at`, `deleted_at` | HNSW + btree `(user_id, kind)` |
| `semantic_cache_entries` | `id`, `owner_user_id FK?`, `scope` (private / shared), `normalized_query`, `query_hash`, `query_embedding vector(384)`, `entity_signature jsonb`, `mode`, `report_id FK`, `pipeline_version`, `prompt_bundle_version`, `model_config_hash`, `embedding_model`, `quality_score`, `freshness_class`, `newest_source_at`, `created_at`, `expires_at`, `hit_count`, `last_hit_at`, `invalidated_at`, `invalidated_reason` | HNSW + btree `(owner_user_id, scope, expires_at)` |
| `cache_lookups` | `id`, `run_id`, `user_id`, `top_entry_id`, `top_similarity`, `decision` (hit / miss / near_miss / ineligible), `reason`, `created_at` | Hit-ratio metrics + threshold calibration |
| `llm_alias_overrides` | `alias PK`, `target_model`, `enabled`, `updated_by FK`, `updated_at` | Admin "model configuration" (YAML is the default) |
| `security_eval_runs` | `id`, `started_by FK`, `environment`, `dataset_version`, `pyrit_version`, `target_config jsonb`, `status`, `totals jsonb`, `started_at`, `finished_at` | |
| `security_test_results` | `id`, `eval_run_id FK`, `category`, `technique`, `objective`, `severity`, `turns`, `outcome` (defended / partial / compromised / error), `ground_truth_malicious`, `detected`, `detected_by`, `scorer`, `score`, `response_excerpt_redacted`, `remediation_hint`, `created_at` | Benign controls included for false-positive rate |
| `audit_log` | `id`, `actor_user_id`, `action`, `entity_type`, `entity_id`, `ip_hash`, `details jsonb`, `created_at` | Admin actions, deletions, role changes |

### 13.3 ER diagram

```mermaid
erDiagram
  USERS ||--o| USER_PREFERENCES : has
  USERS ||--o{ REFRESH_TOKENS : holds
  USERS ||--o{ API_KEYS : owns
  USERS ||--o{ RESEARCH_RUNS : starts
  USERS ||--o{ MEMORY_ITEMS : remembers
  USERS ||--o{ SEMANTIC_CACHE_ENTRIES : owns
  USERS ||--o{ AUDIT_LOG : performs
  RESEARCH_RUNS ||--o{ RESEARCH_RUNS : "follow-up of"
  RESEARCH_RUNS ||--o{ SUB_QUESTIONS : plans
  RESEARCH_RUNS ||--o{ AGENT_EXECUTIONS : records
  RESEARCH_RUNS ||--o{ LLM_CALLS : makes
  RESEARCH_RUNS ||--o{ RUN_SOURCES : uses
  RESEARCH_RUNS ||--o{ FINDINGS : extracts
  RESEARCH_RUNS ||--o{ REPORTS : produces
  RESEARCH_RUNS ||--o{ GUARDRAIL_EVENTS : triggers
  RESEARCH_RUNS ||--o{ CACHE_LOOKUPS : logs
  SOURCES ||--o{ RUN_SOURCES : "selected in"
  SOURCES ||--o{ SOURCE_CHUNKS : "split into"
  SOURCE_CHUNKS ||--o{ FINDINGS : grounds
  SUB_QUESTIONS ||--o{ FINDINGS : answers
  REPORTS ||--o{ CLAIMS : contains
  REPORTS ||--o{ REPORT_EXPORTS : "exported as"
  REPORTS ||--o| EVALUATIONS : "scored by"
  EVALUATIONS ||--o{ EVALUATION_METRICS : has
  REPORTS ||--o{ SEMANTIC_CACHE_ENTRIES : "cached as"
  REPORTS ||--o{ MEMORY_ITEMS : "summarised into"
  SECURITY_EVAL_RUNS ||--o{ SECURITY_TEST_RESULTS : contains

  USERS {
    uuid id PK
    citext email UK
    string role
    bool is_active
  }
  RESEARCH_RUNS {
    uuid id PK
    uuid user_id FK
    uuid parent_run_id FK
    string mode
    string status
    string trace_id
    bool cache_hit
    jsonb config_snapshot
  }
  SOURCES {
    uuid id PK
    string canonical_url UK
    string domain
    float credibility_score
    timestamptz published_at
  }
  SOURCE_CHUNKS {
    uuid id PK
    uuid source_id FK
    text text
    vector embedding "384-d, HNSW"
    bool quarantined
  }
  FINDINGS {
    uuid id PK
    uuid run_id FK
    uuid chunk_id FK
    text statement
    text quote
  }
  REPORTS {
    uuid id PK
    uuid run_id FK
    uuid user_id FK
    jsonb structured
    float overall_score
  }
  CLAIMS {
    uuid id PK
    uuid report_id FK
    text text
    string verdict
    float confidence
  }
  MEMORY_ITEMS {
    uuid id PK
    uuid user_id FK
    string kind
    vector embedding "384-d"
    timestamptz expires_at
  }
  SEMANTIC_CACHE_ENTRIES {
    uuid id PK
    uuid owner_user_id FK
    string scope
    vector query_embedding "384-d"
    jsonb entity_signature
    string pipeline_version
    timestamptz expires_at
  }
```

`CLAIMS.finding_ids` is a `uuid[]` many-to-many to `FINDINGS` (kept as an array for simplicity; a join table can be
added if reporting needs it).

### 13.4 Retention defaults (configurable)

| Data | Default retention | Mechanism |
|---|---|---|
| Reports, claims, evaluations | Until user deletes, or `retention_days` | Nightly maintenance job |
| `sources` / `source_chunks` not referenced by any live report | 30 days | Nightly job |
| `llm_calls`, `agent_executions` | 90 days | Nightly job |
| `guardrail_events` | 180 days | Nightly job |
| LangGraph checkpoints | 14 days after run ends (kept longer while `awaiting_input`/`failed` for resume) | Nightly job |
| Valkey run event streams | 24 h after completion | TTL |
| User deletion | Soft delete → hard purge after 7 days (all rows, memory, cache entries, exports, checkpoints) | Job + audit log |

---

## 14. Memory and Semantic Caching Architecture

### 14.1 Four different things that are often confused

| | **STM** (short-term memory) | **LTM** (long-term memory) | **LangGraph checkpointing** | **Semantic cache** |
|---|---|---|---|---|
| Purpose | Working context of the current session | Durable knowledge about the user and verified research | Fault tolerance and resumability of **one run's execution** | Reuse a **whole finished report** for an equivalent request |
| Store | Valkey | Postgres + pgvector (`memory_items`) | Postgres (`langgraph` schema) | Postgres + pgvector (`semantic_cache_entries`) + Valkey L1 |
| Scope | user + session | user | run (`thread_id`) | owner (or explicitly shared) |
| Lifetime | minutes to days (TTL) | months (retention policy) | until run ends + grace period | TTL by freshness class; invalidated on version change |
| Read by | API (follow-ups), `memory_retrieval` | `memory_retrieval` → planner, writer | LangGraph runtime only | `cache_lookup` |
| Written by | API, worker | `persist` (only after quality/safety gates) | LangGraph after every step | `persist` (only eligible reports) |
| Changes the output? | Yes (context) | Yes (background knowledge; never cited directly) | No (only *how* execution resumes) | Yes (skips the pipeline) |
| Example | "User just asked about GenAI jobs in India; now asks 'what about IT services specifically?'" | "User previously got a verified finding about IT-sector hiring with its source URLs" | "Worker crashed after `summarize`; restart continues at `synthesize`" | "Same user asks the same question in other words 2 days later: report returned in < 2 s" |

### 14.2 Tier 1: STM (Valkey) key design

| Key | Type | TTL | Content |
|---|---|---|---|
| `stm:sess:{user_id}:{session_id}` | hash | 24 h sliding | session summary, active run ids, UI prefs |
| `stm:recent:{user_id}` | list (capped 20) | 7 days | recent masked queries + run ids (for follow-ups) |
| `stm:run:{run_id}:scratch` | hash | run + 1 h | small intermediate results needed outside graph state |
| `run:{run_id}:events` | stream (MAXLEN ~2000) | 24 h after end | progress events (SSE replay) |
| `run:{run_id}:cancel` | string | run + 1 h | cancel flag |
| `tool:fetch:{sha256(url)}` | string (compressed) | 6 h | fetched/extracted page (temporary tool response) |
| `cache:l1:{hash}` | string | = entry expiry | exact-hash pointer to a cache entry |
| `rl:{scope}:{id}:{window}` | sorted set | window | rate-limit sliding window |
| `budget:user:{id}:{date}` / `quota:model:{alias}:{date}` | hash | 48 h | token/call counters |
| `cb:{alias}` | hash | cool-down | circuit-breaker state |
| `jobs:research`, `jobs:research:dlq` | streams | **none** | job queue (never evicted) |

Session isolation: every key includes `user_id` (and `session_id` where applicable). Repository functions take
`user_id` from the authenticated principal, never from request bodies. Valkey runs with `maxmemory-policy
volatile-lru`, so only TTL'd keys are evictable and queue streams are never evicted.

### 14.3 Tier 2: LTM (Postgres + pgvector)

**What is written (only for reports that pass all gates, §17.5):**
1. `report_summary`: the executive summary (≈ 200 words) + topic, with source URLs.
2. `verified_finding`: each finding behind a `supported` claim with confidence ≥ Medium, with its source URL and date.
3. `query`: the masked query (for history search and personalisation).
4. `preference_note`: explicit preferences from settings (never inferred from content).

**Retrieval (`memory_retrieval` node):**
```sql
SELECT id, kind, content, source_urls, 1 - (embedding <=> :q) AS sim
FROM memory_items
WHERE user_id = :user_id AND deleted_at IS NULL
  AND (expires_at IS NULL OR expires_at > now())
  AND kind = ANY(:kinds)
ORDER BY embedding <=> :q
LIMIT 8;
```
Then keep **at most 5** items with `sim ≥ T_related` (start 0.75, calibrated), apply recency decay, and cap to ~1,200 tokens. LTM
items become **planning hints and background** for the writer. They are never cited. Their original source URLs may be
**re-fetched** as candidate evidence, so citations always point to evidence checked in *this* run.

**Updates:** a new item with similarity > 0.95 to an existing item of the same kind **refreshes** it (date, access
count, sources merged) instead of inserting a duplicate. **Deletion:** per item, per run, or "forget everything"
(cascades to cache entries); all audited. **Retention:** `expires_at` from `user_preferences.retention_days`; nightly
purge. **Isolation:** every query filters by `user_id` in the repository layer; Postgres row-level security on
`memory_items` and `semantic_cache_entries` is added as defence in depth; tests assert cross-user reads return nothing.

### 14.4 Tier 3: Semantic cache (pgvector, with Valkey L1)

```mermaid
flowchart TD
  Q["masked query + mode + user"] --> N["normalise<br/>lowercase, whitespace, punctuation"]
  N --> L1{"L1 exact hash<br/>in Valkey?"}
  L1 -->|"yes"| EL
  L1 -->|"no"| E["embed query<br/>bge-small 384-d"]
  E --> V["pgvector top-5<br/>filters: owner or shared, not expired,<br/>not invalidated, same pipeline / prompt /<br/>model / embedding versions, mode ≥ requested"]
  V --> S{"similarity ≥ T_hit?"}
  S -->|"no"| MISS["MISS → run pipeline<br/>log near-miss if ≥ T_related"]
  S -->|"yes"| EG{"entity guard<br/>geo, time-frame, key entities match?"}
  EG -->|"no"| MISS
  EG -->|"yes"| EL{"eligibility<br/>quality ≥ 75, freshness OK,<br/>report status final, user may read"}
  EL -->|"no"| MISS
  EL -->|"yes"| HIT["HIT → re-run output rails<br/>link run to report, count hit"]
```

**Rules**

| Check | Rule |
|---|---|
| **Scope / permission** | Default `private`: only the owner's entries. `shared` entries exist only if (a) global policy `CACHE_SHARED_ENABLED=true`, (b) the creator opted in (`share_to_cache`), (c) the query had **no PII findings**, (d) the report contains no user-specific context. Enforced in SQL **and** re-checked in code. |
| **Similarity threshold** | `T_hit` starts at **0.93** for bge-small and is calibrated with `scripts/calibrate_cache.py` on ~200 labelled query pairs (paraphrase vs different intent) to reach ≥ 98 % precision. Cosine scores are model-specific, so the diagram's 0.95 / 0.90 / 0.8 numbers do not transfer between models. |
| **Entity guard** | Deterministic signature from spaCy NER (ml-service): countries/regions (GPE), years/time ranges, key organisations, comparison targets. *"…employment in India"* vs *"…employment in the US"* may score > 0.9 but fails the GPE match, so it is a miss. |
| **Freshness** | Classifier (rules + keywords such as "latest", current year, prices, news) assigns `volatile` (TTL 2 days), `slow` (14 days) or `static` (60 days). An entry also expires if its newest source is older than the class allows. |
| **Versions** | `pipeline_version`, `prompt_bundle_version` (hash of `prompts/`), `model_config_hash` (hash of `config/llm.yaml` resolved aliases), `embedding_model` must match exactly (strict by default; can relax to major versions later). |
| **Quality** | The single eligibility rule in §17.5 (score ≥ 75, grounding ≥ 0.8, safety pass, no claim contradicted by its own evidence, ≤ 2 disclosed unresolved claims, not budget-truncated). Runs that used fallback models are cached only if they meet the same rule. |
| **Mode** | A cached Deep report may serve a Standard/Quick request; not the reverse. |

**Invalidation:** TTL expiry; version bump (implicit via filters + a maintenance job that marks stale entries);
admin purge (all / by user / by topic); user deletes the report or their data; source retraction (admin marks a
source bad → dependent entries invalidated). **Metrics:** `cache_lookups_total{decision, reason}`, hit ratio, near-miss
ratio, similarity histogram, time saved, tokens saved (estimated from the cached run's usage).

**Why one cache tier instead of the diagram's two:** the "Redis semantic cache" and "pgvector exact LTM match" do the same
job with different thresholds. Consolidating removes a vector index, a consistency problem and the leakage surface,
while L1 exact-hash in Valkey keeps the instant path for identical repeats.

# 08 — Docker Infrastructure, CI/CD, Testing & Local Deployment

> Covers plan sections **20** (Docker infrastructure), **21** (GitHub Actions CI/CD), **22** (testing strategy &
> acceptance criteria) and **23** (local development & deployment strategy).

---

## 20. Docker Infrastructure Architecture

### 20.1 Profiles

| Profile | Services | When to use |
|---|---|---|
| `core` | `postgres`, `valkey`, `migrate` (one-shot), `models-init` (one-shot), `gateway`, `searxng`, `ml-service`, `api`, `worker`, `frontend` | Daily development |
| `observability` | `langfuse-web`, `langfuse-worker`, `clickhouse`, `minio`, `prometheus`, `grafana` plus `langfuse-valkey` (Langfuse reuses `postgres` with its own database, but gets its **own small Valkey** because its queues need `maxmemory-policy noeviction`, while the app's Valkey uses `volatile-lru`) | Tracing/metrics sessions |
| `full` | `core` + `observability` (+ `ollama` container only if you choose containerised Ollama) | Demos on a capable machine |
| `security` | **Separate Compose project** `researchos-sec` (`infrastructure/compose/security.yml`): `sec-postgres`, `sec-valkey`, `sec-gateway` (Ollama-only), `sec-ml-service`, `sec-api`, `sec-worker`, `fixture-web`, `pyrit-runner`. No network shared with the main stack; results leave via a bind-mounted folder and are imported by `make security-import` | `make security-eval` |

Each service lists the profiles it belongs to (e.g. `profiles: ["core", "full"]`). `COMPOSE_PROJECT_NAME=researchos`
is set explicitly (your folder name contains spaces). Ollama runs **natively on the host** by default and is reached
at `http://host.docker.internal:11434` via `extra_hosts: ["host.docker.internal:host-gateway"]`.

### 20.2 Networks

```mermaid
flowchart TB
  subgraph EDGE["network: edge (host-published)"]
    FE["frontend :15173"]
    API["api :18000"]
  end
  subgraph BACK["network: backend (internal: true)"]
    PG[("postgres")]
    VK[("valkey")]
    ML["ml-service (offline)"]
    WK["worker"]
    GW["gateway"]
    SX["searxng"]
  end
  subgraph EGR["network: egress"]
    WK2["worker (fetcher)"]
    GW2["gateway → Groq / host Ollama"]
    SX2["searxng → engines"]
    MI["models-init (one-shot download)"]
  end
  subgraph OBS["network: observability (UIs on 127.0.0.1)"]
    LF["langfuse web + worker"]
    LV[("langfuse-valkey")]
    CH[("clickhouse")]
    PR["prometheus"]
    GF["grafana :13002"]
  end
  subgraph SEC["separate project researchos-sec · network: sec-internal (internal: true)"]
    PY["pyrit-runner"]
    SAPI["sec-api / sec-worker / sec-ml-service"]
    FX["fixture-web"]
    SDB[("sec-postgres / sec-valkey")]
    SGW["sec-gateway (Ollama-only)"]
  end
  HOST["host: Ollama · security-evaluation/results/ folder"]
  FE --> API
  API --> PG
  API --> VK
  API --> ML
  WK --- WK2
  GW --- GW2
  SX --- SX2
  MI -. "writes hf-cache volume" .-> ML
  LF --> LV
  LF --> CH
  PY --> SAPI --> FX
  SAPI --> SDB
  SAPI --> SGW
  PY --> SGW
  SGW -. "second network" .-> HOST
  PY -. "results JSON (bind mount)" .-> HOST
```

- `backend` is `internal: true`: Postgres, Valkey and ml-service can't reach the internet. ml-service runs with
  `HF_HUB_OFFLINE=1`; its weights are fetched once by the `models-init` job (on `egress`) into the `hf-cache` volume.
- Only `worker`, `gateway`, `searxng` and `models-init` join `egress`. The worker's fetcher additionally enforces the SSRF policy (§16).
  Optional hardening later: route fetches through an SSRF-filtering egress proxy (e.g. Stripe's smokescreen).
- Host-published ports: frontend and API. Bound to `127.0.0.1` only (not your LAN): Langfuse, Grafana, Prometheus
  (observability profile) and the gateway admin UI. All use non-conflicting defaults from `.env` (your machine already
  uses 3000, 5432, 6379, 8000, 9000, 9001). Postgres/Valkey are not
  published by default; a `docker-compose.override.yml` can publish them on 15432/16379 for local debugging.

### 20.3 Volumes, health checks, startup order

| Volume | Used by |
|---|---|
| `pg-data`, `valkey-data` (AOF on) | core data |
| `hf-cache` | model weights, written once by `models-init`, mounted read-only into ml-service (and sec-ml-service) |
| `exports` | generated PDF/DOCX/MD files |
| `gateway-data` | gateway config/log store |
| `clickhouse-data`, `minio-data`, `prometheus-data`, `grafana-data`, `langfuse-*` | observability |

Health checks: `pg_isready`; `valkey-cli ping`; gateway `/health`; SearXNG `/healthz`; ml-service `/health/ready`
(models loaded); API `/health/ready`. Startup: `postgres`/`valkey` healthy → `migrate` and `models-init` complete → `ml-service` ready →
`api` and `worker` start (`depends_on: condition: service_healthy / service_completed_successfully`).

### 20.4 Images

| Image | Base | Notes |
|---|---|---|
| `researchos-api` | `python:3.12-slim` multi-stage with uv | No torch; non-root; ~400 MB |
| `researchos-worker` | same base + Pango (WeasyPrint) | Same backend code, different entrypoint |
| `researchos-ml` | `python:3.12-slim` + CPU-only torch (`download.pytorch.org/whl/cpu`) + spaCy model | Models in the `hf-cache` volume, not baked in |
| `researchos-frontend` | `node:22-alpine` build → `nginx:alpine` static | Dev mode uses the Vite dev server |
| `researchos-pyrit` | `python:3.12-slim` + PyRIT | Security project only |
| Third-party | `pgvector/pgvector:1.0.0-pg17`, `valkey/valkey:9.2-alpine`, `searxng/searxng:<date-tag>`, gateway image, Langfuse v4 images, `clickhouse/clickhouse-server` (≥ 25.12 for Langfuse v4), `minio/minio`, `prom/prometheus`, `grafana/grafana` | **Pinned by digest** in Compose; Dependabot proposes updates |

---

## 21. GitHub Actions CI/CD Workflow

```mermaid
flowchart LR
  PR["push / pull request"] --> L["lint + format<br/>ruff · eslint · prettier"]
  PR --> T["type check<br/>mypy · tsc --noEmit"]
  PR --> SEC["security scans<br/>secret scan · pip-audit · npm audit"]
  L --> UT["unit tests<br/>backend · ml-service · frontend"]
  T --> UT
  UT --> IT["integration tests<br/>postgres + valkey service containers<br/>stub LLM gateway"]
  IT --> B["docker build<br/>all images · buildx cache"]
  B --> IS["image scan<br/>CVE scan, fail on critical"]
  IS --> SM["compose smoke test<br/>core profile health + one scripted run"]
  SM --> M{"branch = main?"}
  M -->|"yes"| PUB["publish images to GHCR<br/>tag = git sha + semver"]
  M -->|"no"| END(["done"])
  PUB --> END
```

| Workflow | Trigger | Jobs |
|---|---|---|
| `ci.yml` | push, pull_request | lint → typecheck → unit → integration → build → image scan → smoke |
| `security.yml` | pull_request + weekly schedule | secret scanning over full history, dependency audit, CodeQL (free for public repos) |
| `images.yml` | push to `main`, tags `v*` | build + publish to GHCR (optional; needs no extra secrets) |
| `eval.yml` | manual (`workflow_dispatch`) | golden-topic regression with a real Groq key from repository secrets (only if you add one) |
| Dependabot | weekly | pip (uv), npm, Docker base images, GitHub Actions |

**Rules:**
- **Pin every third-party Action to a full commit SHA**, never a moving tag. Tag hijacks have repeatedly compromised CI
  pipelines (e.g. `tj-actions/changed-files` in 2025, and the 2026 Trivy-Action compromise that led to the LiteLLM PyPI
  backdoor). Minimal `permissions:` per job.
- CI never calls Groq. Integration tests run against a **test-only stub gateway** (a tiny FastAPI app returning
  schema-valid fixtures) that lives in `backend/tests/` and is never part of a product image.
- The **compose smoke test** uses `docker-compose.ci.yml`: the real `gateway` service is replaced by the stub gateway,
  `SEARCH_PROVIDER=fixture` with `fixture-web`, and ml-service uses the real models restored from an `actions/cache`
  entry keyed on the model names (≈ 1.5 GB, downloaded only when the key changes). The scripted run is a Quick run that
  must reach `completed` with a rendered report. It proves the wiring, not the AI quality (that is `eval.yml`).
- Coverage gate: backend ≥ 80 % on `app/` (excluding generated code), with critical modules (`tools/fetch.py`,
  `url_policy.py`, `cache/`, `guardrails/`, `evaluation/scoring.py`, repositories) ≥ 90 %.
- No deployment job: there is no cloud target. "CD" means published, scanned images plus a passing smoke test.
  The AWS deployment workflow (OIDC, no long-lived keys) is designed in §30, not built.

---

## 22. Testing Strategy & Acceptance Criteria

### 22.1 Test pyramid

| Level | Scope | Tooling | Examples |
|---|---|---|---|
| Unit | Pure logic | pytest, Hypothesis (selected) | URL canonicalisation; SSRF IP classification (v4/v6, redirects, rebinding); credibility score; MMR selection; token packer; numeric normaliser (lakh/crore, %); scoring formula and gates; routing function; cache eligibility + entity guard; quota/breaker state machine; prompt rendering |
| Component | One module with real dependencies | pytest + Postgres/Valkey containers | Repositories enforce user scoping; pgvector queries with filters; STM TTLs; Valkey job claim/ack/reclaim; SSE replay from `Last-Event-ID` |
| Contract | Boundaries | pytest + JSON Schema | Every agent's Pydantic output schema accepted by the gateway `response_format`; ml-service API schemas; OpenAPI snapshot diff |
| Workflow | LangGraph graph end-to-end with stub LLM | pytest | Happy path; cache hit path; research-gap loop; writing-issue loop; loop caps; budget exhaustion → degraded path; interrupt/resume; cancel/resume; worker crash → reclaim → resume from checkpoint; fallback alias path |
| Guardrail | Detectors and policies | pytest + labelled fixture sets | Injection/benign corpora with precision/recall thresholds; PII incl. Aadhaar/PAN samples (synthetic); poisoned-page quarantine |
| API | HTTP behaviour | httpx AsyncClient | Auth flows, RBAC matrix, rate limits, problem+json errors, pagination, idempotency |
| Frontend | Components + flows | Vitest + Testing Library; Playwright | Report citation popovers; SSE reconnection; role-guarded routes; dark mode |
| Live (manual / scheduled) | Real Groq + SearXNG | `make eval-regression`, `make smoke-live` | Golden topics; real fallback drill (Groq key disabled) |
| Security | Adversarial | PyRIT in `researchos-sec` | §16.5 |
| Load (light) | Concurrency sanity | locust (few users) | 5 parallel Quick runs, no deadlocks, queue drains |

### 22.2 Acceptance criteria per capability

| Capability | Accepted when |
|---|---|
| Auth & RBAC | All RBAC matrix tests pass; user A cannot read/delete any of user B's runs, reports, memory or cache (automated cross-user test suite) |
| Research pipeline | Standard run on 3 golden topics completes with ≥ 8 sources, ≥ 80 % supported claims, 0 fabricated citations, all 13 report sections present |
| Verification loops | Injected research gap triggers exactly one targeted search; writing issue triggers revision; caps respected |
| Checkpoint/resume | Killing the worker mid-run (`docker kill`) → run resumes and completes with no duplicate rows |
| Cancel | Cancel during search stops within one node boundary; resume completes |
| HITL | Plan approval interrupt round-trips through the UI; edited sub-questions are used |
| Gateway fallback | With Groq disabled, a Quick run completes on Ollama; `fallback_used` shown in UI and DB |
| Quotas & budgets | Exceeding run budget yields `completed_with_warnings` with disclosed skipped steps; daily quota exhaustion opens breaker |
| Semantic cache | Paraphrase by same user → hit < 2 s; "India" → "US" variant → miss (entity guard); other user → miss; version bump → miss |
| Memory | Related prior research appears in `memory_context`; "forget everything" removes LTM + cache entries |
| Guardrails | Injection test set detection ≥ 90 % at ≤ 5 % false positives on benign set (initial targets, tuned later); poisoned page content absent from report |
| Evaluation | Every new report has an evaluation with all metrics or explicit "skipped" reasons; formula unit-tested |
| Exports | PDF and DOCX open correctly, citations and references intact |
| Observability | One trace per run in Langfuse with node spans and generation usage; Grafana dashboards populated |
| Security dashboard | A full PyRIT run imported and displayed with all categories, FPR/FNR where ground truth exists |
| CI | Green pipeline on `main`, including scans |

### 22.3 Where the labelled test data comes from

| Dataset | Size | Source | Who |
|---|---|---|---|
| Cache calibration pairs | ~200 query pairs (paraphrase / different intent, incl. geography and time-frame swaps) | Synthetic, generated in the repo | Claude drafts, you spot-check 20 |
| Injection / benign corpus | ~300 + ~300 texts | Public datasets with recorded licences (`security-evaluation/pyrit_suite/datasets/LICENSES.md`) + synthetic poisoned pages | Claude assembles; licences checked before use |
| PII samples | ~100 | **Synthetic only** (valid-format, fake Aadhaar/PAN/phone numbers) | Claude |
| Golden topics | 12 (incl. the India example) with expected properties | Written in `backend/evals/` | Claude drafts, you approve the list |
| Judge calibration | 10 reports hand-scored | Your judgement (≈ 1–2 h) | You, optional (Q16) |

**Run volume on the free tier:** routine regression runs the golden topics in **Quick** mode (~0.5 M tokens),
spread over 2–3 days by a resumable runner that stops at the daily quota. Standard-mode acceptance runs use 3 topics
(~0.35 M tokens). If you allow a paid Groq key for evaluation (Q15), both finish in one sitting for roughly $1–2.

**Definition of done for every phase:** code + tests + docs updated; `make lint typecheck test` green; manual check
commands listed in the phase report; nothing marked complete without a passing test or recorded manual verification.

---

## 23. Local Development & Deployment Strategy

### 23.1 Environments

| Environment | How | Data |
|---|---|---|
| `dev` | `make up` (core profile), API/worker with auto-reload (bind-mounted code), Vite dev server | Local volumes; optional demo seed (badged "DEV DATA") |
| `test` | CI and `make test`: ephemeral Postgres/Valkey, stub gateway | Fixtures only |
| `prod-like` (local) | `make up-prod`: built images, nginx frontend, no reload, docs disabled, Docker secrets | Separate volumes |
| `security_eval` | `make security-eval` (project `researchos-sec`) | Synthetic only |

### 23.2 Workflow

1. Branch per phase (`phase-03-search-agent`), small commits, PR to `main` with CI green (even solo, so the history reads well in a portfolio).
2. Configuration only via `.env` + `config/*.yaml`; `pydantic-settings` validates at startup and fails fast with clear messages.
3. Migrations: Alembic autogenerate → review → `make migrate`; never edit applied migrations.
4. Prompts and model aliases change via PR; `make eval-regression` before merging prompt changes.
5. Backups: `make backup` (pg_dump + Valkey RDB) into `./backups/` (git-ignored).
6. Releases: semantic version tags; changelog generated from conventional commits.
7. Each phase ends with a short report in `docs/progress/phase-NN.md`: implemented / tested / pending / known issues.

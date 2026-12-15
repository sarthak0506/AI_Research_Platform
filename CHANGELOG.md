# Changelog

All notable changes to ResearchOS. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/);
versions follow [Semantic Versioning](https://semver.org/).

## [Unreleased] — release candidate for 1.0.0

Not tagged yet: the tag needs a passing CI run on GitHub and the owner's sign-off. What is verified
and what is still open is listed per phase in [docs/progress/](docs/progress/).

### Added

- **Foundations (Phase 0):**
  - configuration from `.env` and versioned YAML, with `make setup` generating secrets (mode 600);
  - quality gates: ruff, mypy strict, detect-secrets, pre-commit.
- **Platform core (Phase 1):**
  - FastAPI with JWT access tokens and rotating refresh cookies;
  - roles (`user`, `admin`, `security_analyst`), rate limits and audit log;
  - Postgres 17 with pgvector and separate DB roles; Valkey; Alembic migrations.
- **LLM gateway (Phase 2):**
  - Bifrost in front of Groq (primary), OpenAI (fallback 1) and Gemma on Google AI Studio
    (fallback 2);
  - model aliases with fallback chains;
  - quotas checked against the provider's headers, a shared circuit breaker, and schema-validated
    structured output.
- **Research pipeline (Phases 3–4):**
  - a LangGraph workflow (plan, parallel search per sub-question, rank, extract, synthesize, write,
    verify, revise) on a durable Valkey job queue;
  - checkpoints in Postgres, so runs resume after a crash;
  - search providers SearXNG, arXiv, Crossref, OpenAlex and Semantic Scholar;
  - 13-section reports with citations to fetched sources only;
  - a seven-check claim verifier.
- **Guardrails (Phase 5):**
  - input rail (injection classifier, policies), tool rail, URL policy for fetching;
  - spotlighted retrieved content;
  - output rail (PII and secret masking, grounding threshold);
  - guardrail event log.
- **Evaluation (Phase 6):** rule checks plus an LLM judge per report, golden topics, a resumable
  regression runner, and a calibration tool.
- **Memory and cache (Phase 7):** a private semantic cache with an entity guard, and short-term
  memory per user.
- **Product UI (Phase 8):**
  - React UI with live progress over SSE, plan approval, report view with claim badges;
  - exports to Markdown, PDF and DOCX; history; memory controls; data export;
  - a Playwright suite on a stub-LLM stack.
- **Admin and observability (Phase 9):**
  - an admin UI (overview, runs, gateway, models, cache, guardrails, evaluations, errors, audit,
    users);
  - Prometheus metrics and alerts, a Grafana dashboard, and optional Langfuse tracing with content
    masked.
- **Security evaluation (Phase 10):**
  - an isolated Compose project with throw-away secrets and no LLM;
  - a benign-control suite, optional PyRIT converters, results import, and a dashboard with
    detection, false-positive and false-negative rates.
- **Hardening and release (Phase 11):**
  - a coverage gate (≥ 80 % overall, ≥ 90 % on critical modules);
  - a prod-like stack (secrets as files, docs off, registration off), and `make backup` with a
    tested restore procedure;
  - CI image build with a CVE scan;
  - security workflows: gitleaks over the full history, pip-audit, npm audit and CodeQL;
  - image publishing to GHCR, and a manual evaluation workflow;
  - Dependabot for every project;
  - a light load test (`make load`);
  - runbooks, architecture and API documentation, a demo script, and the AWS target design.

### Known limitations

These are tracked per phase in [docs/progress/](docs/progress/). The main ones:

- No passing live Standard acceptance run yet.
- Golden-topic regression and judge calibration have not been run on the full topic set.
- No retrieved-content injection classification or moderation model.
- The security evaluation ships benign controls only: detection rates need attack datasets you
  choose and licence-check.
- Langfuse has not been run live.
- The OpenAI fallback needs account credits.

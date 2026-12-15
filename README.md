# ResearchOS

Local-first, multi-agent research platform: four LangGraph agents (Search → Summarize → Write → Verify) turn a topic
into a cited, fact-checked report, behind guardrails, an LLM gateway (Groq primary; OpenAI and Gemma fallbacks), memory, a scoped
semantic cache, evaluation and observability.

**Status:** Phase 0 complete; Phase 1 core (API, auth, job queue, worker, run events) and the Phase 2 LLM client layer implemented — see [docs/progress/](docs/progress/).
Design: [docs/plan/README.md](docs/plan/README.md) · Phase plans: [docs/superpowers/plans/](docs/superpowers/plans/)

## Quickstart

Prerequisites: Docker with Compose v2, Python 3.12, [uv](https://docs.astral.sh/uv/), make, git.

```bash
make setup        # creates .env with generated secrets (mode 600), installs deps and git hooks
```

Open `.env` and set `LLM_API_KEY=` (Groq, https://console.groq.com/keys), `FALLBACK_1_API_KEY=` (OpenAI, billed) and
`FALLBACK_2_API_KEY=` (Google AI Studio, for Gemma). Never commit `.env`.

```bash
make up           # builds the API and starts postgres, valkey, searxng, gateway, api (healthy)
make smoke        # checks the running stack over HTTP (no Groq calls)
make integration  # queue, worker, LLM client tests inside the Compose network
make llm-check    # one real planner call; VIA=fallback_1|fallback_2 tests a fallback provider
make research TOPIC="..."   # one live Quick research run; the Markdown report is saved in reports/
make smoke-live   # the live checks as tests (uses free-tier quota)
make down         # stops the stack; data volumes are kept
```

API docs (Swagger): http://127.0.0.1:18000/docs · log in as `INITIAL_ADMIN_EMAIL` / `INITIAL_ADMIN_PASSWORD` from `.env`.
Gateway dashboard: http://127.0.0.1:18080 (login `GATEWAY_ADMIN_USERNAME` / `GATEWAY_ADMIN_PASSWORD` from `.env`).

## Make targets

| Target | Does |
|---|---|
| `setup` | `secrets` + `sync` + `hooks` |
| `secrets` | Create `.env` from `.env.example`; fill `__GENERATE__` values; never overwrites existing values |
| `env-check` | Report missing keys, ungenerated secrets and values you still need to fill in |
| `lint` / `typecheck` / `test` | pre-commit hooks + actionlint / mypy strict / unit and repo tests (same as CI) |
| `up` / `down` / `ps` / `logs s=<service>` | Manage the core stack |
| `compose-check` | Validate `docker-compose.yml` against `.env.example` |
| `smoke` / `smoke-live` | Tests against the running stack / live Groq checks |
| `llm-check` | One real planner call through the gateway; `make llm-check TOPIC="..."` |
| `integration` | Tests that run inside the Compose network against real services |
| `reset` | Delete all ResearchOS data volumes (asks first) |

## Layout

```
backend/      Python 3.12 project (uv): app/ (api, core, db, services, workers, observability), migrations/, tests/
config/       versioned settings: llm.yaml (model aliases), research_modes.yaml; ${VAR}s come from .env
infrastructure/  postgres init, valkey.conf, searxng settings, Bifrost gateway config
scripts/      envfile.py (secrets / .env check)
docs/         plan/ (approved design), adr/, progress/, superpowers/plans/ (phase plans)
```

## Phase status

| Phase | Status |
|---|---|
| 0 Foundations | Implemented and tested; live Groq call pending your key ([report](docs/progress/phase-0.md)) |
| 1 Platform core | Core implemented and tested; worker loop, research endpoints and auth extras pending ([report](docs/progress/phase-1.md)) |
| 2 LLM gateway & client | Complete and verified live on Groq and Gemma; OpenAI needs account credits ([report](docs/progress/phase-2.md)) |
| 3 Walking skeleton | Complete: live Quick runs end to end with cited Markdown reports; resume after a worker kill verified ([report](docs/progress/phase-3.md)) |
| 3–11 | Planned ([phase plans](docs/superpowers/plans/2026-12-15-phases-1-11.md)) |

Licensed under Apache-2.0.

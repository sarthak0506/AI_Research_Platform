# ResearchOS

Local-first, multi-agent research platform: four LangGraph agents (Search → Summarize → Write → Verify) turn a topic
into a cited, fact-checked report, behind guardrails, an LLM gateway (Groq primary, Ollama fallback), memory, a scoped
semantic cache, evaluation and observability.

**Status:** Phase 0 (foundations) implemented — see [docs/progress/phase-0.md](docs/progress/phase-0.md).
Design: [docs/plan/README.md](docs/plan/README.md) · Phase plans: [docs/superpowers/plans/](docs/superpowers/plans/)

## Quickstart

Prerequisites: Docker with Compose v2, Python 3.12, [uv](https://docs.astral.sh/uv/), make, git.

```bash
make setup        # creates .env with generated secrets (mode 600), installs deps and git hooks
```

Open `.env` and set `GROQ_API_KEY=` to your key from https://console.groq.com/keys (never commit `.env`).

```bash
make up           # starts postgres, valkey, searxng, gateway and waits until healthy
make smoke        # checks the running stack (no Groq calls)
make smoke-live   # one real Groq call through the gateway (uses free-tier quota)
make down         # stops the stack; data volumes are kept
```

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
| `smoke` / `smoke-live` | Tests against the running stack / one real Groq call |
| `reset` | Delete all ResearchOS data volumes (asks first) |

## Layout

```
backend/      Python 3.12 project (uv): app/ (API, agents, workers from Phase 1), tests/
config/       versioned settings: llm.yaml (model aliases), research_modes.yaml; ${VAR}s come from .env
infrastructure/  postgres init, valkey.conf, searxng settings, Bifrost gateway config
scripts/      envfile.py (secrets / .env check)
docs/         plan/ (approved design), adr/, progress/, superpowers/plans/ (phase plans)
```

## Phase status

| Phase | Status |
|---|---|
| 0 Foundations | Implemented and tested; live Groq call pending your key ([report](docs/progress/phase-0.md)) |
| 1–11 | Planned ([phase plans](docs/superpowers/plans/)) |

Licensed under Apache-2.0.

# ResearchOS

Local-first, multi-agent research platform: four LangGraph agents (Search → Summarize → Write → Verify) turn a topic
into a cited, fact-checked report, behind guardrails, an LLM gateway (Groq primary; OpenAI and Gemma fallbacks), memory, a scoped
semantic cache, evaluation and observability.

**Status:** Phases 0–11 built and tested locally; not released. The [acceptance sweep](docs/progress/phase-11.md#acceptance-sweep-222) lists what is met, what is partly met and what is pending; CI has not run on GitHub yet (no remote).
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

The UI is at http://127.0.0.1:15173 (`FRONTEND_PORT` in `.env`). For UI work: `make web-deps`, then
`cd frontend && npm run dev` (Vite on :5173, proxying `/api` to the running API).

```bash
make e2e          # Playwright against a separate stack (stub LLM, fixture pages; no quota); PW_CHANNEL=chrome
make e2e-down     # removes that stack and its data (the shared model cache is kept)
make openapi      # regenerate frontend/openapi.json and the UI's TypeScript types after API changes
```

### Admin and observability

- Admin UI: http://127.0.0.1:15173/admin, for the `admin` role. `security_analyst` sees Guardrails only.
- Metrics: the API and worker expose Prometheus metrics on port 9100 inside the Compose network only.
- `make up-metrics` starts Prometheus (http://127.0.0.1:19090, with an Alerts tab) and Grafana
  (http://127.0.0.1:13002, login `GRAFANA_ADMIN_USER` / `GRAFANA_ADMIN_PASSWORD`; dashboard "ResearchOS overview").
- `make up-obs` also starts Langfuse (http://127.0.0.1:13001, login `LANGFUSE_ADMIN_EMAIL` /
  `LANGFUSE_ADMIN_PASSWORD`). Then set `TRACING_ENABLED=true` in `.env` and run `make up`. Traces carry no prompt
  or report text while `LANGFUSE_MASK_CONTENT=true`.

API docs (Swagger): http://127.0.0.1:18000/docs · log in as `INITIAL_ADMIN_EMAIL` / `INITIAL_ADMIN_PASSWORD` from `.env`.
Gateway dashboard: http://127.0.0.1:18080 (login `GATEWAY_ADMIN_USERNAME` / `GATEWAY_ADMIN_PASSWORD` from `.env`).

## Documentation

| Read | For |
|---|---|
| [docs/architecture.md](docs/architecture.md) | Containers, networks, request path, LLM access, how untrusted content is handled |
| [docs/workflow.md](docs/workflow.md) | The research graph, modes and their limits, run states, events |
| [docs/api-guide.md](docs/api-guide.md) | Authentication and the main calls, with `curl` examples; the full reference is `frontend/openapi.json` |
| [docs/runbooks/](docs/runbooks/) | Quota exhausted, fallback active, worker stuck, dead-letter queue, security evaluation, restoring a backup |
| [docs/demo-script.md](docs/demo-script.md) | A 15-minute walk-through |
| [docs/deployment/aws-target.md](docs/deployment/aws-target.md) | The AWS design and its cost, for later; nothing is provisioned |
| [CHANGELOG.md](CHANGELOG.md) | What each phase added, and the known limitations |

## Make targets

| Target | Does |
|---|---|
| `setup` | `secrets` + `sync` + `hooks` + `web-deps` |
| `secrets` | Create `.env` from `.env.example`; fill `__GENERATE__` values; never overwrites existing values |
| `env-check` | Report missing keys, ungenerated secrets and values you still need to fill in |
| `lint` / `typecheck` / `test` | pre-commit hooks, actionlint, eslint, prettier / mypy strict, tsc / backend unit and repo tests, security-eval runner tests, Vitest (same as CI) |
| `web-deps` / `openapi` | Install UI dependencies / regenerate the UI's API types |
| `e2e-up` / `e2e` / `e2e-down` | End-to-end stack (stub LLM gateway, fixture pages) / Playwright suite / remove it |
| `up` / `down` / `ps` / `logs s=<service>` | Manage the core stack |
| `up-metrics` | Prometheus and Grafana next to the running core stack (light; no Langfuse) |
| `up-obs` / `up-full` | Core stack plus Langfuse, Prometheus and Grafana (Langfuse asks ~16 GB RAM, ~3 GB of images) |
| `down-obs` | Stop and remove the observability containers (volumes kept) |
| `compose-check` | Validate `docker-compose.yml`, the prod-like overlay and the security stack against `.env.example` |
| `smoke` / `smoke-live` | Tests against the running stack / live Groq checks |
| `llm-check` | One real planner call through the gateway; `make llm-check TOPIC="..."` |
| `integration` | Tests that run inside the Compose network against real services |
| `coverage` | Unit + integration coverage combined; fails below 80 % on `app/` or 90 % on critical modules |
| `load` | Light load test: 5 users start Quick runs at once on the stub-LLM stack; fails unless all complete and the job queue drains |
| `acceptance` / `eval-regression` | Live acceptance runs / golden-topic regression with deltas (both use LLM quota; resumable) |
| `up-prod` / `down-prod` | Prod-like stack (own project and volumes; docs and sign-up off; secrets as files; UI on 127.0.0.1:25173) |
| `backup` | `pg_dump` + Valkey snapshot into `backups/<time>/`; `PROJECT=researchos-prod` for prod-like ([restore](docs/runbooks/restore-backup.md)) |
| `security-eval` | Isolated security evaluation: starts the separate `researchos-sec` project (throw-away secrets, internal network only, no LLM), runs the suite, deletes the stack, then runs `security-import` |
| `security-import` / `security-down` | Post new results files to the main API (needs `make up`) / remove an interrupted security stack |
| `reset` | Delete all ResearchOS data volumes (asks first) |

## Layout

```
backend/      Python 3.12 project (uv): app/ (api, core, db, services, workers, observability), migrations/, tests/
frontend/     React UI (Vite, TypeScript); e2e/ holds the Playwright suite
config/       versioned settings: llm.yaml (model aliases), research_modes.yaml; ${VAR}s come from .env
infrastructure/  postgres init, valkey.conf, searxng settings, Bifrost gateway config, compose/security.yml
security-evaluation/  the isolated security-eval runner (own uv project; PyRIT is an optional extra)
scripts/      envfile.py (secrets / .env check), security_env.py, security_import.py
docs/         plan/ (approved design), adr/, progress/, superpowers/plans/ (phase plans)
```

## Phase status

| Phase | Status |
|---|---|
| 0 Foundations | Implemented and tested; live Groq call pending your key ([report](docs/progress/phase-0.md)) |
| 1 Platform core | Core implemented and tested; worker loop, research endpoints and auth extras pending ([report](docs/progress/phase-1.md)) |
| 2 LLM gateway & client | Complete and verified live on Groq and Gemma; OpenAI needs account credits ([report](docs/progress/phase-2.md)) |
| 3 Walking skeleton | Complete: live Quick runs end to end with cited Markdown reports; resume after a worker kill verified ([report](docs/progress/phase-3.md)) |
| 4 Research pipeline | Built and tested (branches, ranking, extraction, synthesis, verification, 13-section reports); a passing live Standard acceptance run is pending (see the [Phase 6 report](docs/progress/phase-6.md)) |
| 5 Guardrails | Input, tool and output rails built and tested; retrieved-content classification and moderation not built ([report](docs/progress/phase-5.md)) |
| 6 Evaluation | Built and tested; golden-topic regression and judge calibration pending ([report](docs/progress/phase-6.md)) |
| 7 Memory & cache | Private semantic cache and short-term memory built and tested; no live cache hit yet ([report](docs/progress/phase-7.md)) |
| 8 Product UI & exports | Built; 20/20 end-to-end tests pass on the real stack with a stub LLM ([report](docs/progress/phase-8.md)) |
| 9 Admin UI & observability | Built and tested; Prometheus and Grafana verified live; Langfuse configured but not yet run live (disk) ([report](docs/progress/phase-9.md)) |
| 10 Security evaluation | Built and tested; one live isolated run (20 benign controls, no false positives). Attack cases need licence-checked datasets you choose ([report](docs/progress/phase-10.md)) |
| 11 Hardening & release | Built and checked locally: CI and security workflows (not yet run on GitHub), coverage gate, prod-like stack, backups, load test, docs, AWS skeleton (never applied). Acceptance: 7 of 16 met, 7 partly, 2 not met; v1.0.0 not tagged ([report](docs/progress/phase-11.md)) |

Licensed under Apache-2.0.

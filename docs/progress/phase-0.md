# Phase 0 — Foundations: progress report (2026-12-15)

Plan: [docs/superpowers/plans/2026-12-15-phase-0-foundations.md](../superpowers/plans/2026-12-15-phase-0-foundations.md)

## Implemented

| Item | Files |
|---|---|
| Repository, licence (Apache-2.0), ignore rules, editor config | `.gitignore`, `.editorconfig`, `LICENSE`, `README.md` |
| Backend Python project (3.12, uv, locked) | `backend/pyproject.toml`, `backend/uv.lock`, `.python-version` |
| Config loader with `${VAR}` interpolation | `backend/app/core/config_files.py` |
| `.env.example` (spec §27 + amendments) and secrets tool | `.env.example`, `scripts/envfile.py` |
| LLM model profiles/aliases and research modes | `config/llm.yaml`, `config/research_modes.yaml` |
| Postgres 17 + pgvector 1.0 with extensions, roles and schemas | `docker-compose.yml`, `infrastructure/postgres/initdb/01-init.sh` |
| Valkey 9.2 (AOF, `volatile-lru`, password) | `infrastructure/valkey/valkey.conf` |
| SearXNG (JSON API, internal only) | `infrastructure/searxng/settings.yml` |
| Bifrost gateway v2.9.1 (Groq, virtual-key auth, protected dashboard, no content logging) | `infrastructure/gateway/bifrost/config.json` |
| Quality gates: ruff, mypy strict, pytest, pre-commit, detect-secrets, actionlint | `ruff.toml`, `.pre-commit-config.yaml`, `.secrets.baseline`, `Makefile` |
| CI (lint/typecheck/test + core-stack smoke), Dependabot | `.github/workflows/ci.yml`, `.github/dependabot.yml` |
| ADRs | `docs/adr/0001-llm-gateway-bifrost.md`, `docs/adr/0002-python-3-12.md` |

## Tested

| Command | Result |
|---|---|
| `make test` | 47 passed (config loader 10, env tool 11, repo consistency 26) |
| `make typecheck` | mypy strict: no issues (4 files) |
| `make lint` | all pre-commit hooks pass; actionlint clean |
| `make compose-check` | valid |
| `make up` | postgres, valkey, searxng, gateway all `healthy` |
| `make smoke` | 17 passed: extensions; roles exist and log in over the network; `app_rw` cannot create tables; Valkey requires auth, `volatile-lru`, AOF on; backend network internal; SearXNG healthy, unpublished, real JSON search (27 results); gateway health, admin API needs login, inference rejects missing/wrong virtual key |
| CI rehearsal (fresh clone, fresh volumes, separate project) | 16 passed (`smoke and not internet and not live`) |

## Not tested / pending

- **Live Groq call** (`make smoke-live`): skipped until you put `GROQ_API_KEY` in `.env`. That call also confirms the
  model-name form `groq/openai/gpt-oss-20b` and whether Groq's rate-limit headers pass through (ADR-001 table).
- **GitHub CI run:** the workflow is linted and rehearsed locally; it runs for real once the repo is pushed.
- **Dependabot ecosystems** (`uv`, `docker-compose`): validated by GitHub only after push.
- Ollama fallback provider and its private-network setting: Phase 2.
- Remaining config files (`credibility`, `guardrails`, `evaluation`, `cache`): created in the phases that use them.
- Valkey ACL user (instead of the default user + password): Phase 1.
- Disk: 22 GB free now; ≥ 45 GB needed before Phase 3 (your action, plan §28 Q4).

## Known issues / deviations from the plan

- **Bifrost needs its config store** for virtual keys (the plan assumed file-only mode). We use SQLite with
  `config.json` as source of truth, which also enabled a dashboard password. Recorded in ADR-001 and plan §15.3a.
- `.env.example` gained `GATEWAY_ADMIN_USERNAME` / `GATEWAY_ADMIN_PASSWORD` in addition to the planned amendments.
- Running the stack from a folder other users cannot traverse (mode 700) makes SearXNG/Postgres unable to read their
  bind-mounted configs. Keep the repo in a normal folder.

## Concepts covered

Monorepo hygiene; Compose profiles, internal networks and health-gated startup; secrets that never leave `.env`;
least-privilege database roles; digest/SHA pinning against supply-chain attacks; ADRs.

## Commands

```bash
make setup && make up && make smoke     # bring up and verify
make smoke-live                          # after adding GROQ_API_KEY to .env
make logs s=gateway                      # follow one service
make down                                # stop (keeps data)
```

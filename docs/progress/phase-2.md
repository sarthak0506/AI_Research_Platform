# Phase 2 — LLM gateway & client: progress report (2026-12-15, partial)

Roadmap goal (plan §26): reliable, quota-aware model access. **Status: the client layer is built, wired into the
app and tested against a fake gateway, real Valkey and real Postgres. No call has reached a real model yet**
(no Groq key, no Ollama installed), so the items under "Pending" decide whether this phase is done.

## Implemented

| Item | Files |
|---|---|
| Alias → model-profile resolution from `config/llm.yaml`; model IDs and quotas only from `.env`; defaults; per-profile timeouts (900 s local); admin overrides by profile name only; `model_config_hash` | `backend/app/llm/aliases.py` |
| Circuit breaker shared across processes via Valkey: opens on 5 consecutive failures or a 429 with reset > 60 s; cool-down 60 s doubling to 15 min; one half-open probe (atomic `SET NX` lease) | `backend/app/llm/breaker.py` |
| Quota manager: daily (TTL 48 h) and per-minute counters; `allow` / `wait` / `exhausted`; waits only when ≤ 20 s, otherwise the client falls back | `backend/app/llm/quota.py` |
| Strict structured output: schema registry, strict `response_format` schema, validation on parse, readable errors | `backend/app/llm/structured.py` |
| `ResearchPlan` schema (`planner.plan`) | `backend/app/schemas/plan.py` |
| `LlmClient`: walks the alias chain; skips open breakers and exhausted quotas; falls back on 429/5xx/timeouts; one repair call on invalid JSON; raises other 4xx instead of hiding them behind a fallback; fallback hook for `llm_fallback` events; at most 2 concurrent calls per hosted model and 1 per local model; parses Groq reset headers (`2m59.56s`) and uses the longest reset | `backend/app/llm/client.py` |
| Usage: one `llm_calls` row per HTTP attempt (status, tokens, latency, estimated cost from the price list; no prompt text), migration `0002` | `backend/app/llm/usage.py`, `backend/app/db/models/llm.py`, `backend/migrations/versions/0002_llm_calls.py` |
| Production factory and live check: `make llm-check` renders the planner prompt, calls the gateway from the API container, records usage and prints which model answered, tokens, latency and the parsed plan | `backend/app/llm/factory.py`, `backend/app/llm/check.py`, `Makefile` |
| Versioned prompt registry (sandboxed, strict Jinja) and the planner prompt v1 | `backend/app/prompts/` |

## Tested

| Command | Result |
|---|---|
| `make test` | 94 passed (aliases 10, structured 6, prompts 6, usage/cost 3, factory 1, reset-duration parsing 9, plus Phase 0/1 tests) |
| `make integration` | 30 passed. Breaker 5, quota 5, client 8 (success + usage + request shape; 5xx fallback + event; long 429 opens breaker and the next call skips the primary; one repair call; invalid twice → `NodeError`; 401 raised without fallback; every attempt recorded with cost; concurrency peak = 2), usage row written to Postgres as `app_rw` |
| `make llm-check` without a Groq key | The wiring works end to end: the API container reached Valkey, Postgres and the gateway with the virtual key; the Groq attempt failed (502) and the fallback stopped with a clear error, "provider ollama not found". Both attempts were recorded in `llm_calls`. |
| `make typecheck`, `make lint` | clean |

## Pending

- **First live call (needs `GROQ_API_KEY` in `.env`):** run `make up` then `make llm-check`. This verifies that Groq
  accepts the strict `json_schema` response format for the gpt-oss models through Bifrost and that
  `reasoning_effort` passes through. `make smoke-live` runs the same check as a test.
- **T2.1 Ollama fallback (needs you to install Ollama; ~4.1 GB of models):** gateway `ollama` provider with
  `allow_private_network`, `host.docker.internal` mapping, live fallback test. Until then every fallback attempt
  ends in the "provider ollama not found" error above.
- Quota `apply_headers`: correct the local estimate from Groq's `x-ratelimit-remaining-*` headers. First check (with
  the key) whether Bifrost forwards them. Per-minute limits are fixed one-minute windows for now.
- `llm_alias_overrides` table (admin UI, P9) and a containerised stub gateway for end-to-end tests (P3/P8).

## Known issues

- **An invalid Groq key looks like an outage.** Bifrost answers 502 when Groq rejects the key, so the client counts
  a breaker failure and falls back instead of reporting a configuration error. If `make llm-check` shows
  `"groq…", "http_502"`, check the key first.
- Integration tests use the dev stack's Valkey (keys prefixed `test:`) and Postgres (rows they write are deleted).

## Decisions made while building

- The client uses `httpx` directly against the gateway's OpenAI-compatible endpoint instead of the `openai` SDK:
  one fewer dependency, and retries stay under our control.
- Fallback is done by the client, not the gateway: one request cannot carry both a 60–90 s Groq timeout and a
  900 s Ollama timeout ([open question 7](../plan/open-questions.md)).
- Prompts are `.yaml` files with `system` and `user` templates, so each message is explicit.
- `ResearchPlan.queries` live on each sub-question, because strict JSON schema mode forbids open-ended maps.
- Validation-only keywords (lengths, bounds, patterns) are removed from the schema sent to the model and enforced
  by Pydantic on parse; some strict-mode providers reject them.
- `llm_calls.run_id` has no foreign key yet; it is added with `research_runs` in Phase 3.

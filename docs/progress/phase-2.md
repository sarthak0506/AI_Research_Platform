# Phase 2 — LLM gateway & client: progress report (2026-12-15, partial)

Roadmap goal (plan §26): reliable, quota-aware model access. **Status: the client layer is built and tested
against a fake gateway and real Valkey. Nothing in this phase has called a real model yet** (no Groq key, no
Ollama installed), so the items under "Pending" decide whether it is done.

## Implemented

| Item | Files |
|---|---|
| Alias → model-profile resolution from `config/llm.yaml`; model IDs and quotas only from `.env`; defaults; per-profile timeouts (900 s local); admin overrides by profile name only; `model_config_hash` | `backend/app/llm/aliases.py` |
| Circuit breaker shared across processes via Valkey: opens on 5 consecutive failures or a 429 with reset > 60 s; cool-down 60 s doubling to 15 min; one half-open probe (atomic `SET NX` lease) | `backend/app/llm/breaker.py` |
| Quota manager: daily (TTL 48 h) and per-minute counters; `allow` / `wait` / `exhausted`; waits only when ≤ 20 s, otherwise the client falls back | `backend/app/llm/quota.py` |
| Strict structured output: schema registry, strict `response_format` schema, validation on parse, readable errors | `backend/app/llm/structured.py` |
| `ResearchPlan` schema (`planner.plan`) | `backend/app/schemas/plan.py` |
| `LlmClient`: walks the alias chain; skips open breakers and exhausted quotas; falls back on 429/5xx/timeouts; one repair call on invalid JSON; raises 4xx (bad key/request) instead of hiding it behind a fallback; fallback hook for `llm_fallback` events | `backend/app/llm/client.py` |
| Versioned prompt registry (sandboxed, strict Jinja) and the planner prompt v1 | `backend/app/prompts/` |

## Tested

| Command | Result |
|---|---|
| `make test` | 82 passed. New: aliases 10 (writer params, defaults, chain order, local timeout, overrides, unknown profile, hash changes with `.env`); structured 6 (contract test per registered schema, keyword-named fields survive, fences, limits still enforced, extra keys rejected); prompts 6 (registry on disk, version + hash, missing variable is an error, planner trust boundary, sandbox escape blocked, bundle version changes) |
| `make integration` | 27 passed. New: breaker 5 (5th failure opens, success resets, 429 61 s vs 60 s, cool-down 60→120→240→480→900→900, single probe across two instances); quota 5 (101st request/day exhausted with UTC-midnight reset, daily tokens, 55 s wait → fallback vs 10 s wait → wait, 48 h TTL, no-RPM profile never waits); client 6 (success + usage + request shape, 5xx fallback + event, long 429 opens breaker and the next call skips the primary, one repair call, invalid twice → `NodeError`, 401 raised without fallback) |
| `make typecheck`, `make lint` | clean |

## Pending

- **Live verification (needs `GROQ_API_KEY` in `.env`):** that Groq accepts the strict `json_schema` response format
  for the gpt-oss models through Bifrost, and that `reasoning_effort` passes through. Until then the request shape
  is tested only against the fake gateway.
- **T2.1 Ollama fallback (needs you to install Ollama; ~4.1 GB of models):** gateway `ollama` provider with
  `allow_private_network`, `host.docker.internal` mapping, live fallback test. Ollama is not installed on this
  machine yet.
- Usage recording: `llm_calls` table (migration 0002), cost estimate per call, `UsageRecorder`.
- Quota `apply_headers` (use Groq's `x-ratelimit-*` headers to correct the local estimate); per-minute limits are
  fixed one-minute windows for now, not a token bucket.
- Per-alias concurrency limits (2 for Groq aliases, 1 for Ollama) and the `llm_alias_overrides` table (admin UI, P9).
- A containerised stub gateway for end-to-end tests (P3/P8).

## Decisions made while building

- The client uses `httpx` directly against the gateway's OpenAI-compatible endpoint instead of the `openai` SDK:
  one fewer dependency, and retries stay under our control (`max_retries` would otherwise need disabling).
- Prompts are `.yaml` files with `system` and `user` templates (not single `.jinja` files), so each message is
  explicit.
- `ResearchPlan.queries` live on each sub-question, because strict JSON schema mode forbids open-ended maps.
- Validation-only keywords (lengths, bounds, patterns) are removed from the schema sent to the model and enforced
  by Pydantic on parse; some strict-mode providers reject them.

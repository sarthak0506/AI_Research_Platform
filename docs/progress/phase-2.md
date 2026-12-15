# Phase 2 — LLM gateway & client: progress report (2026-12-15)

**Status: complete and verified live on Groq (primary) and Gemma (fallback 2). OpenAI (fallback 1) is configured
but its account has no credits, so it has not answered yet.** Provider change: [ADR-0003](../adr/0003-llm-fallbacks-openai-gemma.md).

## Implemented

| Item | Files |
|---|---|
| Gateway: Groq (`LLM_API_KEY`), OpenAI (`FALLBACK_1_API_KEY`), Gemini/Gemma (`FALLBACK_2_API_KEY`); the app's virtual key may use all three; only the gateway sees provider keys | `infrastructure/gateway/bifrost/config.json`, `docker-compose.yml` |
| Alias → profile chain `primary → fallback_1 → fallback_2`; model IDs/quotas from `.env`; per-profile parameter adaptation (`drop_params`, `rename_params`); overrides; `model_config_hash` | `config/llm.yaml`, `backend/app/llm/aliases.py` |
| Circuit breaker shared via Valkey (5 failures / 429 > 60 s; 60 s → 15 min; single half-open probe) | `backend/app/llm/breaker.py` |
| Quota manager: local daily/minute counters **plus the provider's own `x-ratelimit-*` counts** (authoritative while valid); 20 s wait rule | `backend/app/llm/quota.py` |
| Strict structured output, `ResearchPlan`, versioned prompt registry, planner prompt v1 | `backend/app/llm/structured.py`, `backend/app/schemas/plan.py`, `backend/app/prompts/` |
| `LlmClient`: chain walk, breaker/quota aware, one repair call, 4xx raised, concurrency caps, Groq reset parsing, fallback hook | `backend/app/llm/client.py` |
| Usage: one `llm_calls` row per HTTP attempt with cost (no prompt text); migration 0002 | `backend/app/llm/usage.py`, `backend/migrations/versions/0002_llm_calls.py` |
| `make llm-check [VIA=fallback_1|fallback_2] [TOPIC=...]` | `backend/app/llm/check.py`, `Makefile` |

## Tested

| Check | Result |
|---|---|
| `make test` / `make integration` | 96 / 33 passed (adds parameter adaptation, reported-quota headers, provider config tests) |
| `make llm-check` (live, Groq) | ok: `gpt-oss-120b`, strict schema accepted, 488 in / 503 out tokens, 1.8 s |
| `make llm-check VIA=fallback_2` (live, Gemma) | ok after one repair call; ~90 s |
| `make llm-check VIA=fallback_1` (live) | OpenAI 502 (no credits) → skipped → Gemma answered, `fallback_used: true` |
| Bifrost headers | Groq `x-ratelimit-*` forwarded (e.g. 99/100 daily requests left); now applied by the quota manager |

## Pending / known issues

- **OpenAI needs credits** (platform.openai.com → Billing). Then run `make llm-check VIA=fallback_1`; the
  `temperature`/`max_completion_tokens` adaptation for it is from OpenAI's docs and not yet verified live.
- An invalid or unfunded provider key shows up as `502` from Bifrost, so it is treated as an outage (breaker +
  fallback) rather than a configuration error. Check `llm_calls` (`status = 'http_502'`) when a provider never answers.
- Gemma is slow (70–90 s per plan) and sometimes needs the repair call; fine as a last resort, not as a primary.
- `llm_alias_overrides` table and admin UI: Phase 9.

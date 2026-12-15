# ADR-0003: Fallbacks are OpenAI (fallback 1) and Gemma via Google AI Studio (fallback 2); no local model

- Status: accepted (user decision, 2026-12-15). Supersedes the Ollama parts of the plan (§10, §15) and ADR-0001.
- Key names (user decision): `LLM_API_KEY` (primary, Groq), `FALLBACK_1_API_KEY` (OpenAI),
  `FALLBACK_2_API_KEY` (Google AI Studio). Only the gateway container receives them.

## Decision

| Profile | Model (`.env`) | Provider | Cost |
|---|---|---|---|
| `large` / `small` / `moderation` | `groq/openai/gpt-oss-120b` / `-20b` / `gpt-oss-safeguard-20b` | Groq | free tier |
| `fallback_1` | `openai/gpt-5.4-mini` | OpenAI | **billed**: $0.75 in / $4.50 out per 1M tokens ([OpenAI](https://developers.openai.com/api/docs/models/gpt-5.4-mini), checked 2026-12-15) |
| `fallback_2` | `gemini/gemma-4-31b-it` | Google AI Studio | free tier |

Every alias falls back `fallback_1 → fallback_2`. The client (not the gateway) walks the chain.

## Verified live (2026-12-15)

- Groq `gpt-oss-120b` accepts the strict `json_schema` response format through Bifrost (`make llm-check`: 488 in /
  503 out tokens, 1.8 s).
- Gemma 4 31B accepts system messages and the strict `json_schema` format through Bifrost, but **rejects
  `reasoning_effort`** ("Thinking budget is not supported for this model"), so `fallback_2` drops that parameter.
  It is slow (70–90 s for a plan) and its first reply sometimes fails validation; the single repair call fixed it.
- OpenAI: the key is valid, but the account has **no credits** (`429 insufficient_quota`), which Bifrost reports
  as `502`. The client treats that as an outage and moves to Gemma. Per OpenAI docs its reasoning models reject
  `temperature` and want `max_completion_tokens`; `fallback_1` drops/renames those (not yet verified live).
- Bifrost forwards Groq's `x-ratelimit-*` headers; the quota manager now uses them.

## Consequences

- No local model: nothing runs offline, and there is no free local fallback for guardrail checks or the security
  evaluation. Security evaluation defaults to a stub (`SEC_GATEWAY_MODE=stub_only`) and may use Gemma; it never
  uses the billed fallback.
- `QUOTA_FALLBACK_1_*` caps bound daily OpenAI spend (worst case ≈ $1.50/day at the defaults).
- About 4 GB of disk the Ollama models would have used is not needed.

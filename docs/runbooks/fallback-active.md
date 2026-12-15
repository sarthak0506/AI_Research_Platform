# Runbook: a fallback model is in use

**Symptoms:**

- The run page shows a banner: a fallback model answered some steps.
- Admin → Gateway shows a breaker **open** or **half open**.
- Prometheus has `LlmBreakerOpen` firing (with `make up-metrics`).
- `llm_calls.fallback_used` is true for recent calls.

## How the system behaves

Each model alias has a fallback chain in `config/llm.yaml`: Groq first, then OpenAI
(`fallback_1`), then Gemma on Google AI Studio (`fallback_2`).

A circuit breaker per model is shared by every process through Valkey (`cb:<alias>`):

- It **opens** after repeated failures (errors, timeouts, 429s). Calls then skip that model.
- After a cool-down (60 s at first, doubling on each re-open up to 15 min), **one** caller gets a
  half-open probe.
- If the probe succeeds, the breaker closes. If it fails, the breaker re-opens with a longer
  cool-down.

A fallback answer passes the same schema validation and the same quality checks as a primary one.
The evaluation records that a fallback was used, so a report never hides it.

## What to do

1. **Find the cause.** Look at Admin → Gateway (each model's breaker, when it re-opens for a
   probe, and the status of its last call) and at the gateway's log:

   ```bash
   make logs s=gateway
   ```

   Common causes:
   - quota exhausted (see [quota-exhausted](quota-exhausted.md));
   - an invalid or expired key, which shows as 401 in the gateway log;
   - a provider outage;
   - **no credits on the billed fallback**: OpenAI answers 429 `insufficient_quota`. In that case
     `fallback_1` stays open, and runs go straight to Gemma.
2. **A key problem:** put the new key in `.env`, never in chat or in a file in git. Then run
   `make up`. The gateway reads its keys at start-up.
3. **An outage:** nothing to do. The breaker probes by itself and closes when the provider is back.
4. **To stop using a fallback on purpose** (for example, to avoid billed calls): change the alias
   in Admin → Models. The override is stored and applied within 10 seconds, with no restart. The
   change is recorded in the audit log.

## Check that it is over

Admin → Gateway shows every breaker **closed**. The next run has no fallback banner.

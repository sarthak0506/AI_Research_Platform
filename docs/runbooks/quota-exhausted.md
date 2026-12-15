# Runbook: LLM quota exhausted

**Symptoms:** runs slow down, wait, or finish with a fallback banner. Admin → Gateway shows a
model at or near its daily limit. The log shows `quota` decisions or 429 answers from the
provider.

## How the system behaves

- Before every LLM call, the client checks the model's per-minute and per-day budget. These are
  the `QUOTA_*` values in `.env`, kept in Valkey under `quota:model:<alias>:<day>`.
- The provider's own `x-ratelimit-remaining-*` headers win over local counts, because they
  include every client that uses the key.
- If only the per-minute budget is spent, the call **waits** for the next minute.
- If the per-day budget is spent, or the provider answers 429, the call moves to the **next model
  in the alias's fallback chain** (`config/llm.yaml`). Repeated failures open that model's circuit
  breaker (see [fallback-active](fallback-active.md)).
- A user's own daily caps (`USER_DAILY_RESEARCH_QUOTA`, `USER_DAILY_TOKEN_QUOTA`) are separate. Once
  reached, new runs get a 429 with a clear message until midnight UTC.

## What to do

1. **See which model is out.** Open Admin → Gateway and Admin → Models, or:

   ```bash
   docker compose exec valkey sh -c 'REDISCLI_AUTH="$VALKEY_PASSWORD" valkey-cli --scan --pattern "quota:model:*"'
   ```

2. **Wait for the reset.** Groq's daily limits reset on a rolling basis. Fallbacks keep runs going
   meanwhile, at lower quality or with a billed provider: check which fallbacks are configured
   before relying on them.
3. **Lower the load:** use Quick instead of Standard or Deep, and avoid `make eval-regression`
   until the quota recovers. The regression runner is resumable and stops at the quota by itself.
4. **If the limits in `.env` are wrong** (for example, your Groq plan changed): fix the `QUOTA_*`
   values, then run `make up` to restart the API and worker with them.
5. **Do not** delete the `quota:*` keys to "reset" the counters. The provider would still refuse,
   and the breaker would open again.

## Afterwards

Runs that failed while every model was out can be resumed from the run page (**Resume**). They
continue from their last checkpoint.

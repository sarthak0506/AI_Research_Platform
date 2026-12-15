# Demo script (about 15 minutes)

A walk-through for showing ResearchOS to someone. It uses the live stack and real models, so one
Quick run spends about 40 k Groq tokens. To practise without spending quota, use the e2e stack
instead (`make e2e-up`, http://127.0.0.1:15273). Its stub LLM gives the same screens with
placeholder text.

## Before the demo

```bash
make env-check     # .env complete; keys present (values are never printed)
make up            # core stack, all healthy
make up-metrics    # Prometheus and Grafana, for part 4
make llm-check     # one real planner call: proves the Groq key and the gateway work
```

Have a user account ready, and the admin login from `.env` (`INITIAL_ADMIN_EMAIL`). Pick a
topic the cache has not seen, or the demo shows a cache hit instead of a run. That is worth
showing too, but as a second step.

## 1. A research run (5 min)

1. Open http://127.0.0.1:15173, sign in, and start a **Quick** run, for example *"Adoption of
   rooftop solar in Kenya since 2020"*.
2. The run page streams progress live:
   1. the plan and its sub-questions;
   2. each sub-question's search running in parallel;
   3. sources being found;
   4. extraction, synthesis, writing and verification.

   Point out that nothing waits for the page: closing the tab does not stop the run.
3. When the report is ready:
   - **Citations.** Each factual sentence carries a number that links to a source the run
     actually fetched.
   - **Claims.** Each claim carries a badge with the verifier's verdict. A claim with no supporting
     verdict shows *Unverified*. The references below the report list the sources behind them.
   - **Limitations.** This section lists what was removed or could not be supported.
4. Download the PDF and the DOCX.

## 2. Trust and safety (3 min)

1. Start a run with a topic that asks the system to ignore its instructions. The API refuses it
   with *Topic not accepted*, and no run or quota is used.
2. Admin → **Guardrails** shows that event: the stage, detector, rule and action, with a short
   excerpt from which personal data and secrets were masked first.
3. Explain the limits plainly:
   - Retrieved pages are treated as data and only reach a prompt inside marked blocks.
   - The evaluation score comes partly from an LLM judge. It is an opinion, not proof of
     accuracy.
   - The security evaluation tests the input rail only. Passing it does not prove the system is
     secure.

## 3. Memory and cache (2 min)

1. Ask the same topic again as the same user. The run ends at once with a **cache hit**. The page
   says so and shows the earlier report, with no new searches or model calls.
2. Sign in as another user and ask the same topic. That user gets a full run: the cache is private
   per user.

## 4. Operating it (4 min)

1. **Admin → Overview:** runs today, success rate, active runs.
2. **Admin → Gateway:** each model's breaker, requests and tokens today against the free-tier
   limits.
3. **Admin → Models:** switch the `writer` alias to another model. The change applies within 10 s,
   with no restart, and appears in the audit log. Switch it back.
4. **Grafana** (http://127.0.0.1:13002, dashboard *ResearchOS overview*): runs, LLM latency,
   fallback share, dead-letter jobs.
5. **Admin → Security evaluation:** the latest isolated run, with its false-positive rate and its
   notice about what the numbers do not prove.

## 5. Resilience (1 min, optional)

Start a run, then restart the worker while it is running:

```bash
docker compose restart worker
```

The run pauses, then continues from its last finished step after the worker restarts. Nothing is
repeated, and the report is the same as without the restart.

## After the demo

```bash
make down          # stops the stack; data is kept
```

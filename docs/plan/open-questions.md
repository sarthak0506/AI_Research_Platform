# Open questions and contradictions in the design docs

Found while writing the phase 1–11 plans (2026-12-15). Each needs a decision before or during the phase shown.
Items marked **decided** were settled while building; the rest are open.

| # | Where | Issue | Phase | Status |
|---|---|---|---|---|
| 1 | 05 §14.2 vs 06 §15.2/§15.4 | Quota and breaker keys are written per *alias* (`quota:model:{alias}`, `cb:{alias}`), but quotas and outages are per *model* | P2 | **decided**: keyed by model profile (`app/llm/quota.py`, `breaker.py`) |
| 2 | 08 §20.2 | Spec leaves API/frontend ports unbound; Phase 0 requires `127.0.0.1`. Publishing needs a non-internal `edge` network, which gives the API outbound internet §20.2 does not intend | P1 | **decided**: keep `127.0.0.1`; accept API egress locally (record in an ADR, or add an egress block later) |
| 3 | 02 §3.5 vs 05 §14.4 | The cache entity guard needs spaCy NER in ml-service, but no endpoint is listed | P7 | plan adds `/entities` |
| 4 | 05 §12 | No location for the backend's ml-service client | P3 | plan uses `app/tools/ml_client.py` |
| 5 | 05 §12 | `init.sql` vs the built `initdb/01-init.sh` | P0 | **decided**: `01-init.sh` (needs `psql -v` for passwords) |
| 6 | 05 §13.1 / 08 §20.1 | The Langfuse database shares Postgres, but init scripts run only on an empty volume | P9 | needs a one-shot create step |
| 7 | 06 §15.1 vs §15.3 | Who falls back: the gateway (per request) or the client? One request cannot carry both a 60–90 s Groq timeout and a 900 s Ollama timeout | P2 | **decided in code**: the client walks the chain (`app/llm/client.py`); gateway fallbacks stay off. Fallbacks are now OpenAI + Gemma ([ADR-0003](../adr/0003-llm-fallbacks-openai-gemma.md)) |
| 8 | 06 §17.2/§17.3 | Evaluation formulas incomplete: "contradicted −0.5 floored at 0" per claim or overall; hybrid K without the judge; NLI threshold for C; domain diversity; recency share; Flesch range; hallucination adjustment; rounding before banding | P6 | open |
| 9 | 06 §17.3 vs 02 §4.2 | The safety gate is part of the score, but `evaluate` runs before `output_guard` | P6 | open: finalise the score after the guard |
| 10 | 02 §4.3 vs 03 §6.4 | State diagram lacks `awaiting_input → cancelled` (7-day expiry) and cancel while `queued` | P3 | **decided**: a run awaiting input > 7 days becomes `cancelled` (`input_expired`, worker sweep every 10 min); cancelling a `queued` or `awaiting_input` run cancels it at once, a running one goes `cancelling` → `cancelled` (`app/workflows/control.py`) |
| 11 | 08 §22.2, 09 §26 P4 | "≥ 80 % supported claims": does `partially_supported` count? | P4 | **decided**: no. `support_rate = supported / factual claims`, counted before unsupported claims are removed (removal would inflate it) |
| 12 | 03 §5.1 vs 12 §8 | Sources per domain "2–3" vs "≤ 2"; MMR λ, domain-tier values, `p_contradict` and near-duplicate thresholds missing | P4 | **decided** (builder's calls, all constants in code): `max_per_domain` 2; MMR λ 0.7; tiers in `config/credibility.yaml`; near-duplicate cosine 0.92; contradiction when NLI `p_contradict` ≥ 0.5 and `p_entail` < 0.35; `p_entail` ≥ 0.75 supported, 0.35–0.75 checked by the LLM in batches of 10; listing pages score 0.35; chunks per sub-question 5/8/10; writer reserve 6 calls, 15k tokens, 60 s |
| 13 | 06 §16.2 | Lockout thresholds not given; body > 32 kB returns 422 where 413 is usual | P1 | **decided**: 5 failures / 15 min lockout; body limit still to build |
| 14 | 06 §16.2 L3 vs 05 §14.3 | "URLs only from search results" conflicts with re-fetching URLs from long-term memory | P7 | open |
| 15 | 10 §27 | `LLM_REASONING_EFFORT_DEFAULT` duplicates per-alias params; header says IDs "override" `llm.yaml` (which holds none); no variable for a Valkey ACL app password; no switch for the final human-review interrupt | P1–P4 | open |
| 16 | 05 §12 | `config/cache.yaml` and `guardrails.yaml` have no defined contents; LTM recency decay unspecified | P5/P7 | open |
| 17 | 08 §22.3 | **Free-tier quota:** 3 Standard acceptance runs (~0.35 M tokens) exceed the 200 k tokens/day planning limit per model; the load test's 5 Quick runs use a full day | P8/P11 | open: spread over 2 days, use a paid key, or the stub gateway |
| 18 | 08 §21 | CI smoke needs `fixture-web`, which the docs describe only for security testing (P10) | P8 | plan moves it to P8 |
| 19 | 08 §22.2 | HITL acceptance needs the UI, so it can only be checked in P8 although HITL is built in P4 | P4/P8 | open |
| 20 | 09 §26 | Endpoints with no phase: follow-ups, `/users/me/export`, `DELETE /research/{id}`, admin cache endpoints | — | plan assigns them to P7/P8 |
| 21 | 08 §21 | The image scanner is unnamed, while the docs cite the 2026 Trivy-Action compromise | P11 | open |
| 22 | 06 §14 `llm.yaml` | Extractor `max_tokens` 1200 is too small: reasoning tokens count toward it, and live runs on 2026-12-15 got truncated JSON from gpt-oss-20b and Gemma | P3 | **decided**: 2000, with at most 6 findings per call; over-long quotes are dropped per finding, not per reply |
| 23 | 05 §14.2, 06 §15.3 | When every model is briefly unavailable (quota window, open breaker, provider 503) the node fails; spec does not say whether the run fails | P3 | **decided**: the job stays pending and is redelivered after `JOB_CLAIM_IDLE_SECONDS` (120 s), resuming at that node; the run fails only on the last delivery |
| 24 | 02 §4.5 | `wall_clock_limit_s` per mode is not enforced yet; free-tier waits can exceed 300 s for Quick | P4 | **decided**: enforced with the token and call caps (`app/workflows/budget.py`); planning/search/ranking abort, later nodes finish with what they have and the report says so; time paused for input, cancel or failure does not count |
| 25 | 03 §6.4 | Where a cancelled run stops is not specified | P4 | **decided**: checks at the start of every node, before every LLM call and before every page fetch; the run stops within one node and keeps its checkpoint, so a resume continues from there |
| 26 | 12 §8 vs writer output | Section headings: model-chosen or fixed? | P4 | **decided**: the 13 headings are fixed in code (`app/reports/sections.py`); Methodology, Conflicting Evidence, Limitations and References are written from run data, not by the LLM |
| 27 | 03 §5.4 | A claim the verifier finds unsupported: remove, rewrite or flag? | P4 | **decided**: unsupported and contradicted claims go to one revision pass (if the mode allows), then are removed and listed under Limitations; partially supported or low-confidence claims stay with an *(Unverified)* badge |

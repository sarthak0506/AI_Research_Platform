# ADR-0005: Report evaluation is computed in-house; DeepEval is not a dependency

- Status: accepted (builder's call, 2026-12-15). It changes plan P6 T6.2/T6.3, which wrapped each metric as a
  DeepEval `BaseMetric` and the judge as a `DeepEvalBaseLLM`.

## Context

The score in spec §17 has eight parts. Six are evidence or deterministic checks over data this application
already stores: verifier verdicts and NLI scores, citation numbers, numbers in claims and quotes, sources and their
credibility, and section structure. Two parts (relevance and coherence) and 40 % of completeness come from an LLM
judge. The judge must use the gateway's `judge` alias so that its calls share the quotas, breakers, fallbacks,
usage logging and run budgets of every other call.

## Decision

- All metrics are plain functions in `backend/app/evaluation/` with unit tests. The worked examples in the plan are
  the test values.
- The judge calls `LlmClient.complete("judge", …)` with strict JSON schemas (`judge.rubric`, `judge.criterion`)
  and versioned prompts. The rubric steps are written out in each prompt, which is what DeepEval's G-Eval adds.
  Calls per mode follow `research_modes.yaml` `judge_calls`: Quick 1, Standard 2, Deep 3.
- The scores are stored in `evaluations` and `evaluation_metrics`. Judge scores are labelled "model assessment"
  in the API.

## Why not DeepEval

- It would compute none of the six evidence metrics: those depend on this application's data model.
- Its judge metrics would need a custom LLM wrapper around our client anyway, to keep quotas and budgets.
- It is one more large dependency with its own telemetry, which would need an opt-out setting
  (`DEEPEVAL_TELEMETRY_OPT_OUT`, now removed from `.env.example`).

## Consequences

- There is no external framework to compare scores against. Judge reliability stays **unmeasured** until
  someone hand-scores about ten reports (`evals/calibration.py` computes Spearman's ρ).
- Readability uses the Flesch formula with an approximate syllable count instead of `textstat`. It is good enough
  to place prose in a band, not for finer use.
- Factual consistency (F) checks numbers and dates only. Named entities are not checked yet.

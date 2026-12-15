# Phase 6 — Evaluation: progress report (2026-12-15)

**Status: built and tested, with exit criteria partly met.** Every report now gets a stored, explained score,
including live runs. Still pending: the regression across all 12 golden topics, judge calibration, and your approval
of the drafted topics. See *Pending*.

Design decision: [ADR-0005](../adr/0005-evaluation-without-deepeval.md). The metrics are our own code, and the
judge goes through the gateway's `judge` alias. DeepEval is not used.

## Implemented

| Area | What | Files |
|---|---|---|
| Config | `config/evaluation.yaml` (versioned). Weights G .25 · C .15 · F .10 · K .12 · Q .10 · R .10 · H .10 · D .08. Pass marks, caps, bands 85/70/60, thresholds, reuse rule. Validated on load: weights must sum to 1 and bands must be ordered | `config/evaluation.yaml`, `backend/app/evaluation/config.py` |
| Formula | Overall = 100 × weighted mean over the metrics that have a score. Gates: a failed safety gate scores 0; a citation with no reference caps the score at 40 and is flagged as a bug; G < 0.6 caps it at 59 ("Low confidence"). A skipped judge adds the label "Judge skipped". A fallback model only adds a note. The band is taken from the score as shown (one decimal) | `backend/app/evaluation/scoring.py` |
| Metrics | G grounding (key sections weigh 1.5; contradicted counts −0.5; the total is floored at 0). C citation correctness. F number and date consistency (handles lakh, crore, % and currencies). K = 0.6 × coverage + 0.4 × judge. Q source quality. D Flesch score plus structure (13 sections, valid tables). HR hallucination risk is shown but not added to the score | `backend/app/evaluation/metrics.py`, `readability.py` |
| Judge | `judge.rubric` / `judge.criterion` schemas and prompts. Quick makes 1 call, Standard 2, Deep 3. The budget is checked before any call. An unavailable judge or a spent budget skips the judge with a stated reason and never fails the run. The report is passed as data, with its `<report>` tags neutralised. Code-generated sections are not shown to the judge | `backend/app/evaluation/judge.py`, `backend/app/prompts/judge/` |
| Storage | Migration 0007 adds `evaluations` and `evaluation_metrics`, with `passed` indexed so failed checks are queryable. `reports.overall_score` and `cache_eligible` are set | `backend/app/db/models/evaluation.py`, `backend/migrations/versions/0007_evaluation.py` |
| Node | `persist → evaluate → END`. Replay-safe (a stored evaluation is not recomputed and the judge is not called again). A failure is stored as "Evaluation failed" and the run is not failed. The judge's usage is added to the run totals. Sends an `evaluation_ready` event | `backend/app/workflows/nodes/evaluate.py` |
| Reuse rule | Overall ≥ `CACHE_MIN_QUALITY` (75), G ≥ 0.8, safety passed, no claim contradicted by its own evidence, ≤ 2 unresolved claims, not budget-truncated | `backend/app/evaluation/eligibility.py` |
| API | `GET /reports/{id}/evaluation` and `GET /evaluations/{run_id}`, owner or admin only. Evidence checks are returned apart from the "model assessment" (with a notice); failed checks are listed. The owner of a withheld report can see why it was withheld | `backend/app/api/v1/evaluations.py` |
| Regression | 12 golden topics, 9 of them drafted by me, each with `must_cover`, `required_source_types` and `forbidden_claims` (left empty). `make eval-regression` writes `evals/results/<date>/report.md` with score deltas. The runner records score, band and failed checks; a `blocked` run counts as finished | `backend/evals/{regression,runner}.py`, `golden_topics.yaml`, `Makefile` |
| Calibration | `evals/calibration.py`: Spearman's ρ from a CSV of hand scores and judge scores (ties handled) | `backend/evals/calibration.py` |

## Tested

| Check | Result |
|---|---|
| `make test` | 602 passed, incl. the plan's formula, metric and reuse tests (`test_evaluation_scoring.py`, 38), judge (10), regression and calibration (6) |
| `make integration` | 86 passed. A Quick run through the graph is scored with all 8 metrics and the judge is called once. Replay does not call the judge again. A blocked report scores 0 with no judge call. API: judge results are under the model assessment, another user gets 404, the owner can see a withheld report's evaluation |
| Migration 0007 | upgrade → downgrade to 0006 → upgrade, on a throwaway database (dropped afterwards) |
| ruff, mypy strict | clean (129 files) |
| **Live** (run 61b19e4d, Standard, "Impact of Generative AI on Employment in India") | Evaluated end to end: 59, Low, labels "Judge skipped" and "Low confidence"; HR High; not reuse-eligible. G 0.44 and K 0 failed; C 1.0, F 1.0, Q 0.77, D 0.69 passed |

**The live run does not pass acceptance, and the evaluation says so correctly.** Its wall-clock budget was already
spent when it resumed, so the writer produced an evidence list instead of sections. That came from my manual repair
of the stuck run (next section): I marked it failed at repair time, so the ~40 minutes it sat orphaned still counted
against the clock. The fixed code records the failure when it happens, and resume then excludes that time. A fair
rerun needs fresh daily quota.

## Bugs found and fixed

- **A run could stay "running" forever** (found live, fixed in `de14caa`). With every model unavailable, the
  handler left the job for a retry. The queue then dead-lettered it on its third claim without running it, and
  nothing marked the run failed. Now the last delivery that runs ends the run (`llm_unavailable`, resumable), and a
  dead-lettered job's run is marked `worker_crashed`.
- The plan's worked example gives 83.29; the weighted sum is 0.8319, so 83.19. The test uses 83.19 (band Good
  either way).
- `1 − 0.9` is 0.0999… in floating point, so 90/100 supported claims would have been banded Low. The risk is now
  rounded before banding.

## Pending

- **`make eval-regression`** has not been run. Twelve Quick runs need more than one free-tier day.
- **Judge calibration** needs about ten hand-scored reports (plan Q16). Until then the judge's reliability is
  *unmeasured*, and the API labels its scores as a model's assessment.
- **Approve or edit the 9 drafted golden topics**, and add `forbidden_claims` where you know the field.
- F checks numbers and dates only, not named entities. Prometheus and Langfuse score export arrive in Phase 9.
- A Standard acceptance run that passes (≥ 8 sources, ≥ 80 % supported, all 13 sections) is still outstanding.

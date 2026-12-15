# ADR-0006: The semantic cache is private per user, uses pgvector, and checks named entities

- Status: accepted (builder's call, 2026-12-15). It implements plan P7 T7.4/T7.5. Shared scope (§14.4 "shared, only
  for public topics") is not built.

## Context

A cache hit skips planning, search, extraction and writing: about 25 LLM calls and 35k tokens on a Standard run,
which on free tiers is a large share of a day's quota. A wrong hit is worse than a miss: it serves a report about
the wrong question with no warning. Embedding similarity alone does not separate "employment in India" from
"employment in the US"; their embeddings are very close.

## Decision

- **Storage.** `semantic_cache_entries` in Postgres with an HNSW cosine index (pgvector is already the vector store;
  no new service). Valkey holds only an exact-repeat key per user, mode, versions and normalised query (L1). An L1
  key is never trusted alone: the entry it names is re-checked in SQL (owner, expiry, invalidation, versions, report
  still final and not deleted).
- **Scope.** Private only. Every query filters on `owner_user_id`. Another user's report is never a candidate, even
  for the same text.
- **Versions.** An entry serves only runs with the same pipeline version, prompt bundle hash, model-config hash and
  embedding model. Changing a prompt therefore invalidates the cache without a job.
- **Mode.** An entry serves its own mode and lighter ones (deep ⇒ standard ⇒ quick), never heavier.
- **Threshold.** A hit needs cosine similarity ≥ `CACHE_HIT_THRESHOLD` (0.93) among the top 5. 0.75 to 0.93 is
  logged as `near_miss` so the threshold can be calibrated later from real lookups.
- **Entity guard.** A hit also needs the same places, groups, organisations and dates (spaCy NER via ml-service
  `POST /entities`, reusing Presidio's loaded `en_core_web_sm` pipeline, so no extra model; years are also read
  from the text, so "FY2024" and "2024" agree). Conservative by design: "Indian employment" (group) and
  "employment in India" (place) differ, so that pair costs a full run instead of risking a wrong report. The small
  model mislabels some words (it tags "AI" as a place); a mislabel that appears in both queries still matches, and
  one that appears in only one turns a hit into a miss. What the guard cannot catch: an entity the model misses
  in both queries. Then the 0.93 similarity threshold is the only check.
- **What is stored.** Only reports the evaluator marks `cache_eligible`: overall score ≥ `CACHE_MIN_QUALITY` (75),
  grounding ≥ 0.8, safety gate passed, no claim contradicted by its own evidence, at most 2 unresolved claims and
  those disclosed.
- **Freshness.** Expiry by query class from `config/cache.yaml`: volatile (latest, prices, news, the current year)
  2 days, slow 14 days, static (history, definitions) 60 days.
- **On a hit** the `cache_lookup` node (first node of the graph) re-runs the output rails on the stored report,
  links the run (`cache_hit`, `served_from_report_id`), sends `cache_hit` and `report_ready`, and ends the run with
  no LLM call. Any lookup failure is a miss: the cache never blocks a run.
- **Audit.** Every lookup writes a `cache_lookups` row (decision, reason, top similarity), shown per user in
  `GET /cache/stats`.

## Consequences

- Forget-everything (`DELETE /memory`) deletes the user's entries, L1 keys and recent queries; reports stay until
  deleted one by one.
- Admins invalidate by user, all, or "not on the current versions" (`POST /admin/cache/invalidate`).
- Not built: shared scope, the 200-pair threshold calibration (no labelled pairs exist yet), retention jobs, and
  row-level security on the cache tables. The thresholds are spec defaults, not measured values.

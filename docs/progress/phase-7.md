# Phase 7: Memory and cache. Progress report (2026-12-15)

**Status: the semantic cache and short-term memory are built and tested against real Postgres, Valkey and
ml-service.** No live research run has been served from the cache yet: that needs a report scoring at least 75, and
the only live report so far scored 59. Long-term memory is not built. See *Pending*.

Design decision: [ADR-0006](../adr/0006-semantic-cache-private-with-entity-guard.md). The cache is private per
user. Entries live in pgvector. A hit needs similarity ≥ 0.93 and the same places, groups, organisations and dates.

## Implemented

| Area | What | Files |
|---|---|---|
| Entities | ml-service `POST /entities` returns (kind, text) for places, groups, organisations and dates. It reuses the spaCy pipeline Presidio already loads, so no new model. Presidio's label names (LOCATION, DATE_TIME…) are mapped back to the four kinds | `ml-service/app/{pii,main,schemas}.py` |
| Keys | Query normalisation (NFKC, case, punctuation). Entity signature (years are read from the text too, so "FY2024" = "2024"). Freshness class from `config/cache.yaml`: volatile 2 days, slow 14, static 60 | `backend/app/cache/keys.py`, `config/cache.yaml` |
| Storage | Migration 0008 adds `semantic_cache_entries` (HNSW cosine index, private scope, four version keys, mode rank, expiry, invalidation) and `cache_lookups` (one row per lookup: decision, reason, top similarity) | `backend/app/db/models/cache.py`, `backend/migrations/versions/0008_semantic_cache.py` |
| Lookup | Exact repeat (Valkey L1, re-checked in SQL), then top 5 by vector, filtered in SQL by owner, expiry, invalidation, versions, mode (deep serves standard and quick) and a final, undeleted report. Then the threshold and the entity guard. 0.75–0.93 is logged as `near_miss` | `backend/app/cache/semantic_cache.py` |
| Graph | `cache_lookup` is the first node. On a hit it re-runs the output rails on the stored report, links the run (`cache_hit`, `served_from_report_id`), sends `cache_hit` and `report_ready`, and ends with no LLM call. A lookup error counts as a miss. Follow-up runs skip the cache | `backend/app/workflows/nodes/cache.py`, `graph.py` |
| Store | The evaluate node stores a report only if it is `cache_eligible`. Storing is idempotent per run, and a failure is logged without failing the run | `backend/app/workflows/nodes/evaluate.py` |
| Short-term memory | The user's last 20 queries stay in Valkey for 7 days, written when a run is created | `backend/app/cache/recent.py`, `app/services/research.py` |
| API | `GET /memory/recent-queries`; `GET /cache/stats` (entries, reports served, 30-day lookups and hit rate); `DELETE /memory` (cache entries, L1 keys and recent queries; reports are kept); admin `POST /admin/cache/invalidate` (all, one user, or `stale_only`: not on the current versions). A served run's `report_id` is the earlier report, with `cache_hit: true` | `backend/app/api/v1/memory.py`, `research.py` |
| Fix | An unexpected error on the last delivery now ends the run (`internal_error`). Before, it waited for a third delivery that the queue dead-letters, which is the same bug as `de14caa` on a different path | `backend/app/workflows/runner.py` |

## Tested

| Check | Result |
|---|---|
| `make test` | 612 passed, including key normalisation, signatures (India ≠ US, FY2024 = 2024), freshness classes, version keys, cache config, and the unexpected-error path |
| `make integration` | 101 passed. Cache, on real pgvector and Valkey: paraphrase hit at 0.95; India vs US at similarity 1.0 is a miss on the entity guard; another year misses; another user misses; a changed prompt bundle, pipeline or model config misses; a deep entry serves quick and a quick entry does not serve deep; expired and invalidated entries miss; near miss at 0.86 is logged; an exact repeat hits with no embedding call; a withdrawn report is not served; forget removes entries and L1 keys. Graph: a second run of the same topic is served from the cache with 0 LLM calls and 0 fetches. API: recent queries are per user and forgotten, stats start empty, invalidate is admin-only |
| ml-service | 76 passed. The real spaCy model tells "India 2024" from "the United States" |
| Migration 0008 | upgrade → downgrade to 0007 → upgrade on a throwaway database (dropped afterwards). The live database is at 0008 |
| ruff, mypy strict | clean (backend 136 files, ml-service 10) |
| **Live** stack (`make up`) | All services healthy. The worker called `/entities` through the stack and got the right entities. `GET /cache/stats`, `GET /memory/recent-queries` and `POST /admin/cache/invalidate` answered 200 |

## Pending

- **Live cache hit.** Not shown yet. It needs a live report with overall ≥ 75, and that needs fresh daily quota (see
  Phase 6).
- **Thresholds are spec defaults (0.93 hit, 0.75 near miss), not measured.** The plan's calibration uses 200
  labelled query pairs, and none exist. `cache_lookups` records the similarities needed to calibrate later.
- **The entity guard depends on `en_core_web_sm`.** That model mislabels some words, which only causes extra misses.
  But if it misses an entity in both queries, only the similarity threshold separates them (ADR-0006).
- **Not built:**
  - Long-term memory (`memory_items`, planner hints) and user preferences.
  - Shared cache scope.
  - Follow-up runs that build on a parent.
  - Retention jobs: expired entries are never served, but they are not deleted yet.
  - Row-level security on the cache tables. Ownership is enforced in every query instead.
- Carried over from earlier phases: everything listed as pending in Phases 5 and 6.

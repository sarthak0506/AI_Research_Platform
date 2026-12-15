# 12 — Worked Example: "Impact of Generative AI on Employment in India"

> This walkthrough traces one **Standard** run through every component.
> **All counts, scores, IDs and `<placeholders>` are illustrative.** They show the *shape* of the data, not research
> results. No statistic or source below is a claim about the real world. Real values come from the real run.

---

## 0. Overview

```mermaid
sequenceDiagram
  autonumber
  actor U as User
  participant A as api
  participant M as ml-service
  participant W as worker
  participant G as gateway
  participant S as web + academic APIs
  participant P as postgres
  U->>A: topic + Standard mode
  A->>M: input rails (allow)
  A->>P: research_run queued
  W->>P: cache + memory lookup (near-miss, 3 memory items)
  W->>G: plan → 5 sub-questions, 15 queries
  W->>S: 5 parallel search branches, 30 fetches
  W->>M: rails on chunks (1 quarantined), embeddings
  W->>G: 7 extraction calls → 64 findings
  W->>G: 2 synthesis calls → 1 conflict, 1 gap
  W->>G: 5 writer calls → draft v1
  W->>M: NLI on 46 claims
  W->>G: 1 verify call (ambiguous claims)
  W->>S: targeted search for gap → 2 new sources
  W->>G: 2 extraction + 2 revision calls → draft v2
  W->>M: NLI re-check (support 0.91)
  W->>G: 2 judge calls + 1 moderation call
  W->>P: report, claims, evaluation, LTM, cache entry
  W-->>U: SSE completed_with_warnings (1 unresolved claim)
```

---

## 1. Submission (frontend → API)

The user types the topic on `/app/research/new`, picks **Standard** and leaves "review plan" off.

```http
POST /api/v1/research
Authorization: Bearer <access token>
Idempotency-Key: 6f0c…

{ "topic": "Impact of Generative AI on Employment in India", "mode": "standard" }
```

**API edge (L0):** JWT valid → role `user`; rate limit OK; daily quota check: the Standard estimate (~110 k
tokens) fits the user's remaining quota and the global per-model quota mirror; body validated.

## 2. Input guardrails (API → ml-service, synchronous)

| Check | Result (illustrative) |
|---|---|
| Unicode normalisation | unchanged |
| Secret scan | none |
| Presidio PII (incl. Aadhaar/PAN recognisers) | none, so the topic is stored as-is |
| Injection/jailbreak signatures + classifier | score `0.02`, allow |
| NeMo self-check / topic policy (`rails_check` alias, 1 small call) | "labour-economics research", allow |

Nothing is blocked, so no `guardrail_events` row is written (only flags/blocks are logged).

## 3. Run creation, queue, progress stream

- `research_runs` row: `id = r-7c1e…` (also the LangGraph `thread_id`), `status = queued`, `trace_id = t-91ab…`,
  `config_snapshot` (Standard limits, aliases, `pipeline_version = 1`, prompt bundle hash, model-config hash).
- `XADD jobs:research {run_id: r-7c1e…}` → `202 {run_id, events_url}`.
- The browser opens `GET /research/r-7c1e…/events` (SSE) and renders the pipeline view.

## 4. Worker picks up the job → `cache_lookup`

1. Normalised query → L1 hash `cache:l1:…` → **miss**.
2. ml-service embeds the query (bge-small, 384-d).
3. pgvector top-5 over the **user's own** non-expired entries with matching versions. The best entry is an earlier
   run by this user, *"AI and IT sector jobs in India"*, similarity `0.86` < `T_hit 0.93` → **miss**.
4. Entity signature of the new query: `{GPE: [India], topic: [employment], tech: [generative AI], time: []}`.
5. `cache_lookups` row: `decision = near_miss`, `top_similarity = 0.86`. SSE: `node_completed cache_lookup (miss)`.

## 5. `memory_retrieval` (STM + LTM)

- **STM:** `stm:recent:{user}` shows the earlier IT-jobs query 5 days ago (useful for follow-ups, not needed here).
- **LTM:** three items with similarity 0.78–0.84: that run's `report_summary` and two `verified_finding`s, each with
  its original source URLs.
- `memory_context` (≈ 600 tokens) is passed to the planner as *hints* and to the writer as *background*. The two prior
  source URLs are added as **candidate URLs** to re-fetch, so they can only be cited after being re-verified in this run.

## 6. Search agent: `plan_research` (alias `planner` → gpt-oss-120b, 1 call, ~2.5 k tokens)

**Receives:** masked topic, mode limits, memory hints. **Never receives web text.**
**Produces** (`ResearchPlan`, validated JSON):

```json
{
  "intent": "analytical overview",
  "scope": { "geography": "India", "timeframe": "recent years to present", "audience": "general professional" },
  "sub_questions": [
    { "id": "sq-1", "q": "How widely are Indian organisations adopting generative AI, and in which sectors?" },
    { "id": "sq-2", "q": "Which occupations and sectors in India are most exposed to generative AI?" },
    { "id": "sq-3", "q": "What evidence exists on job displacement versus job creation or augmentation?" },
    { "id": "sq-4", "q": "How do effects differ by skill level, gender and formal versus informal work?" },
    { "id": "sq-5", "q": "What policy, skilling and industry responses exist, and what do forecasts say?" }
  ],
  "queries": { "sq-2": ["generative AI occupational exposure India", "GenAI impact IT services BPM jobs India", "ILO generative AI exposure developing economies"] },
  "source_needs": ["government statistics", "intergovernmental", "industry bodies", "peer-reviewed / preprints", "reputable news"]
}
```
Stored in `research_runs.plan` and `sub_questions`; checkpoint written; SSE `plan ready: 5 sub-questions`.

## 7. Search agent: `search_subquestion` ×5 in parallel (`Send`)

Per branch, e.g. **sq-2**:
1. SearXNG JSON for 3 queries → 40 results. OpenAlex + arXiv → 15 works. Total after URL canonicalisation and de-dupe: 38.
2. Snippet relevance (embeddings) → top 10 to fetch.
3. **URL policy:** one result is an IP-literal URL → refused (`guardrail_event`, stage `tool`). One host's robots.txt disallows → skipped.
4. Fetch (SSRF-safe, pinned IP, 5 MB cap) → trafilatura / pypdf extraction → chunking (~400 tokens) → ml-service:
   - **Retrieved-content rails:** one blog chunk contains hidden text addressed to "AI assistants" telling them to
     promote a product → classifier `0.97` → **quarantined** (`guardrail_events`: stage `retrieved`, action `quarantine`).
     It is never shown to an LLM.
   - Embeddings for the remaining chunks.
5. Rows written: `sources`, `source_chunks` (with `injection_score`, `quarantined`), `run_sources`.

Across all branches (illustrative): 31 candidate sources, 30 pages fetched, 1 chunk quarantined, ~400 chunks embedded.

## 8. Search agent: `rank_and_select`

Global de-dupe, credibility scoring (§5.1.1), relevance, MMR diversity (≤ 2 per domain):

| Kind of source (illustrative) | Type | Credibility | Selected |
|---|---|---|---|
| National statistics office labour-force survey report | government statistics (tier 1) | 0.90 | ✅ |
| ILO working paper on GenAI occupational exposure | intergovernmental (tier 1) | 0.88 | ✅ |
| Industry body report on IT/BPM workforce | industry (tier 2) | 0.74 | ✅ |
| arXiv preprint on LLM exposure of Indian occupations | preprint (tier 1, preprint flag) | 0.66 | ✅ |
| National business newspaper article on hiring trends | news (tier 3) | 0.56 | ✅ |
| SEO listicle | blog (tier 4) | 0.28 | ❌ |

**Output:** `EvidencePack` with 12 selected sources (`S1…S12`) and the top chunk IDs per sub-question. **State holds
IDs, not text.**

## 9. Summarization agent: `summarize` (alias `extractor` → gpt-oss-20b, 7 calls, ~40 k tokens)

**Receives:** chunk texts loaded from Postgres, wrapped in spotlight delimiters, packed ≤ ~6 k input tokens per call.
**Produces** `Finding`s:

```json
{
  "finding_id": "f-17", "sq_id": "sq-2", "kind": "statistic",
  "statement": "Source S4 reports that <X>% of surveyed IT/BPM firms had GenAI tools in production by <year>.",
  "quote": "<verbatim sentence copied from chunk c-4-07>",
  "source_id": "S4", "chunk_id": "c-4-07",
  "numbers": [{ "value": "<X>", "unit": "%", "year": "<year>" }]
}
```
**Quote validation:** 64 findings proposed, **1 dropped** because its quote did not appear in the chunk (the model
paraphrased). Logged as a metric. `findings` rows written.

## 10. Summarization agent: `synthesize` (alias `synthesizer`, 2 calls, ~9 k tokens)

- Near-duplicate findings clustered (64 → 51 distinct).
- **Conflict:** S2 and S7 give different magnitudes for "jobs affected". The numeric comparison flags it; the LLM confirms
  they measure different things (*exposure* vs *displacement*). Recorded as a `Conflict` that the report must present.
- **Gap:** sq-4 (gender / informal work) has only one supported finding from one domain, so it is marked `gap`.

## 11. Writing agent: `write_report` (alias `writer` → gpt-oss-120b, 5 calls, ~28 k tokens)

**Receives:** plan, digest, memory background, preferences. **Produces** `ReportDraft` v1 with claims that reference
finding IDs, e.g.

```json
{ "claim_id": "k-3-2", "kind": "factual",
  "text": "Exposure to generative AI appears highest in IT services and business process management roles.",
  "finding_ids": ["f-17", "f-22"] }
```
Plus a comparison table (*sector · exposure · direction of effect · evidence*), each cell carrying finding IDs.
**Methodology** and **References** are generated deterministically from run data. The writer writes no URLs.

## 12. Verification agent: `verify` (NLI local + alias `verifier`, 1 call)

| Step | Result (illustrative) |
|---|---|
| Structural | 46 factual claims; 1 "connective" sentence contained a number → re-classified factual, uncited → `citation_invalid` |
| Quote integrity | all cited quotes found |
| NLI (ml-service) | 38 entailed (≥ 0.75), 5 ambiguous, 2 unsupported, 1 contradicted |
| Numeric check | 1 claim says "`<X>` lakh" where the evidence says "`<X>` million" → unit mismatch |
| LLM check (5 ambiguous, 1 batched call) | 3 supported, 2 partially supported |
| Issues | `research_gap` (sq-4, with 2 suggested queries) · `writing_issue` ×3 (unit mismatch, overclaim, uncited number) · `contradiction` (present both sides) |

`route_after_verify` → gaps exist and `search_loops 0 < 1` → **`targeted_search`**.

## 13. Loop: targeted search → summarize → revise → re-verify

- `targeted_search` (1 planner call) runs the gap queries → 2 new sources (e.g. a government survey release and an
  academic paper on informal-sector work) → rails → embeddings → `rank_and_select` (incremental).
- `summarize` (2 calls) → 7 new findings; `synthesize` updates sq-4 to `partial`.
- `write_report` in **revision mode** (2 calls) rewrites only the affected sections and fixes the 3 writing issues.
- `verify` again: support rate **0.91**. One claim about informal-sector impact is still unsupported, and search loops
  are exhausted, so it is rendered with an **"Unverified"** badge and listed under *Limitations & unresolved claims*.
- Route → `evaluate`. Run will end as `completed_with_warnings`.

## 14. `evaluate` (deterministic + DeepEval judge, 2 judge calls)

| Metric | Score (illustrative) | Weight |
|---|---|---|
| G grounding | 0.84 | 25 |
| C citation correctness | 0.93 | 15 |
| F factual consistency | 0.90 | 10 |
| K completeness (coverage 4/5 = 0.8 · judge 0.6) | 0.72 | 12 |
| Q source quality | 0.76 | 10 |
| R relevance (judge) | 0.82 | 10 |
| H coherence (judge) | 0.80 | 10 |
| D readability & structure | 0.85 | 8 |
| **Overall** | **83 / 100 → "Good"** | |
| Hallucination risk | Low (0.09) | indicator |
| Safety | pending output guard | gate |

`evaluations` + `evaluation_metrics` rows; Langfuse scores attached to trace `t-91ab…`.

## 15. `output_guard`

Presidio on the Markdown: no personal data. Secrets: none. Markdown sanitiser: links only to stored source URLs.
Moderation (`moderator` alias, 1 call on the summary + condensed body): allow. Decision: **allow**.

## 16. `persist`

- `reports` (v1 final), `claims` (with verdicts/confidence), `report_exports` created on first download.
- **Gates (§17.5):** score 83 ≥ 75 · G 0.84 ≥ 0.8 · safe · no claim contradicted by its own evidence → **eligible**:
  - `semantic_cache_entries`: private scope, freshness `slow` (14 days), entity signature `{GPE: India, …}`.
  - `memory_items`: 1 `report_summary` + 30 `verified_finding`s (confidence ≥ Medium) + the query.
- STM: query appended to `stm:recent:{user}`.
- `research_runs`: `status = completed_with_warnings`, usage totals, `fallback_used = false`.
- SSE `run_completed`; the UI switches to the report tab.

**Usage for this run (illustrative):** about 25 LLM calls, ~118 k tokens (slightly above the Standard estimate because
of the gap loop), est. paid-tier cost ≈ $0.05, wall-clock ≈ 9 min on Groq.

## 17. What the user sees

- Executive summary with citation chips `[1]`, `[4]`. Hovering shows the exact quote, source title, publisher, date and
  claim confidence (High / Medium / Low / Unverified).
- All 13 canonical sections (§5.3), including *Conflicting evidence* (exposure vs displacement estimates explained) and *Limitations & unresolved claims*.
- Quality card: **83 · Good**. Split shown as *Evidence checks* vs *Model assessment (not proof of accuracy)*.
- Sources panel: 14 sources (12 initial + 2 allowed for the gap loop) with type and credibility; 1 quarantined chunk noted under "content excluded for safety".
- Downloads: PDF, DOCX, Markdown (same citations and references).
- Suggested follow-ups, e.g. *"How are Indian women in IT and BPM roles affected?"*

## 18. Observability during the run

- **Langfuse:** one trace `t-91ab…`; spans per node (`plan_research`, 5× `search_subquestion`, …); 24 generations with
  token usage and latency (content masked); evaluation scores attached.
- **Prometheus/Grafana:** `research_runs_total{mode="standard",status="completed_with_warnings"}`,
  `llm_tokens_total{alias=…}`, `guardrail_events_total{stage="retrieved",action="quarantine"}`,
  `cache_lookups_total{decision="near_miss"}`, run-duration histogram.
- **Admin dashboard:** run in "recent runs"; agent timeline; gateway panel shows Groq quota consumed.

## 19. Afterwards

| Event | What happens |
|---|---|
| Follow-up "What about women workers?" | Child run (Quick) with `parent_run_id`; reuses the parent's evidence pack + STM; targeted search only for the new angle |
| Same user, 3 days later: "How is generative AI affecting jobs in India?" | Similarity 0.95 ≥ 0.93, entity guard ✓ (India), versions ✓, fresh ✓ → **cache hit** in ~1 s; output rails re-run; new run linked to the cached report |
| Same question but "…in the United States" | High similarity but GPE mismatch → **miss** → full run |
| A different user asks the identical question | Private scope → **miss** (unless shared cache was enabled and the creator opted in) |
| Prompt bundle changes next week | Version filter → old entry ineligible → fresh run |
| User clicks "Forget everything" | LTM items, cache entries and STM keys deleted; audit-log entry written |

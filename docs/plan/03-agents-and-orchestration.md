# 03 — Agents, Communication & LangGraph Orchestration

> Covers plan sections **5** (agent responsibilities) and **6** (agent communication & shared state), plus the
> LangGraph mechanics required in requirement §2 (retries, timeouts, checkpointing, HITL, cancel/resume, budgets).
> API names verified against `langgraph` **1.3.3** and `langgraph-checkpoint-postgres` **3.3.0** (Dec 2026).

---

## 5. Responsibilities of Every Agent

Each agent is a small set of LangGraph nodes plus typed inputs/outputs. "LLM alias" refers to the per-agent model
aliases in `config/llm.yaml` (§15). Every LLM call returns JSON that is validated against a Pydantic model; one
repair retry is allowed, then the node fails over to the fallback alias.

### 5.1 Agent 1 — Research / Search Agent

| Aspect | Design |
|---|---|
| Nodes | `plan_research`, `search_subquestion` (fan-out ×N), `rank_and_select`, `targeted_search` |
| Reads | `topic` (masked), `mode`, `memory_context`, `config`, and, on loops, `verification.issues[type=research_gap]` |
| Writes | `plan`, `sources` (via reducer), `evidence` |
| LLM alias | `planner` (1 call: intent, scope, sub-questions, queries, source-type needs), `planner` again in `targeted_search` (≤ 1 call per loop) |
| Tools (allow-listed) | `web_search` (SearXNG JSON), `academic_search` (arXiv, OpenAlex, Semantic Scholar, Crossref), `fetch_url` (SSRF-safe), `extract` (trafilatura / pypdf), `chunk_embed` (ml-service) |
| Deterministic work | URL canonicalisation (strip tracking params/fragments, lowercase host); de-duplication by canonical URL + content hash + near-duplicate embedding check; credibility scoring (§5.1.1); relevance = embedding similarity of chunks to sub-question; diversity = MMR with max 2–3 sources per domain; recency weighting |
| Trust boundary | Never sees fetched page text in an LLM prompt. Its LLM only sees the user topic, the plan and verifier gap descriptions. Fetched text is stored as `untrusted` and passed through **retrieved-content rails** before anyone reads it |
| Output contract | `EvidencePack{sub_questions[], sources[SourceRef], chunks_by_subq{sq_id: [ChunkRef]}}`, where `SourceRef{source_id, url, title, publisher, domain, published_at, source_type, credibility, relevance, rank}` |
| Limits | Max queries / sub-question, max pages fetched, max bytes/page (5 MB), per-domain politeness delay, robots.txt respected, wall-clock per branch |

**5.1.1 Credibility score (0–1, heuristic, documented as such)**
`0.35·domain_tier + 0.20·source_type + 0.15·recency + 0.15·citation_signal + 0.15·page_quality`
- `domain_tier`: YAML tiers, e.g. tier 1 = government statistics/regulators (`*.gov.in`, `mospi.gov.in`, `rbi.org.in`),
  intergovernmental bodies (`ilo.org`, `worldbank.org`, `oecd.org`, `imf.org`), peer-reviewed publishers, `arxiv.org` (with a
  *preprint* flag). Tier 2 = established research institutes and industry bodies. Tier 3 = reputable news. Tier 4 = blogs/unknown.
- `citation_signal`: OpenAlex / Semantic Scholar citation counts (papers only, log-scaled).
- `page_quality`: has author, has date, extraction length, not a listing/SEO page.
This is a **ranking aid, not a truth signal**. The UI shows it as "source quality".

### 5.2 Agent 2 — Summarization Agent

| Aspect | Design |
|---|---|
| Nodes | `summarize` (map over evidence batches via `Send`), `synthesize` (reduce) |
| Reads | `plan`, `evidence` (chunk IDs → text loaded from Postgres inside the node) |
| Writes | `findings` (via reducer), `digest` |
| LLM alias | `extractor` (map: one call per batch), `synthesizer` (reduce: 1 call per sub-question group, conflicts batched) |
| Token management | Only top-k relevant chunks per (sub-question, source); batches packed to `min(model_context, TPM_limit) − max_output − safety margin`; token counting with a tokenizer approximation plus 10 % margin; long PDFs are never sent whole (map-reduce) |
| Output contract | `Finding{finding_id, sq_id, statement, kind: fact\|statistic\|forecast\|opinion\|definition, quote, source_id, chunk_id, numbers[{value, unit, year}], entities[], time_context}` |
| Anti-hallucination | `quote` **must be a verbatim span of the cited chunk** (normalised fuzzy match ≥ 0.92); failures are dropped and counted. Statistics must have their number present in the quote |
| Synthesis | Cluster near-duplicate findings (embedding similarity) and keep the best-sourced; detect conflicts (same metric/entity, different values or opposite direction); deterministic numeric comparison first, one LLM call to confirm ambiguous pairs; mark gaps (sub-questions with < 2 supported findings or a single domain) |
| Output | `FindingsDigest{by_sq{sq_id: {key_findings[], conflicts[Conflict], gaps[]}}}` |
| Trust boundary | Reads untrusted text **only inside spotlighted delimiters** (§16); has **no tools**; output schema has no free-form "instructions" field |

### 5.3 Agent 3 — Writing Agent

| Aspect | Design |
|---|---|
| Nodes | `write_report` (initial and revision modes) |
| Reads | `plan`, `digest`, `memory_context` (background only), user preferences (tone, length), `verification.issues[type=writing_issue]` on revision |
| Writes | `draft`, `draft_version` |
| LLM alias | `writer` |
| Call plan (fits ~8 k TPM per call) | ① outline + key findings, ② introduction + objectives, ③ detailed analysis + comparison tables, ④ advantages/limitations + challenges + future opportunities, ⑤ conclusion + executive summary (written last, from the draft). Revision rewrites **only affected sections** |
| Deterministic sections | **Methodology** (from run metadata: providers, dates, counts, models, limits), **References** (from `sources` table), **Limitations & unresolved claims** (from verifier), **Conflicting evidence** (from digest) |
| **Canonical report structure** (title + 13 sections, always present, in this order) | 1 Executive summary (LLM) · 2 Introduction (LLM) · 3 Research objectives (LLM, from plan) · 4 Research methodology (**deterministic**) · 5 Key findings (LLM) · 6 Detailed analysis incl. comparison tables where applicable (LLM) · 7 Advantages and limitations (LLM) · 8 Challenges (LLM) · 9 Future opportunities (LLM) · 10 Conflicting evidence (**deterministic** from digest conflicts; "No material conflicts found" if none) · 11 Limitations & unresolved claims (**deterministic** from verifier) · 12 Conclusion (LLM) · 13 References (**deterministic**). This list is the single source for writer prompts, renderer, exports and the structure metric |
| Output contract | `ReportDraft{title, sections[Section{key, heading, blocks[Paragraph{claims[Claim{claim_id, text, finding_ids[], kind: factual\|connective}]} \| Table{columns, rows[cells{text, finding_ids[]}]}]}]}` |
| Rules enforced in code | Factual claims must cite ≥ 1 existing `finding_id`; LLM output may not contain URLs (stripped and flagged); memory items can inspire structure but **cannot be cited** unless their original source is in this run's evidence |
| Export | Renderer turns the draft into Markdown (numbered citations `[n]` mapped from finding → source), then PDF (WeasyPrint) and DOCX (python-docx) |

### 5.4 Agent 4 — Verification Agent

| Aspect | Design |
|---|---|
| Nodes | `verify`, and the conditional edge `route_after_verify` |
| Reads | `draft`, `findings`, `evidence`, chunk texts |
| Writes | `verification`, `loops` |
| LLM alias | `verifier` (only for ambiguous claims, batched ≤ 10 claims/call) |
| Checks, in order | 1. **Structural**: every factual claim has a citation; all IDs resolve (deterministic). 2. **Quote integrity**: cited finding quotes exist in stored chunks (deterministic). 3. **Entailment**: local NLI cross-encoder, premise = cited quote ± context window, hypothesis = claim → `p_entail`, `p_contradict`. 4. **Numeric/entity consistency**: numbers, years, percentages and units in the claim must match the evidence (handles Indian units such as lakh/crore). 5. **LLM check** for the ambiguous zone (e.g. 0.35 ≤ p_entail < 0.75 or unit conversions). 6. **Cross-claim contradictions** between claims sharing entities. 7. **Coverage**: plan sub-questions with no supported claim |
| Claim verdicts | `supported`, `partially_supported`, `unsupported`, `contradicted`, `citation_invalid` + confidence (§17.4) |
| Issue typing | `research_gap` (no evidence exists, so it proposes gap queries) · `writing_issue` (evidence exists but the claim overstates, misattributes or mis-cites) · `contradiction` (sources disagree, so both must be presented) · `citation_invalid` |
| Routing | `research_gap` and `search_loops < max` → `targeted_search`; else any of `writing_issue` / `citation_invalid` / `contradiction` and `write_loops < max` → `write_report` (revise: fix wording or citation, or present both sides of a source conflict); else → `evaluate` |
| Disclosure | When loops are exhausted, still-unsupported claims are either removed in a final deterministic pass or rendered with an **"Unverified"** badge, and listed in *Limitations & unresolved claims*. Run status becomes `completed_with_warnings` |

### 5.5 Supporting (non-agent) nodes

| Node | Purpose |
|---|---|
| `cache_lookup` | Embed the masked topic; L1 exact hash; pgvector similarity with eligibility filters (§14) |
| `memory_retrieval` | STM (session context, last queries for follow-ups) + LTM related items and preferences |
| `evaluate` | Deterministic metrics + LLM-judge rubric (DeepEval) → scores (§17) |
| `output_guard` | Output rails: PII masking, moderation, secret filter, URL allow-list, grounding gate (§16) |
| `persist` | Save report/claims/eval; gated LTM + cache writes; STM update; final event |

---

## 6. Agent Communication & Shared State Design

### 6.1 Communication model

Agents **do not message each other directly**. They communicate through a **typed shared state** (blackboard
pattern) owned by LangGraph, with **large artefacts stored by reference** in Postgres. Each node reads only the keys
it needs and returns a partial update. Reducers merge parallel branches. This gives:

- deterministic, inspectable hand-offs (every state version is checkpointed and replayable);
- small checkpoints (IDs and short quotes in state; page text and chunks in `source_chunks`);
- explicit routing decisions in code (`route_after_verify`), not "agent chat".

### 6.2 Data hand-offs

```mermaid
flowchart LR
  T["topic + mode<br/>(masked)"] --> SA["Search agent"]
  MEM["memory_context<br/>STM + LTM"] --> SA
  SA -->|"EvidencePack<br/>sources + chunk ids"| SU["Summarization agent"]
  SU -->|"Findings + FindingsDigest<br/>quotes, conflicts, gaps"| WR["Writing agent"]
  MEM -->|"background only"| WR
  WR -->|"ReportDraft<br/>claims → finding ids"| VE["Verification agent"]
  VE -->|"research_gap issues<br/>+ gap queries"| SA
  VE -->|"writing_issue list<br/>per section"| WR
  VE -->|"VerificationResult"| EV["evaluate → output_guard → persist"]
```

| From → To | Payload | Size control |
|---|---|---|
| API → graph | `run_id, user_id, trace_id, topic (masked), mode, config snapshot` | small |
| cache/memory → Search, Writer | `MemoryContext{session_summary, recent_queries[], related_items[{text, similarity, origin_run_id, source_urls}], preferences}` | top-k ≤ 5 items, truncated |
| Search → Summarizer | `EvidencePack` (IDs, metadata, relevance) | chunk text **not** in state |
| Summarizer → Writer | `FindingsDigest` + `findings` | quotes ≤ 300 chars |
| Writer → Verifier | `ReportDraft` | ~10–20 kB JSON |
| Verifier → Search | `Issue{type=research_gap, sq_id, description, suggested_queries[]}` | ≤ 5 issues |
| Verifier → Writer | `Issue{type=writing_issue, claim_id, section_key, problem, evidence_finding_ids[]}` | per section |
| Verifier → Evaluate | `VerificationResult{claims[ClaimVerdict], support_rate, issues, unresolved[]}` | |

### 6.3 Shared state (typed)

```python
# backend/app/workflows/state.py (planned)
class ResearchState(TypedDict, total=False):
    # identity and immutable config
    run_id: str; user_id: str; trace_id: str
    topic: str                                   # already PII-masked by input rails
    mode: Literal["quick", "standard", "deep"]
    config: RunConfig                            # limits, model aliases, prompt/pipeline versions
    # cache and memory
    cache: CacheDecision | None
    memory_context: MemoryContext | None
    # search agent
    plan: ResearchPlan | None
    sources: Annotated[list[SourceRef], merge_sources]      # dedupe by canonical URL across branches
    evidence: EvidencePack | None
    # summarization agent
    findings: Annotated[list[Finding], merge_findings]      # dedupe by finding_id
    digest: FindingsDigest | None
    # writing agent
    draft: ReportDraft | None
    draft_version: int
    # verification agent
    verification: VerificationResult | None
    loops: LoopCounters                                      # search_loops, write_loops
    # evaluation, guard, finalisation
    evaluation: EvaluationResult | None
    output_decision: GuardDecision | None
    report_id: str | None
    # cross-cutting
    budget: Annotated[BudgetLedger, add_usage]               # tokens/calls per alias, wall-clock
    warnings: Annotated[list[RunWarning], operator.add]      # fallback used, truncated, quarantined chunks
    status: RunStatus
```

All nested types are Pydantic v2 models (serialised by the checkpointer's JSON+ serializer). Target checkpoint
size: < 200 kB per step.

| State key | Written by | Read by |
|---|---|---|
| `cache` | cache_lookup | router, persist |
| `memory_context` | memory_retrieval | plan_research, write_report |
| `plan` | plan_research (+ HITL edits) | search, summarize, verify, evaluate |
| `sources`, `evidence` | search_subquestion, rank_and_select, targeted_search | summarize, write (references), verify, evaluate |
| `findings`, `digest` | summarize, synthesize | write_report, verify, evaluate |
| `draft` | write_report | verify, evaluate, output_guard, persist |
| `verification`, `loops` | verify | router, write_report (revise), targeted_search, evaluate |
| `evaluation` | evaluate | output_guard, persist |
| `budget`, `warnings` | every node | every node, persist, UI |

### 6.4 LangGraph mechanics

| Requirement | Implementation |
|---|---|
| **Checkpointing / persistence** | `AsyncPostgresSaver` (psycopg 3 pool, `autocommit=True, prepare_threshold=0, row_factory=dict_row`), tables in schema `langgraph`, `setup()` run by the migrate job. `thread_id = run_id`. `durability="sync"` (steps are seconds long, so the overhead is negligible and crash safety is maximal). |
| **Conditional routing** | `add_conditional_edges("verify", route_after_verify, {...})`; `cache_lookup` → hit/miss; HITL gates. |
| **Parallel research** | `Send("search_subquestion", {...})` per sub-question; `Send("summarize", batch)` per evidence batch. **Concurrency is limited by a per-alias async semaphore and the quota manager**, because the binding limit is Groq tokens per minute, not CPU. Fetching/extraction is I/O-parallel (bounded, per-domain politeness). |
| **Retry policies** | `RetryPolicy(max_attempts=3, initial_interval=1.0, backoff_factor=2.0, max_interval=30, jitter=True, retry_on=TransientError)` on I/O nodes. LLM-level retries/fallback are in the gateway + `app/llm` client (429 → honour `retry-after`; long waits → fallback alias). Non-transient errors are not retried. |
| **Timeouts** | Per node: `TimeoutPolicy(run_timeout=…)` (async nodes; CPU-bound work runs in ml-service, so cancellation works). Per call: HTTP timeouts (gateway, fetcher, ml-service). Per run: wall-clock limit by mode, checked at every node boundary. |
| **Max execution limits** | `recursion_limit` derived from mode; loop counters; max sources/fetches/claims; max LLM calls per run. |
| **Token & cost budgets** | `BudgetLedger` in state + Valkey counters (`budget:user:{id}:{date}`, `quota:model:{alias}:{date}`). Pre-call estimate → if the call would exceed the run budget, the node takes its **degraded path** (e.g. skip LLM-judge, fewer verify loops) and records a `budget_warning`. Cost estimates use a configurable price table (Groq paid prices, for "what this would cost" display). |
| **Structured outputs** | Pydantic models → JSON Schema sent as `response_format` (`json_schema`, strict where the model supports it) → validated again in the app → 1 repair attempt → fallback alias → node error. |
| **Human-in-the-loop** | `interrupt({"type": "plan_approval", "plan": …})` and optional `interrupt({"type": "final_review", …})`. Run goes `awaiting_input`. `POST /research/{id}/resume {decision, edits}` enqueues a resume job; worker calls `graph.ainvoke(Command(resume=payload), config)`. |
| **Real-time progress** | `graph.astream(…, stream_mode=["updates", "custom"])`; nodes emit fine-grained events via `get_stream_writer()`; worker relays to Valkey `run:{id}:events`; API serves SSE. |
| **Cancellation** | `POST /research/{id}/cancel` sets `run:{id}:cancel` + DB `cancelling`. Nodes call `ensure_not_cancelled()` before every LLM/tool call and raise `RunCancelled`. Last completed checkpoint remains. |
| **Resumption** | `POST /research/{id}/resume` on `failed`/`cancelled`/`awaiting_input` re-enqueues; worker runs `ainvoke(None, config)` (or `Command(resume=…)` for interrupts) on the same `thread_id`, continuing from the last checkpoint. |
| **Failure recovery (worker crash)** | Job stays pending in the consumer group. Worker heartbeats by re-`XCLAIM`ing its own message every 30 s. A reaper `XAUTOCLAIM`s messages idle > 120 s and resumes from checkpoint. When a job's delivery count reaches `JOB_MAX_DELIVERIES` (default 3), it moves to the dead-letter stream `jobs:research:dlq` and the run becomes `failed`. |
| **Job lifecycle across interrupts** | When the graph hits an `interrupt`, the worker commits the checkpoint, sets the run to `awaiting_input` and **`XACK`s the job**, so no worker is held while a human decides. `POST /resume` adds a **new** stream entry `{run_id, kind: "resume", payload}`. The reaper ignores runs in `awaiting_input` because they have no pending entry. Unanswered interrupts expire after 7 days (run → `cancelled`, still resumable while the checkpoint is retained). Cancel and failure-resume use the same `kind: "resume"` entry. |
| **Idempotent side effects** | Deterministic IDs (`uuid5(run_id, node, key)`) + `INSERT … ON CONFLICT DO NOTHING/UPDATE`, so a replayed step never duplicates rows. |

### 6.5 Routing logic (pseudo-code)

```python
def route_after_verify(state: ResearchState) -> str:
    v, loops, lim = state["verification"], state["loops"], state["config"].limits
    if budget_exhausted(state):
        return "evaluate"                      # finalise with disclosure
    gaps = [i for i in v.issues if i.type == "research_gap"]
    writing = [i for i in v.issues if i.type in ("writing_issue", "citation_invalid", "contradiction")]
    if gaps and loops.search < lim.max_search_loops:
        return "targeted_search"
    if writing and loops.write < lim.max_write_loops:
        return "write_report"
    return "evaluate"
```

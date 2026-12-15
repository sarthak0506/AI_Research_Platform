# Research workflow

One research run is one LangGraph graph (`backend/app/workflows/graph.py`), run by a worker. Each
node's output is checkpointed in Postgres (schema `langgraph`). A restarted or replacement worker
therefore continues from the last finished node. Nodes that only fetch data retry by themselves.

## The graph

```
START
  │
cache_lookup ──(private cache hit: the user's own earlier report)──> END
  │
plan_research          planner: 3 / 5 / 8 sub-questions and their search queries
  │
approve_plan           waits for the user when plan approval is on (run status: awaiting_input)
  │
  ├──> search_subquestion × N     one branch per sub-question, in parallel, each with its share
  │                               of the mode's page budget: search, fetch, extract, chunk, embed
rank_and_select        top chunks per sub-question (embedding similarity, source quality),
  │                    packed into batches that fit the extractor's input budget
  ├──> summarize × M              one extraction branch per batch: findings with exact quotes
synthesize             findings → per-sub-question answers, conflicts, and gaps
  │
write_report  <────────┐          the 13-section report; every factual sentence cites findings
  │                    │ (writer-fixable issues, up to the mode's limit)
verify ────────────────┤
  │                    │ (a research gap, up to the mode's limit)
  │              targeted_search ──> search_subquestion (thin sub-questions only) ──> rank_and_select
  │
persist                removes still-unsupported claims, then saves report, claims, sources
  │
evaluate               scores: rule checks plus an LLM judge (the judge is not proof of accuracy)
  │
END
```

The verifier's seven checks are described in [architecture.md](architecture.md#untrusted-content)
and at the top of `backend/app/agents/verifier_agent.py`.

## Modes

From `config/research_modes.yaml`. The numbers are limits, not targets.

| | Quick | Standard | Deep |
|---|---|---|---|
| Sub-questions | 3 | 5 | 8 |
| Pages fetched (max) | 12 | 30 | 60 |
| Sources cited (initial cap) | 6 | 12 | 24 |
| Verify → search loops | 0 | 1 | 2 |
| Verify → writer loops | 1 | 2 | 2 |
| Plan approval | off | optional | on by default |
| Tokens (typical / hard cap) | 40 k / 60 k | 110 k / 150 k | 250 k / 320 k |
| Wall-clock limit | 5 min | 15 min | 40 min |

When a run reaches its token cap, the verifier marks the budget as exhausted. The run then skips
any further loops and finishes with what it has. A section the writer could not produce says so
in the report.

## Run states

`queued` → `running` → `completed` | `completed_with_warnings` | `failed` | `cancelled` |
`blocked`.

- **`awaiting_input`**: waiting for plan approval.
- **`completed_with_warnings`**: the report was saved, but `persist` changed it. It may have
  removed unsupported claims, masked personal data, or cleaned the output. The warnings are listed
  on the run.
- **`blocked`**: too few of the report's factual claims were supported by their sources (the
  grounding threshold in `backend/app/guardrails/output.py`). The report is kept for admins but
  not shown to the user.

A topic refused by the input rail never becomes a run: the API answers `422` at once.

A failed or cancelled run can be **resumed**. It continues from its last checkpoint, not from the
start.

## Events

Each node start and finish, the plan, sources found, the report being ready, cache hits and errors
are events on the Valkey stream `run:{id}:events`. The run page shows them live over SSE. Events
carry ids and counts, never page text.

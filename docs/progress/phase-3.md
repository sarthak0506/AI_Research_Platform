# Phase 3 — Walking skeleton: progress report (2026-12-15)

**Status: complete for the exit criteria below, verified live.** A Quick run searches the web and
academic indexes, fetches pages under an SSRF-safe policy, stores and embeds evidence, extracts
quote-validated findings, writes cited sections, verifies citations and renders Markdown, and
resumes after a worker is killed. Items not done are listed under *Pending*.

## Implemented

| Area | What | Files |
|---|---|---|
| Data | Migration 0003: `research_runs`, `sub_questions`, `agent_executions`, `sources` (shared by canonical URL), `source_chunks` (pgvector 384, HNSW cosine, generated tsvector + GIN), `run_sources`, `findings`, `reports`, `claims`; LangGraph checkpoint tables in schema `langgraph` | `backend/app/db/models/research.py`, `backend/migrations/versions/0003_research_core.py`, `backend/app/workflows/checkpoint_setup.py` |
| Embeddings | `ml-service`: fastembed (ONNX, no torch) `BAAI/bge-small-en-v1.5`, offline, read-only, backend network only; `models-init` downloads once | `ml-service/`, `backend/app/tools/ml_client.py` |
| Retrieval safety | URL canonicalisation and policy (schemes, ports, userinfo, internal hosts, numeric-IP tricks, deny-list); fetcher pins the resolved public IP (SNI + cert checked for the hostname), re-checks every redirect (≤ 3), no cookies/credentials, size/time/content-type limits, gzip-bomb safe, robots.txt, per-host delay, Valkey cache 6 h | `backend/app/tools/{url_policy,fetch}.py` |
| Extraction | trafilatura (script/style/nav/hidden removed first), pypdf (50 pages), chunking with exact offsets | `backend/app/tools/extract.py` |
| Search | SearXNG, arXiv (≤ 1 request / 3 s), OpenAlex (key as Bearer, never logged); failures isolated per provider | `backend/app/tools/search/` |
| Pipeline | LangGraph `plan_research → search_subquestion → rank_and_select → summarize → write_report → verify → persist`, Postgres checkpoints (`thread_id = run_id`, sync durability); state holds ids only; stable ids + `ON CONFLICT` make every node replay-safe | `backend/app/workflows/`, `backend/app/agents/` |
| Evidence rules | Findings kept only if the quote matches the chunk (≥ 0.92) and stated numbers appear in the quote; writer cites `F` refs mapped by code; URLs in LLM text stripped; factual claims without valid citations removed; References come from stored sources only | `backend/app/research/`, `backend/app/reports/renderer.py` |
| Control | `agent_executions` row per node attempt, SSE events, LLM call/token hard caps per mode; when every model is briefly unavailable the job is redelivered and resumes at that node | `backend/app/workflows/{instrument,runner}.py` |
| API | `POST /research` (202, Idempotency-Key, 10/hour, 10 runs and 300k tokens per day), `GET /research`, `/research/{id}`, `/sources`, `/agents`, `/events` (SSE, Last-Event-ID), `GET /reports/{id}`, `/download?format=md` | `backend/app/api/v1/{research,reports}.py`, `backend/app/services/research.py` |
| Ops | `worker` service (backend + egress), shared Valkey client (timeout above blocking reads), worker survives Valkey errors; `make research`, `make ml-test`; CI job for ml-service | `docker-compose.yml`, `backend/app/workers/main.py`, `scripts/research_run.py` |

## Tested

| Check | Result |
|---|---|
| `make lint`, `make typecheck` | pass; mypy strict clean on 85 files |
| `make test` (unit + repo) | 306 passed (127 fetch/URL/extract, 48 search, 10 ml client, research core, runner, worker) |
| `make integration` (real Postgres/Valkey in Compose) | 47 passed, incl. full Quick graph with a scripted LLM, crash-in-writer resume without duplicates, checkpoint holds no page text (< 200 kB), cross-run source reuse, API: 202 + enqueue, idempotency, topic bounds, auth, hourly 429, owner-only access, Markdown download, SSE replay |
| `make ml-test` | 18 passed (4 load the real model; similar texts 0.82 vs unrelated 0.29) |
| Migration | 0003 applies, downgrades to 0002 and re-applies |
| **Live golden run** "Impact of Generative AI on Employment in India" (Quick) | `completed_with_warnings` in 81 s: 3 sub-questions, 12 candidate pages, 7 stored (5 refused: 3 HTTP errors, 1 robots, 1 too large), 6 selected, 7 findings, 10 sections, 34 citation markers, 5 references with real URLs; 10 LLM calls, ~20k tokens, 9 on Groq, 1 on Gemma after Groq's per-minute budget (OpenAI skipped: no credits) |
| **Live kill/resume** (second Quick run) | worker SIGKILLed during `summarize`; reclaimed after 120 s idle, resumed at `summarize` (plan/search/rank not repeated), completed; duplicate-findings query → 0 rows; 1 report |

## Bugs found live and fixed

- valkey-py 6.2 defaults to a 5 s socket timeout, shorter than blocking reads: the worker and SSE crashed. Shared client factory with 30 s; the worker loop now survives Valkey errors.
- A per-minute token 429 opened Groq's breaker until the daily request reset (~70 min): `retry-after` is now authoritative.
- Extractor replies truncated at 1200 tokens (reasoning tokens count): raised to 2000, ≤ 6 findings per call, over-long items dropped one at a time (open question #22).
- One 503 from the last fallback failed a run: now redelivered and resumed (open question #23).

## Pending / known limits

- **Report quality (Phase 4):** findings per run are few (7–10); one source can dominate; no source credibility, diversity, contradiction or entailment checks yet. The Methodology section says so in every report.
- **Wall-clock limit per mode** is not enforced (open question #24); with free-tier waits a Quick run took up to ~5.5 min.
- **OpenAlex without a key** returns 429 quickly (seen live); set `OPENALEX_API_KEY` (free).
- **Not written:** smoke `test_live_search_returns_hits`, `test_ml_service_ready`; API `/health/ready` does not check ml-service (the worker is the only caller).
- Tables written by the LLM cite findings but their cells are not checked against quotes.
- Cancellation of a running research run: Phase 4.

## Run it

```bash
make up                                     # postgres, valkey, searxng, gateway, ml-service, api, worker
make research TOPIC="Adoption of electric two-wheelers in India"   # live run, report saved in reports/
```
Or via Swagger at http://127.0.0.1:18000/docs: log in, `POST /api/v1/research`, follow
`GET /api/v1/research/{run_id}/events`, then `GET /api/v1/reports/{report_id}/download?format=md`.

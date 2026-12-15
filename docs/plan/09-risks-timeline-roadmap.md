# 09 — Bottlenecks & Challenges, Timeline, Phase-wise Roadmap

> Covers plan sections **24** (bottlenecks & technical challenges), **25** (timeline) and **26** (roadmap).

---

## 24. Potential Bottlenecks & Technical Challenges

| # | Challenge | Impact | Mitigation |
|---|---|---|---|
| 1 | **Groq free-tier quotas** (per-model requests/day, tokens/minute, tokens/day; reasoning tokens count) | Hard ceiling of roughly 3–5 Standard runs/day; large prompts can't exceed ~8 k tokens per call | Quota manager, call packing, deterministic sections (methodology, references), local NLI before LLM checks, `reasoning_effort: low`, mode budgets, Ollama overflow; optional paid Developer tier later |
| 2 | **CPU-only Ollama** on an i5-6200U | Fallback ≈ 3–8 tok/s; long prompts take minutes; small models are weaker at JSON | Fallback profile with smaller batches and long timeouts; strict schemas + repair; clear "fallback active" UX; it is a continuity mode |
| 3 | **SearXNG upstream blocking** (engines rate-limit or CAPTCHA, Google Scholar is the most fragile) | Fewer or no results | Multiple engines, direct academic APIs, result caching, polite rates, optional paid provider plug-in |
| 4 | **Content extraction** (paywalls, JS-only pages, scanned PDFs) | Missing evidence | trafilatura + pypdf; skip JS-only pages in v1 (headless fetch is a later option); extraction-quality score; prefer sources with open access |
| 5 | **Laptop RAM/disk** (23 GB RAM, 24 GB free disk) | Full stack contention, image pulls fail | Profiles, single ml-service, CPU torch wheels, free disk before Phase 3, int8/ONNX models if needed |
| 6 | **Langfuse v4 resource needs** (documented minimum 4 cores / 16 GiB / 100 GiB) | Observability profile heavy | Optional profile, run on demand; app has its own `llm_calls`/`agent_executions` so admin works without it; fallback to Langfuse Cloud Hobby or Arize Phoenix if needed (your choice) |
| 7 | **Verification limits** (NLI models trained on short pairs; numeric reasoning; paraphrase) | False supported/unsupported verdicts | Windowed premises, numeric/entity checks, LLM only for the ambiguous zone, calibration on labelled claims, honest confidence labels |
| 8 | **LLM-judge bias and variance** | Unstable scores | Temperature 0, explicit rubric steps, different model size than writer, only 25 % weight, calibration against your labels |
| 9 | **Semantic-cache false hits** | Wrong report served | Entity guard, calibrated thresholds, strict version filters, quality gate, private-by-default |
| 10 | **Prompt injection is not fully solvable** | Residual risk | Layered defences, quarantine, tool-less readers, PyRIT regression, honest dashboard disclaimer |
| 11 | **Checkpoint and DB growth** | Disk pressure | IDs not blobs in state, retention jobs, chunk storage only for selected sources |
| 12 | **Long runs and SSE** (proxies, reconnects) | Lost progress in UI | Event stream replay via `Last-Event-ID`, heartbeat events every 15 s |
| 13 | **Dependency and provider churn** (Groq model shutdowns, TensorZero archived, LiteLLM compromises) | Breakage, supply-chain risk | Model aliases, digest pins, lockfiles, Dependabot, ADRs, SHA-pinned Actions |
| 14 | **Copyright and site terms** for fetched content | Legal/ethical risk | robots.txt, polite rates, evidence stored internally with retention, short quotes only in reports, full attribution |
| 15 | **Indian-language sources** | English-only bias | English-first v1; multilingual embedding model available as a config switch |
| 16 | **Single worker throughput** | Queue wait when several runs start | `WORKER_CONCURRENCY=1` on the laptop; queue position shown in UI; scale workers on bigger machines |
| 17 | **Breadth of technologies** | Learning overload | Walking skeleton first, one new concept per phase, ADR per decision, phase reports |

---

## 25. Estimated Development Timeline

Estimates are **focused working days** (≈ 6 productive hours) for you + Claude pair-building, including tests,
debugging and docs. Claude writes most code quickly; your review, testing, environment issues and learning are the
real pacing factor. Roughly **72 focused days ≈ 14–15 weeks full-time, or ~6–8 months at 15–20 h/week**.

```mermaid
gantt
  title ResearchOS roadmap, focused working days (illustrative start date)
  dateFormat YYYY-MM-DD
  excludes weekends
  section Foundation
  P0 Foundations and decisions      :p0, 2027-01-04, 3d
  P1 Platform core                  :p1, after p0, 6d
  P2 LLM gateway and client         :p2, after p1, 4d
  section Research pipeline
  P3 Walking skeleton end to end    :p3, after p2, 8d
  P4 Research quality and control   :p4, after p3, 9d
  section Trust and reuse
  P5 Guardrails                     :p5, after p4, 6d
  P6 Evaluation                     :p6, after p5, 4d
  P7 Memory and semantic cache      :p7, after p6, 5d
  section Product
  P8 User UI and exports            :p8, after p7, 9d
  P9 Admin UI and observability     :p9, after p8, 7d
  section Security and release
  P10 Security evaluation           :p10, after p9, 6d
  P11 Hardening and release         :p11, after p10, 5d
```

Guardrails and evaluation come **before** memory and cache because cache/LTM writes are gated on output-rail and evaluation results (§17.5). The user UI (P8) can overlap P5–P7 once the Phase 3 API contracts exist, which saves about 2 weeks.

---

## 26. Phase-wise Implementation Roadmap

Every phase ends with: tests green, a phase report (`docs/progress/phase-NN.md`) listing **implemented / tested /
pending / known issues**, commands to run it, and your sign-off before the next phase.

| Phase | Goal | Key deliverables | Verification / exit criteria | Concepts you learn |
|---|---|---|---|---|
| **P0 Foundations** (3 d) | Repo and decisions ready | Git repo, monorepo skeleton (no empty modules), `.env.example`, `config/` files, Compose core infra (postgres, valkey, searxng, gateway), Makefile, pre-commit, CI skeleton (lint/type/test), ADR-001 gateway, ADR-002 Python 3.12 | `make up` brings infra healthy; `make lint test` green; gateway answers a Groq test call via `curl`; SearXNG returns JSON | Monorepo hygiene, Compose profiles, ADRs |
| **P1 Platform core** (6 d) | Secure API + job plumbing | FastAPI app factory, settings, structlog, SQLAlchemy models + Alembic, auth (JWT/refresh/argon2), RBAC, rate limits, health, Valkey Streams worker (claim/ack/reclaim/DLQ), run events + SSE, Swagger | RBAC + auth test matrix; worker crash/reclaim test; SSE replay test | Async FastAPI, JWT, Streams consumer groups, SSE |
| **P2 LLM gateway & client** (4 d) | Reliable model access | Gateway config (Groq + Ollama), `app/llm` client (aliases, structured output + repair, quota manager, circuit breaker, usage logging), prompt registry, cost estimator | Contract tests per schema; fallback drill (Groq key removed) works; 429 simulation opens breaker | Gateway pattern, rate-limit engineering, structured outputs |
| **P3 Walking skeleton** (8 d) | First real report end-to-end | Search tools (SearXNG, arXiv/OpenAlex, SSRF-safe fetch, extraction), ml-service embeddings, minimal 4-agent LangGraph graph with Postgres checkpointer, findings with quote validation, section writer, basic verifier (citation resolution), Markdown renderer | A Quick run on a golden topic via Swagger produces a cited Markdown report with real sources; kill/restart worker resumes | LangGraph state/reducers/checkpoints, RAG ingestion, citation chains |
| **P4 Research quality & control** (9 d) | Production-grade pipeline | `Send` fan-out, credibility + MMR, chunk packing, conflicts/gaps, NLI + numeric verification, issue-typed routing loops, budgets/timeouts/limits, cancel/resume, HITL plan approval, deterministic methodology/limitations sections | Workflow test suite (§22) passes; Standard run acceptance criteria met on 3 golden topics | Agent control flow, verification design, HITL |
| **P5 Guardrails** (6 d) | Defence in depth | ml-service PII (Indian recognisers), secrets, injection classifier, NeMo IORails config, retrieved-content quarantine + spotlighting, output rails, markdown sanitiser, guardrail events | Labelled detector tests meet targets; poisoned fixture page doesn't influence report | Prompt injection defences, PII handling, policy rails |
| **P6 Evaluation** (4 d) | Measurable quality | Deterministic metrics, DeepEval `RubricJudge` + gateway LLM wrapper, scoring/gates, storage, golden-topic regression (`make eval-regression`) | Formula unit tests; every report has an evaluation; regression report generated | LLM-as-judge limits, evaluation design |
| **P7 Memory & cache** (5 d) | Personalised and cheaper | STM keys, LTM write/retrieve/refresh/delete, semantic cache with eligibility + entity guard, calibration script, retention jobs | Cache acceptance tests (paraphrase hit, India/US miss, cross-user miss, version miss); forget-everything test | Memory tiers, vector search, leakage prevention |
| **P8 User UI & exports** (9 d) | Usable product | App shell, auth, new research, live pipeline view, report reader with citation popovers, score card, history, memory, settings, PDF/DOCX/MD exports, dark/light | Playwright flows; exports open correctly; no dead buttons | React data patterns, SSE in the browser, accessible UI |
| **P9 Admin UI & observability** (7 d) | Operable system | Admin APIs + pages (overview, runs, agents, gateway, memory/cache, guardrails, evaluations, users, models, system), Langfuse tracing, Prometheus metrics, Grafana dashboards | One trace per run with node spans; dashboards populated; admin RBAC tests | LLMOps observability, metrics design |
| **P10 Security evaluation** (6 d) | Evidence of robustness | `researchos-sec` project, fixtures + canaries, PyRIT suite (all categories), import endpoint, security dashboard with FPR/FNR, remediation hints | Full suite run imported and displayed; findings triaged into issues | Red teaming method, isolation, metrics with ground truth |
| **P11 Hardening & release** (5 d) | Portfolio-ready | Full CI with scans + smoke, performance tuning, docs (architecture, API, runbooks), demo script, AWS target design + Terraform skeleton (not applied), v1.0.0 tag | All acceptance criteria in §22 checked; README quick-start works on a clean clone | Release engineering, cloud migration design |

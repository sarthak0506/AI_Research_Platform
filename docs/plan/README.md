# ResearchOS — Architecture & Implementation Plan

> **Amendment 2026-12-15 (user decision):** no Ollama. Fallbacks are OpenAI (`FALLBACK_1_API_KEY`, billed) and Gemma via Google AI Studio (`FALLBACK_2_API_KEY`); the primary key is `LLM_API_KEY`. See [ADR-0003](../adr/0003-llm-fallbacks-openai-gemma.md). Ollama references below are historical.


**Status:** approved 2026-12-15 (Q1 = Bifrost). Phases 0–11 built; the acceptance sweep against §22.2 is in [../progress/phase-11.md](../progress/phase-11.md). Deviations from this design are recorded in the progress reports and [ADRs](../adr/).
**Date:** 2026-12-15 · **Verified against:** official docs, PyPI/npm/GitHub/Docker Hub as of this date.

## Executive summary

ResearchOS is a local-first, multi-agent research platform. Four LangGraph agents (Search → Summarize → Write → Verify)
turn a topic into a cited, fact-checked report. The pipeline is protected by layered guardrails and backed by Postgres +
pgvector memory, a scoped semantic cache, a gateway-routed LLM layer (Groq primary, Ollama fallback), evaluation,
self-hosted observability and an isolated PyRIT red-team environment. It runs on Docker Compose on your laptop and maps
1:1 to AWS later.

**What changed from your brief after verification (please read first):**

1. **TensorZero was archived on 2026-06-12** (read-only, no more fixes). The plan keeps the gateway swappable and
   recommends **Bifrost** (Apache-2.0, active, native Groq + Ollama + Bedrock). **Decided: Bifrost** (Q1, 2026-12-15).
2. **Groq shut down the Llama 3.x models** your diagram used (2026-08-16). The plan uses `openai/gpt-oss-120b` /
   `gpt-oss-20b` behind aliases, so future churn is a config change. Free-tier quotas are the main throughput limit.
3. **Your laptop** (i5-6200U, 23 GB RAM, **24 GB free disk**, ports 3000/5432/6379/8000/9000/9001 busy) shapes
   everything: one shared `ml-service`, optional observability profile, remapped ports, slow-but-working Ollama fallback,
   and you need **≥ 45 GB free disk** before Phase 3.
4. **Langfuse v4** documents a minimum of 4 cores / 16 GiB / 100 GiB, so it runs as an on-demand profile.
5. The diagram's biggest gaps (no search tools, broken citation chain, unscoped cache, no indirect-injection defence,
   red team hitting production) are fixed in the design.

## Documents

| File | Plan sections |
|---|---|
| [01-understanding-and-diagram-analysis.md](01-understanding-and-diagram-analysis.md) | 1 Understanding · 2 Diagram analysis (findings D1–D20) |
| [02-target-architecture-and-workflow.md](02-target-architecture-and-workflow.md) | 3 Recommended architecture, gateway decision, approaches · 4 End-to-end workflow (Mermaid) |
| [03-agents-and-orchestration.md](03-agents-and-orchestration.md) | 5 Agent responsibilities · 6 Communication, shared state, LangGraph mechanics |
| [04-technology-stack-and-setup.md](04-technology-stack-and-setup.md) | 7 Stack · 8 Free alternatives · 9 API keys · 10 Installation · 11 Hardware |
| [05-structure-data-and-memory.md](05-structure-data-and-memory.md) | 12 Directory structure · 13 DB schema + ER · 14 Memory & semantic cache |
| [06-gateway-guardrails-evaluation.md](06-gateway-guardrails-evaluation.md) | 15 Gateway routing/fallback · 16 Security, guardrails & PyRIT · 17 Evaluation & scoring |
| [07-api-and-frontend.md](07-api-and-frontend.md) | 18 API endpoints · 19 Frontend pages |
| [08-infrastructure-cicd-testing.md](08-infrastructure-cicd-testing.md) | 20 Docker · 21 CI/CD · 22 Testing & acceptance · 23 Local dev & deployment |
| [09-risks-timeline-roadmap.md](09-risks-timeline-roadmap.md) | 24 Bottlenecks · 25 Timeline · 26 Phase roadmap |
| [10-configuration-inputs-costs.md](10-configuration-inputs-costs.md) | 27 `.env.example` · 28 What I need from you · 29 Resource usage & hidden costs |
| [11-aws-migration.md](11-aws-migration.md) | 30 Future AWS migration |
| [12-worked-example-genai-employment-india.md](12-worked-example-genai-employment-india.md) | Walkthrough of one query through every component |

## Key decisions at a glance

| Area | Decision |
|---|---|
| Runtime | Python 3.12 (uv), Node 22, Docker Compose profiles `core` / `observability` / `full` + isolated `researchos-sec` project |
| Orchestration | LangGraph 1.3 with Postgres checkpointer (`thread_id = run_id`), `Send` fan-out, `interrupt` HITL, retry/timeout policies |
| Data | PostgreSQL 17 + pgvector 1.0 (app, LTM, cache, checkpoints); Valkey 9 (queue, events, STM, counters) |
| LLM | Gateway (**Bifrost**, decided) → Groq gpt-oss-120b/20b → Ollama qwen3:4b; per-agent aliases; app-side quotas + circuit breaker |
| Evidence chain | Finding quotes must match stored chunks; writer cites finding IDs only; references rendered from DB |
| Verification | Local NLI + numeric checks first, LLM only for ambiguous claims; issue-typed loops with caps; disclosure |
| Guardrails | 5 layers; NeMo Guardrails (IORails) + Presidio (Indian IDs) + local injection classifier + SSRF-safe fetcher |
| Evaluation | ~75 % evidence/deterministic, ~25 % LLM judge (DeepEval); score gates cache/LTM writes |
| Observability | Self-hosted Langfuse (optional profile) + Prometheus/Grafana; app keeps its own usage tables |
| Frontend | One React 19 + Vite 8 + Tailwind 4 app with user and admin shells |

## Next step

Phase 0 (§26) implementation plan: [../superpowers/plans/2026-12-15-phase-0-foundations.md](../superpowers/plans/2026-12-15-phase-0-foundations.md).
Each phase ends with tests and a progress report (implemented / tested / pending) before the next starts.

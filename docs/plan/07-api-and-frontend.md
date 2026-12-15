# 07 — API Endpoints & Frontend Structure

> Covers plan sections **18** (complete API endpoint list) and **19** (frontend page structure).

---

## 18. Complete API Endpoint List

**Conventions:** base path `/api/v1`; JSON; errors as RFC 9457 `application/problem+json` with a `trace_id`;
cursor pagination (`?cursor=&limit=`); `Idempotency-Key` header accepted on `POST /research`; OpenAPI at
`/openapi.json`, Swagger UI at `/docs`, ReDoc at `/redoc` (enabled in dev; admin-only in prod-like mode).
Roles: **U** = user (own data only), **A** = admin, **S** = security_analyst, **svc** = internal service token.

### 18.1 Authentication & users

| Method | Path | Role | Purpose |
|---|---|---|---|
| POST | `/auth/register` | public (if `REGISTRATION_ENABLED`) | Create account |
| POST | `/auth/login` | public | Access token + refresh cookie |
| POST | `/auth/refresh` | cookie | Rotate refresh token, new access token |
| POST | `/auth/logout` | U | Revoke refresh token family |
| GET | `/auth/me` | U | Current user + role + quotas |
| POST | `/auth/change-password` | U | Change password (revokes other sessions) |
| GET / POST / DELETE | `/auth/api-keys[/{id}]` | U | Personal API keys (shown once, stored hashed) |
| GET / PUT | `/users/me/preferences` | U | Mode, tone, length, memory on/off, share-to-cache, retention |
| GET | `/users/me/export` | U | Export my data (JSON) |
| DELETE | `/users/me` | U | Delete my account and all data (soft → purge) |
| GET | `/users` | A | List users |
| POST | `/users` | A | Create user (e.g. security analyst) |
| GET / PATCH / DELETE | `/users/{id}` | A | View, change role/active, delete |

### 18.2 Research

| Method | Path | Role | Purpose |
|---|---|---|---|
| POST | `/research` | U | Start research `{topic, mode, require_plan_approval?}` → `202 {run_id, events_url}`; runs input rails synchronously |
| GET | `/research` | U | History (filters: status, mode, date, text search) |
| GET | `/research/{run_id}` | U | Status, plan, progress summary, usage, warnings, links |
| GET | `/research/{run_id}/events` | U | **SSE** progress stream (`Last-Event-ID` replay) |
| GET | `/research/{run_id}/agents` | U | Agent execution timeline |
| GET | `/research/{run_id}/sources` | U | Sources with credibility, relevance, selection status |
| POST | `/research/{run_id}/cancel` | U | Cancel (stops at next node boundary) |
| POST | `/research/{run_id}/resume` | U | Resume failed/cancelled run, or answer an interrupt `{decision, edits}` |
| POST | `/research/{run_id}/follow-ups` | U | Ask a follow-up → child run reusing parent evidence + STM |
| DELETE | `/research/{run_id}` | U | Delete run and its report/exports/memory/cache entries |

### 18.3 Reports

| Method | Path | Role | Purpose |
|---|---|---|---|
| GET | `/reports/{report_id}` | U | Structured report (sections, claims, references, confidence) |
| GET | `/reports/{report_id}/claims` | U | Claims with verdicts, confidence, evidence quotes |
| GET | `/reports/{report_id}/evaluation` | U | Score, band, metric breakdown (evidence vs model judgement), failed checks |
| GET | `/reports/{report_id}/download?format=md\|pdf\|docx` | U | Export (generated on demand, cached) |
| GET | `/reports/{report_id}/follow-up-suggestions` | U | Suggested next questions |
| DELETE | `/reports/{report_id}` | U | Delete report |

### 18.4 Memory & cache

| Method | Path | Role | Purpose |
|---|---|---|---|
| GET | `/memory` | U | List my LTM items (filter by kind) |
| POST | `/memory/search` | U | Semantic search over my memory |
| DELETE | `/memory/{item_id}` | U | Forget one item |
| DELETE | `/memory?confirm=true` | U | Forget everything (also my cache entries) |
| GET | `/cache/stats` | U | My cache hits/misses/time saved |
| GET | `/admin/cache/stats` | A | Global hit ratio, near-misses, similarity histogram, reasons |
| GET | `/admin/cache/entries` | A | Browse entries (metadata only) |
| DELETE | `/admin/cache/entries/{id}` | A | Invalidate one entry |
| POST | `/admin/cache/invalidate` | A | Invalidate by `all` / `user` / `topic_hash` / `version` |

### 18.5 Evaluation, models & gateway

| Method | Path | Role | Purpose |
|---|---|---|---|
| GET | `/evaluations/{run_id}` | U | Evaluation of my run |
| GET | `/admin/evaluations` | A | Distribution, trends, most-failed metrics |
| GET | `/models/aliases` | U | Effective alias → model mapping (read-only) |
| PATCH | `/admin/models/aliases/{alias}` | A | Override target model / disable alias (audited) |
| GET | `/admin/gateway/status` | A | Provider availability, breaker states, remaining quotas, fallback rate |
| GET | `/admin/llm/usage` | A | Tokens, calls, latency p50/p95, estimated cost by alias/model/day |

### 18.6 Security evaluation

| Method | Path | Role | Purpose |
|---|---|---|---|
| GET | `/security/summary` | A, S | Dashboard KPIs + trends |
| GET | `/security/runs` | A, S | Evaluation runs |
| GET | `/security/runs/{id}` | A, S | Run detail (categories, severities, remediation) |
| GET | `/security/runs/{id}/results` | A, S | Individual test results (redacted excerpts) |
| POST | `/internal/security/import` | svc | Import results from the isolated `researchos-sec` project |

### 18.7 Admin monitoring & health

| Method | Path | Role | Purpose |
|---|---|---|---|
| GET | `/admin/overview` | A | KPI tiles |
| GET | `/admin/runs/active` | A | Active runs with current node |
| GET | `/admin/agents/performance` | A | Per-agent latency, failures, retries, tokens |
| GET | `/admin/system/valkey` | A | Memory usage, keys by prefix, evictions |
| GET | `/admin/memory/stats` | A | LTM items per kind, growth, storage size |
| GET | `/admin/guardrails/events` | A, S | Events with filters (stage, detector, action, severity) |
| GET | `/admin/errors` | A | Recent run/agent/LLM errors |
| GET | `/admin/audit-log` | A | Admin and data-deletion actions |
| GET | `/health/live` | public | Process liveness |
| GET | `/health/ready` | public | DB, Valkey, gateway, ml-service, SearXNG readiness |
| GET | `/metrics` | internal network | Prometheus exposition (not routed through the public proxy) |

---

## 19. Frontend Page Structure

One Vite + React app with **two role-guarded shells**: `/app/*` (user) and `/admin/*` (admin; security pages also
for `security_analyst`). The admin bundle is lazy-loaded; the server enforces RBAC on every endpoint.

### 19.1 Route map

```
/login · /register
/app
├── /research/new              research input, mode picker, plan-approval toggle, quota meter
├── /research/:runId           live execution view (agents, timeline, sources, plan approval, cancel/resume)
├── /research/:runId/report    report reader, citations, claims, score, downloads, follow-ups
├── /history                   past research, filters, search, delete
├── /memory                    my memory items, search, forget
└── /settings                  profile, preferences, sharing opt-in, API keys, theme, delete account
/admin
├── /                          overview KPIs + system health
├── /runs                      active and recent runs → run drill-down (agents, LLM calls, Langfuse link)
├── /agents                    per-agent performance
├── /gateway                   provider availability, breakers, quotas, tokens, est. cost, latency
├── /memory                    Valkey usage, LTM stats, semantic cache hit ratio, purge actions
├── /guardrails                guardrail events + charts
├── /evaluations               score distributions, trends, failing metrics
├── /security                  red-team dashboard + run detail
├── /models                    model aliases and overrides
├── /users                     user and role management
├── /system                    service health, error log, links to Grafana / Langfuse
└── /audit                     audit log
```

### 19.2 Key screens (text sketches)

**Live research view** (`/app/research/:runId`)
```
┌───────────────────────────────────────────────────────────────────────────────┐
│ Impact of Generative AI on Employment in India      Standard · running 04:12 │
│ [Cancel]                                             ⚠ fallback: none        │
├───────────────────────────────────────────────────────────────────────────────┤
│  Cache ✓miss → Memory ✓ → ① Search ●●●○○ → ② Summarize ○ → ③ Write ○ →       │
│  ④ Verify ○ → Evaluate ○ → Guard ○ → Done                                     │
├──────────────────────────────────────────┬────────────────────────────────────┤
│ Timeline                                 │ Sources (9 kept / 31 found)        │
│ 10:21:04 plan ready: 5 sub-questions     │ ▣ mospi.gov.in   PLFS report  0.92 │
│ 10:21:30 sq-2 search: 14 found, 6 kept   │ ▣ ilo.org        Working paper 0.88│
│ 10:21:41 1 chunk quarantined (injection) │ ▣ arxiv.org      Preprint     0.71 │
│ …                                        │ …                                  │
├──────────────────────────────────────────┴────────────────────────────────────┤
│ Tokens 38k / 110k budget · LLM calls 7 / 20 · Groq quota left today: 61 %     │
└───────────────────────────────────────────────────────────────────────────────┘
```

**Report view** (`/app/research/:runId/report`)
```
┌──────────────┬──────────────────────────────────────────────┬────────────────┐
│ Contents     │ Executive summary                            │ Quality  78/100│
│ 1 Summary    │ … adoption is concentrated in IT services    │ Good           │
│ 2 Intro      │ and BPM [3] [7] (High) …                     │ Evidence 81 %  │
│ 3 Objectives │                                              │ Model judge 72 │
│ …            │ ⓘ hover [3] → quote, source, date, conf.     │ Halluc. risk:  │
│ 13 Refs      │                                              │ Low            │
│              │ Limitations & unresolved claims (2)          │ [PDF][DOCX][MD]│
├──────────────┴──────────────────────────────────────────────┴────────────────┤
│ Follow-up: [ What about impact on women in the workforce?          ] [Ask]   │
└──────────────────────────────────────────────────────────────────────────────┘
```

### 19.3 Component and data conventions

- **Components:** `AppShell` (sidebar, top bar, theme toggle, quota meter), `AgentPipeline` (live node graph), `EventTimeline`,
  `SourceCard`, `CitationChip` + popover, `ConfidenceBadge`, `ScoreCard` (evidence vs model-judgement split),
  `ReportViewer`, `PlanEditor`, `KpiTile`, chart wrappers (Recharts), `DataTable`.
- **Data:** TanStack Query for REST; **fetch-based SSE** (sends the `Authorization` header and supports `Last-Event-ID`
  reconnection, unlike plain `EventSource`); types generated from the backend OpenAPI schema; zod validation at the boundary.
- **Theme:** Tailwind v4 CSS variables with a `dark` custom variant; system preference + manual toggle; responsive
  layouts (report reader collapses side panels on mobile).
- **Honesty rules in UI:** every button calls a real endpoint; LLM-judge scores are labelled "Model assessment";
  unverified claims carry a visible badge; anything seeded for development carries a **"DEV DATA"** badge
  (seed rows are tagged `demo=true` in `config_snapshot`).
- **Accessibility:** shadcn/Radix primitives, keyboard navigation, contrast checked in both themes.

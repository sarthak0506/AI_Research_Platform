# Phase 9: Admin UI and observability. Progress report (2026-12-15)

**Status: built and tested; Langfuse not yet run live.** The API and worker export Prometheus metrics, and the
worker sends Langfuse traces: one trace per run, a span per node, a generation per LLM attempt, and the
evaluation scores. Admins get twelve pages under `/admin`, backed by audited admin APIs, and model alias overrides
take effect without a restart. An `observability` Compose profile adds Langfuse, Prometheus and Grafana, with a
provisioned dashboard and five alerts. Prometheus and Grafana were run live against the real stack. Langfuse was
**not started**: this machine has 5.8 GB of free disk, and Langfuse asks for 16 GiB of RAM and about 3 GB of
images. Its configuration is checked by `docker compose config` and repo tests only. See *Pending*.

## Implemented

| Area | What | Files |
|---|---|---|
| Metrics (`2694232`) | Prometheus counters and histograms for runs (by mode and final status, duration), LLM attempts (by alias, provider and outcome; latency, tokens, fallbacks), guardrail events, cache lookups and similarity, and evaluation scores. Labels are bounded: no run, user, topic or URL labels. Each process serves its own registry on `METRICS_PORT` (9100), inside the Compose network only. There is no `/metrics` route on the public API | `backend/app/observability/{metrics,metric_hooks}.py` |
| Worker gauges (this commit) | Every 15 s the worker samples Valkey `used_memory` and `maxmemory`, jobs in progress, dead-letter length and each model's breaker state, all **read from Valkey**. A gauge set only on transitions would stay "open" in a process that never saw the breaker close. Also a counter of stored page chunks, the denominator for the quarantine-rate alert | `metrics.py` (`sample_valkey`), `app/workers/main.py`, `app/llm/breaker.py` (`effective_status`) |
| Admin APIs (`e8d56c0`) | Overview, active and past runs, run detail, agent performance (p50/p95), Valkey stats (key counts by prefix, never values), memory and cache stats, cache entries, guardrail events (also open to `security_analyst`), errors, audit log, evaluations, gateway status, LLM usage, users (role and active changes) and model aliases. An audit log records admin actions with a hashed IP. Alias overrides are stored in the database and read by the LLM client before each call (10 s cache), so they apply without a restart | `backend/app/services/admin.py`, `app/api/v1/admin.py`, `app/llm/overrides.py`, migration `0010` |
| Admin UI (`30f762c`) | `/admin`, lazy-loaded: no admin or chart code in the main bundle, which a test checks. Pages: Overview, Runs and run detail (with a Langfuse link when tracing is on), Agents, Gateway, Memory and cache, Guardrails, Evaluations, Models (alias editor), Users, System (health, Valkey, links) and Audit. Charts use Recharts 3 (MIT) with one validated blue, values as text, and a table view for each | `frontend/src/admin/`, `frontend/src/dashboards/` |
| Tracing (`a4d1a2d`) | The Langfuse Python SDK 5.3.0 (MIT, built on OpenTelemetry). The trace id is derived from the run id, so the worker and the admin page agree without storing it. A pause for the user or a cancellation ends a node span normally. Each LLM attempt (failed primary, repair call, fallback) is its own generation with model, tokens, estimated cost and status. With `LANGFUSE_MASK_CONTENT=true` (the default), no prompt, answer, topic or page text is sent, and a mask hook blanks any string as a backstop. Tracing is a no-op unless `TRACING_ENABLED=true` and both keys are set. An SDK failure is logged and never fails a run | `backend/app/observability/tracing.py`, `app/workflows/instrument.py`, `app/llm/client.py` |
| Trace links (this commit) | `{LANGFUSE_UI_URL}/project/{LANGFUSE_PROJECT_ID}/traces/{trace_id}`. This is the format the SDK's own `get_trace_url` builds (read from the installed package). The earlier `/trace/{id}` was an unverified guess and is replaced | `tracing.py` (`langfuse_trace_url`), `app/api/v1/admin.py` |
| Observability profile (this commit) | Langfuse **4.99.0** web and worker, ClickHouse 26.3.62.3, MinIO (Chainguard build) and a separate Valkey with `noeviction`, as in Langfuse's reference Compose file. Plus Prometheus v3.17.0 and Grafana 13.4.0. All images are pinned by digest. Langfuse gets its own role and database in the shared Postgres, created by a one-shot `langfuse-db-init`; its password is passed as a psql variable and quoted with `format(%L)`. Langfuse is set up headlessly (`LANGFUSE_INIT_*`): one org, a project with the keys from `.env` and an admin user, so tracing needs no UI step. Sign-up is off and telemetry is off. The internals sit on an internal `observability` network. Only the three UIs are published, on 127.0.0.1 | `docker-compose.yml`, `infrastructure/postgres/langfuse-db.sh` |
| Prometheus and alerts (this commit) | Scrapes every `api` and `worker` replica through DNS discovery. Keeps 15 days or 1 GB of data (low-disk default). Alerts: quarantined chunks above 10% over 30 min, Valkey above 90% of maxmemory, a breaker open, the dead-letter queue not empty, a metrics target down. No Alertmanager: alerts show in the Prometheus UI only | `infrastructure/prometheus/` |
| Grafana (this commit) | Provisioned datasource and a read-only "ResearchOS overview" dashboard with 23 panels: run counts and durations, LLM attempts, fallback share, p95 latency and tokens by alias, breaker states, guardrail events, cache decisions, Valkey memory and the job queue. Colours are the validated palette's dark steps, in fixed slot order. Grafana defaults to its dark theme to match | `infrastructure/grafana/` |
| Secrets (this commit) | The Langfuse project keys are now generated by `make secrets` (`pk-lf-…`, `sk-lf-…`, the prefixes Langfuse requires). An existing `.env` that still holds a `__FROM_…__` placeholder for a key the example now generates picks up the generated value. Values you filled in are never touched | `scripts/envfile.py`, `.env.example` |

### Licences and choices

- Langfuse images: "MIT AND LicenseRef-Langfuse-EE". Enterprise features need a licence key, which we do not
  set or use.
- Grafana and MinIO: AGPL-3.0. Both run unmodified on your machine.
- ClickHouse and Prometheus: Apache-2.0. Valkey: BSD.
- The Langfuse docs no longer offer a v3 Compose file, so the profile follows the current v4 reference.
- Langfuse's optional AI gateway service is left out; nothing here uses it.

## Tested

| Check | Result |
|---|---|
| `make test` | Backend: 674 passed. UI (Vitest): 24 passed. New in this phase: tracing against the real SDK with an in-memory OpenTelemetry exporter (no server). It shows that disabled tracing is a no-op, a run is one trace, generations sit under their node span, usage is recorded, no prompt text is sent when masked (and is sent when masking is off), a paused node is not an error, scores go to the run's trace, a broken client never raises, and links use the SDK format. Also: the metrics sampler, every dashboard and alert expression using only exported metrics, the dashboard pointing at the provisioned datasource, compose rules (profiles, internal networks, UIs on 127.0.0.1 only, Langfuse's Valkey `noeviction`, telemetry and sign-up off, Langfuse's own database role), and the env generator taking up newly generated keys |
| `make integration` | 116 passed. New: a scripted run with tracing on is one trace with exactly one span per recorded node execution, plus scores; a failed primary and then a fallback are two generations, each with its own usage; a breaker's effective status reads "half open" once its cool-down is over, without changing the breaker |
| `make lint`, `make typecheck` | Clean. `make lint` now also runs `promtool check config` and the alert unit tests (`alerts.test.yml`, 7 cases: each alert fires on its condition and stays quiet below it) |
| **Live** Prometheus and Grafana (`make up-metrics`) | The api, worker and prometheus targets are up and all 5 rules load. All 27 dashboard queries run without errors on the live server. Grafana reports its datasource healthy and has provisioned the dashboard. A screenshot was reviewed. Real findings: **one dead-letter job** from an earlier dev run ("max deliveries reached"), so `DeadLetterQueueNotEmpty` is pending, correctly. The `fallback_1` (OpenAI) breaker shows half open, consistent with that account having no credits |
| Compose | `docker compose --profile full config` is valid with both `.env.example` and `.env` |

## Pending

- **Langfuse not run live.** Not started because of disk and RAM (see the status above). Not yet seen:
  - a trace in the Langfuse UI;
  - the trace link opening that trace;
  - masking checked from the server side.

  The healthcheck paths (`/api/public/health` on 3000 and `/api/health` on 3030, checked with `wget`) come from
  Langfuse's health-endpoint docs and have not been exercised.

  To try it, once there is room:

  ```bash
  make up-obs
  ```

  Then set `TRACING_ENABLED=true` in `.env` and run `make up`. Langfuse is at `LANGFUSE_UI_URL`; log in with
  `LANGFUSE_ADMIN_EMAIL` / `LANGFUSE_ADMIN_PASSWORD` from `.env`.
- **Quarantine alert.** It cannot fire yet, because retrieved page chunks are not classified (Phase 5 pending).
  It also measures the whole system over 30 minutes, not each run: a per-run label would create one time series
  per run. The per-run view is the Guardrails admin page.
- **No smoke tests for the observability services.** The plan lists them. The live checks above were one-off
  scripts, not tests in `make smoke`.
- **No alert delivery.** There is no Alertmanager, so alerts are not sent anywhere.
- **Grafana light theme.** The dashboard colours are validated for the dark theme only.
- **Not built:**
  - Creating or deleting users from the admin UI (`POST /users`, `DELETE /users/{id}`).
  - Long-term memory statistics (the page says "Not built yet").
- **Guardrail severity filter.** It relies on `details.severity`, which only some events set.
- **Internet route for the UIs.** Publishing a port needs a non-internal network, so `langfuse-web`, `prometheus`
  and `grafana` have one. Langfuse and Grafana telemetry and update checks are turned off.
- **The dead-letter job is still in Valkey**, for you to inspect. Nothing was deleted.

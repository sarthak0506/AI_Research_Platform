# Phase 1 — Platform core: progress report (2026-12-15, partial)

Roadmap goal (plan §26): secure API + job plumbing. Exit criteria: RBAC + auth test matrix; worker crash/reclaim
test; SSE replay test. **Status: core implemented and tested; the items under "Pending" remain.**

## Implemented

| Item | Files |
|---|---|
| Typed settings from env (fail-fast on missing secrets) | `backend/app/core/settings.py` |
| Structured JSON logging with secret redaction, trace IDs (`x-trace-id`) | `backend/app/core/logging.py`, `backend/app/main.py` |
| RFC 9457 `application/problem+json` errors with `trace_id` | `backend/app/core/errors.py` |
| App factory, CORS, Swagger `/docs`, ReDoc, OpenAPI | `backend/app/main.py` |
| `users`, `refresh_tokens` tables; Alembic migration run as `app_migrator`, app runs as `app_rw` | `backend/app/db/`, `backend/migrations/` |
| Auth: register, login, refresh (rotation + reuse detection), logout, me | `backend/app/api/v1/auth.py`, `backend/app/services/auth.py`, `backend/app/core/security.py` |
| argon2 hashing; HS256 JWT access tokens (15 min); opaque refresh tokens stored as SHA-256; httpOnly `SameSite=Strict` cookie | `backend/app/core/security.py` |
| Lockout after 5 failed logins (15 min); constant-time-ish unknown-email path | `backend/app/services/auth.py` |
| RBAC (`user` / `admin` / `security_analyst`), admin `GET /api/v1/users` | `backend/app/api/deps.py`, `backend/app/api/v1/users.py` |
| Valkey sliding-window rate limits: register/refresh per IP, login per account | `backend/app/core/rate_limit.py` |
| `/health/live`, `/health/ready` (database, Valkey, gateway, SearXNG) | `backend/app/api/v1/health.py` |
| Initial admin seeding from `.env` | `backend/app/seed_admin.py` |
| Job queue on Valkey Streams: consumer group, heartbeat (`XCLAIM JUSTID`), reclaim (`XAUTOCLAIM`), DLQ at 3 deliveries | `backend/app/workers/queue.py` |
| Worker runtime: reclaim-before-read, heartbeat task, ACK on every outcome incl. `awaiting_input` | `backend/app/workers/research_worker.py` |
| Run events `run:{id}:events` (capped, 24 h TTL after end), SSE format, `Last-Event-ID` replay | `backend/app/observability/events.py` |
| API image (non-root, pinned base) + `migrate` one-shot job + `api` service; `tests` runner image | `backend/Dockerfile`, `docker-compose.yml` |

## Tested

| Command | Result |
|---|---|
| `make test` | 61 passed (adds security 7, rate limiter 3, log redaction 1, SSE format 1, compose/Dockerfile checks) |
| `make typecheck` | mypy strict: no issues (30 files) |
| `make lint` | all hooks pass |
| `make smoke` | 26 passed. New: health; OpenAPI routes; register/login/me; problem+json; refresh rotation + **reuse detection kills the family**; logout revokes; **RBAC matrix** (anonymous 401 / user 403 / admin 200); lockout after 5 failures; per-account login rate limit (11th attempt → 429) |
| `make integration` | 11 passed against real Valkey: enqueue/claim/ack; heartbeat prevents reclaim and does not count as a delivery; **a real worker process is SIGKILLed mid-job and a second worker completes it (delivery 2)**; every outcome incl. `awaiting_input` is ACKed; **a handler crashing 3 times ends in the DLQ**; job streams have no TTL; **event replay after `Last-Event-ID`** |
| CI rehearsal (fresh clone, fresh volumes) | 25 passed (smoke without internet/live) |

## Pending (not built yet)

- **`worker` Compose service** and its `python -m` entry point: the runtime is built and tested, but it has no
  production handler until the research graph exists (Phase 3). The DLQ → run `failed` hook comes with it.
- **`research_runs` table, `POST /research`, `GET /research/{id}/events` (SSE endpoint)**: depend on the pipeline
  (Phase 3). The event stream and replay logic they will use are done and tested.
- Auth extras from §18.1: change-password, personal API keys, preferences, data export, account deletion, admin
  user create/patch/delete, `audit_log` table.
- Per-user daily research/token quotas (§16.2 L0) — needs `research_runs`.
- Valkey ACL user for the app (currently the default user with a password).
- Rate-limit tests are per minute: re-running `make smoke` more than twice within 60 s can hit the limits (that is
  the limiter working). Wait a minute between repeated runs.

## Notes / decisions made while building

- Bug found and fixed: a plain `XCLAIM` heartbeat increments the delivery count, so a long job would be
  dead-lettered after a single crash. The heartbeat now uses `JUSTID`, and a test pins it.
- Name differences from the phase plan are listed in `docs/superpowers/plans/2026-12-15-phases-1-11.md`,
  section "Reconciliation with code built on 2026-12-15".

- Login accepts any stored email string (not `EmailStr`), so a seeded admin on a `.local` domain can log in;
  registration still validates email format.
- The `api` container joins an `edge` network to publish `127.0.0.1:18000`; Docker bridge networks allow outbound
  traffic, so the API itself is not egress-restricted (the SSRF-safe fetcher lives in the worker, Phase 3).
- `make up` now always passes `--build` (cached) so code changes are never silently ignored.

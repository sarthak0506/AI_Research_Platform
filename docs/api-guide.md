# API guide

The full reference is the OpenAPI document: [frontend/openapi.json](../frontend/openapi.json).
Regenerate it with `make openapi`. On a dev stack it is also served as Swagger at
http://127.0.0.1:18000/docs. The prod-like stack turns `/docs`, `/redoc` and `/openapi.json` off.

All paths start with `/api/v1`. Errors are RFC 9457 problem documents
(`application/problem+json`) with a `title`, `status` and `detail`.

## Authentication

```bash
API=http://127.0.0.1:18000/api/v1
TOKEN=$(curl -s "$API/auth/login" -H 'Content-Type: application/json' \
  -d "{\"email\": \"$EMAIL\", \"password\": \"$PASSWORD\"}" | python3 -c 'import json,sys; print(json.load(sys.stdin)["access_token"])')
```

- **Access token:** a bearer JWT that lasts `JWT_ACCESS_TTL_MINUTES` (15). Send it as
  `Authorization: Bearer $TOKEN`.
- **Refresh token:** an HttpOnly, `SameSite=Strict` cookie limited to `/api/v1/auth`. It lasts
  `JWT_REFRESH_TTL_DAYS` (7). `POST /auth/refresh` rotates it, and reusing an old one revokes the
  whole family.
- **Registration:** `POST /auth/register` is open unless `REGISTRATION_ENABLED=false`. The
  prod-like stack sets it to false.
- **Rate limits:** `RATE_LIMIT_AUTH_PER_MINUTE` for auth routes, `RATE_LIMIT_REQUESTS_PER_MINUTE`
  for everything else, and `RATE_LIMIT_RESEARCH_PER_HOUR` for new runs.

## A research run

```bash
# start (202). Idempotency-Key makes a retried POST return the same run instead of a second one.
curl -s "$API/research" -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -H "Idempotency-Key: $(uuidgen)" \
  -d '{"topic": "Rooftop solar adoption in Kenya", "mode": "quick"}'
# -> {"run_id": "...", "status": "queued", "events_url": "/api/v1/research/.../events"}

curl -s "$API/research/$RUN" -H "Authorization: Bearer $TOKEN"            # status, totals, report id
curl -sN "$API/research/$RUN/events" -H "Authorization: Bearer $TOKEN"    # live events (SSE)
curl -s "$API/research/$RUN/sources" -H "Authorization: Bearer $TOKEN"    # sources and citation numbers
curl -s "$API/research/$RUN/agents" -H "Authorization: Bearer $TOKEN"     # per-node timings, tokens
```

- **Modes:** `quick`, `standard` and `deep`; see [workflow.md](workflow.md#modes).
- **Plan approval:** `"require_plan_approval": true` makes a Standard run stop in
  `awaiting_input` after planning. Answer with
  `POST /research/{id}/resume {"decision": "approve" | "edit" | "reject", "edits": {...}}`.
- **Resume:** `POST /research/{id}/resume` with no body resumes a failed or cancelled run.
- **Cancel:** `POST /research/{id}/cancel` cancels a run. `DELETE /research/{id}` deletes the run
  and its report.
- **Refused topics:** the input rail refuses a topic with `422 Topic not accepted`. No run is
  created.
- **Limits:** over `RATE_LIMIT_RESEARCH_PER_HOUR`, the answer is `429` with `Retry-After`. Over
  the daily run or token quota (`USER_DAILY_RESEARCH_QUOTA`, `USER_DAILY_TOKEN_QUOTA`), it is
  `429` until midnight UTC.

### Events (SSE)

Each event has an `id`, a type and a small JSON payload. The types include `status`, `node`,
`plan`, `report_ready`, `awaiting_input`, `resumed`, `cache_hit` and `error`. After a dropped
connection, reconnect with the `Last-Event-ID` header to get only the events you missed. The
stream ends when the run reaches a final state.

## Reports

```bash
curl -s "$API/reports/$REPORT" -H "Authorization: Bearer $TOKEN"              # sections and claims
curl -s "$API/reports/$REPORT/claims" -H "Authorization: Bearer $TOKEN"       # claims with verdicts
curl -s "$API/reports/$REPORT/evaluation" -H "Authorization: Bearer $TOKEN"   # scores
curl -sOJ "$API/reports/$REPORT/download?format=pdf" -H "Authorization: Bearer $TOKEN"  # md | pdf | docx
```

The evaluation scores come from rule checks and an LLM judge. A judge score is an opinion, not
proof that the report is accurate. The claim verdicts and their sources are the evidence.

## Your data

| Call | What it does |
|---|---|
| `GET /auth/me` | Your account |
| `GET /users/me/export` | Everything stored about you, as JSON |
| `GET /memory/recent-queries` | Your short-term memory |
| `DELETE /memory` | Clears your short-term memory |
| `GET /cache/stats` | Your private semantic cache |

## Admin and security analyst

These routes need the `admin` role. `security_analyst` may read the guardrail events and the
security evaluation; the API returns 403 for everything else. Every change is written to the audit
log.

| Area | Calls |
|---|---|
| Overview and runs | `GET /admin/overview`, `GET /admin/runs`, `GET /admin/runs/active`, `GET /admin/runs/{id}`, `GET /admin/agents/performance` |
| LLM | `GET /admin/gateway/status`, `GET /admin/llm/usage`, `GET /models/aliases`, `PATCH /admin/models/aliases/{alias}` |
| Cache and memory | `GET /admin/cache/stats`, `GET /admin/cache/entries`, `DELETE /admin/cache/entries/{id}`, `POST /admin/cache/invalidate`, `GET /admin/memory/stats` |
| Quality and safety | `GET /admin/evaluations`, `GET /admin/guardrails/events`, `GET /admin/errors`, `GET /admin/audit-log` |
| System | `GET /admin/system/health`, `GET /admin/system/valkey`, `GET /admin/system/links` |
| Users | `GET /users`, `PATCH /users/{id}` (role, active) |
| Security evaluation | `GET /security/summary`, `GET /security/runs`, `GET /security/runs/{id}`, `GET /security/runs/{id}/results` |

`POST /internal/security/import` accepts results from `make security-import`. It needs
`INTERNAL_SERVICE_TOKEN`, not a user token.

## Health

`GET /health/live` answers when the process is up. `GET /health/ready` answers when Postgres,
Valkey, the gateway, SearXNG and the ml-service all respond. Neither needs a token.

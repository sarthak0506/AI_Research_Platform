# ADR-001: LLM gateway is Bifrost v2.9.1

- **Status:** accepted (2026-12-15)
- **Decided by:** project owner (plan decision Q1)

## Context

The original design named TensorZero as the gateway. TensorZero was archived on 2026-06-12 (read-only, no further
fixes). LiteLLM, the most common alternative, had malicious PyPI releases in 2026 (1.82.7/1.82.8 in March via a
poisoned CI action, 1.107.0 in October). We need an Apache/MIT-licensed, actively maintained gateway with native
Groq and Ollama support, fallbacks, retries and Prometheus metrics, running locally in Docker.

## Decision

Use **Bifrost** (`maximhq/bifrost`, Apache-2.0), image `v2.9.1` pinned by digest
`sha256:f258ac001ad64e708be5b477f1648683cc1edc6dbe693aa48195a0526caa7fac`.

- Config lives in Git: `infrastructure/gateway/bifrost/config.json`, mounted read-only.
- Provider keys are environment references (`env.GROQ_API_KEY`); only the gateway container receives them.
- The app authenticates with one **virtual key** (`GATEWAY_API_KEY`, `sk-bf-` prefix) sent as
  `Authorization: Bearer`. Requests without it are rejected (`client.enforce_auth_on_inference: true`).
- Prompt/response content is never written to the gateway log (`client.disable_content_logging: true`).
- The app stays gateway-agnostic: it only knows the OpenAI-compatible `GATEWAY_BASE_URL`.

## Consequences

- **Config store required.** Bifrost v2.9.1 refuses to start governance (virtual keys) without its config store
  (`failed to initialize governance handler: config store is required`). The planned file-only mode therefore does
  not work. We run a SQLite config store in the `gateway-data` volume with `"source_of_truth": "config.json"`:
  sections present in `config.json` win at every startup, so Git stays authoritative.
- Because the config store exists, the **dashboard is password-protected** (`governance.auth_config`, credentials
  `GATEWAY_ADMIN_USERNAME` / `GATEWAY_ADMIN_PASSWORD` from `.env`), with `disable_auth_on_inference: true` so
  inference relies on the virtual key. The dashboard is also bound to `127.0.0.1` only.
- Edits made in the dashboard to sections that `config.json` defines are overwritten on restart. Change config in
  Git, then `docker compose restart gateway`.
- On startup Bifrost syncs a model pricing catalog every 24 h (outbound HTTPS from the `egress` network).

## Verified behaviour (Phase 0, 2026-12-15)

| Check | Result |
|---|---|
| `GET /health` | 200, no auth |
| `POST /v1/chat/completions` without a virtual key | 401 `virtual_key_required` |
| Same with a wrong `sk-bf-…` key | 401/403 |
| Admin API `GET /api/providers` without login | 401 |
| `GET /api/session/is-auth-enabled` | `is_auth_enabled: true`, `inference_auth_enforced: true` |
| Real Groq call, model form `groq/openai/gpt-oss-20b` | **pending**: needs `GROQ_API_KEY` in `.env` (`make smoke-live`) |
| Groq `x-ratelimit-*` / `retry-after` headers forwarded | **pending**: same call, checked with `curl -si` |
| Memory at idle | ~342 MiB |

SHELL := /bin/bash
.DEFAULT_GOAL := help

COMPOSE := docker compose
ACTIONLINT_IMAGE := rhysd/actionlint:1.7.12@sha256:b1934ee5f1c509618f2508e6eb47ee0d3520686341fec936f3b79331f9315667
PROMETHEUS_IMAGE := prom/prometheus:v3.17.0@sha256:a6f2ddb4d32d78318cb4b13444db5bc15121785be19b74599ae1067a9a20761c
# OpenTofu (MPL-2.0) checks the AWS skeleton; it never plans or applies here
TOFU_IMAGE := ghcr.io/opentofu/opentofu:1.13.11@sha256:5223c0208298aa2af371ed072cb2401b60823c5508e56060d0b89d60c19a691f
TOFU_FMT = docker run --rm --network none -v "$$PWD/infrastructure/terraform:/tf:ro" -w /tf $(TOFU_IMAGE) fmt -check -recursive
PROMTOOL = docker run --rm --network none -v "$$PWD/infrastructure/prometheus:/etc/prometheus:ro" -w /etc/prometheus --entrypoint promtool $(PROMETHEUS_IMAGE)
OBS_SERVICES := langfuse-db-init clickhouse minio langfuse-valkey langfuse-worker langfuse-web prometheus grafana
# Security evaluation: a separate project (researchos-sec) with throw-away secrets (spec §16.5)
SEC_ENV := security-evaluation/.state/sec.env
SEC_RESULTS_DIR ?= security-evaluation/results
# empty: the main API on 127.0.0.1:$API_PORT (scripts/security_import.py reads it from .env)
SEC_IMPORT_URL ?=
SEC_COMPOSE = SEC_UID=$$(id -u) SEC_GID=$$(id -g) APP_VERSION=$$(git describe --always --dirty) \
	SEC_GATEWAY_MODE=stub_only docker compose -f infrastructure/compose/security.yml --env-file $(SEC_ENV)

.PHONY: iac-check load coverage up-prod down-prod backup security-eval security-import security-down up-obs up-metrics up-full down-obs web-deps openapi e2e e2e-up e2e-down acceptance eval-regression help setup secrets env-check sync hooks lint typecheck test up down ps logs \
        compose-check smoke integration llm-check smoke-live reset

help: ## List targets
	@grep -hE '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  %-14s %s\n", $$1, $$2}'

setup: secrets sync hooks web-deps ## First-time setup: .env with generated secrets, Python and UI deps, git hooks

secrets: ## Create .env from .env.example and fill __GENERATE__ values (idempotent)
	python3 scripts/envfile.py generate

env-check: ## Check .env against .env.example
	python3 scripts/envfile.py check

sync: ## Install backend dependencies from the lockfile
	uv sync --project backend --locked

web-deps: ## Install frontend dependencies from the lockfile
	cd frontend && npm ci --no-audit --no-fund

openapi: ## Regenerate frontend/openapi.json and the UI's TypeScript types from the API
	cd backend && PYTHONPATH=. uv run python ../scripts/export_openapi.py
	cd frontend && npm run gen:types

hooks: ## Install pre-commit git hooks
	uv run --project backend pre-commit install

lint: ## Lint and format checks, secret scan, workflow lint, eslint + prettier (stage new files first)
	uv run --project backend pre-commit run --all-files
	cd frontend && npm run lint && npm run format:check
	@if [ -d .github/workflows ]; then docker run --rm -v "$$PWD:/repo" -w /repo $(ACTIONLINT_IMAGE) -color; fi
	$(PROMTOOL) check config /etc/prometheus/prometheus.yml
	$(PROMTOOL) test rules alerts.test.yml
	$(TOFU_FMT)
	python3 scripts/check_links.py

typecheck: ## mypy (strict) on backend/app, scripts and the security-eval runner; tsc on the UI
	cd backend && uv run mypy
	cd security-evaluation && uv run mypy
	cd frontend && npm run typecheck

ml-test: ## ml-service type check and tests (downloads the ~70 MB embedding and ~570 MB NLI models once)
	cd ml-service && uv run mypy && uv run pytest -q

research: ## Start one live Quick research run via the API, e.g. make research TOPIC="..." (uses LLM quota)
	python3 scripts/research_run.py $(if $(TOPIC),"$(TOPIC)")

test: ## Unit and repo-consistency tests, the security-eval runner's tests, and the UI's Vitest suite
	cd backend && uv run pytest
	cd security-evaluation && uv run pytest
	cd frontend && npm test

up: env-check ## Start the core stack and wait until healthy
	$(COMPOSE) up -d --build --wait

up-obs: env-check ## Core stack plus Langfuse, Prometheus and Grafana (Langfuse asks ~16 GB RAM, ~3 GB images)
	$(COMPOSE) --profile core --profile observability up -d --build --wait

up-metrics: ## Prometheus and Grafana only, next to a running core stack (light: no Langfuse)
	$(COMPOSE) --profile core --profile observability up -d --wait prometheus grafana

up-full: env-check ## Everything in the full profile (same services as up-obs)
	$(COMPOSE) --profile full up -d --build --wait

down-obs: ## Stop and remove the observability containers (their volumes are kept)
	$(COMPOSE) --profile core --profile observability rm -sf $(OBS_SERVICES)

down: ## Stop the stack (data volumes are kept)
	$(COMPOSE) down

ps: ## Show service status
	$(COMPOSE) ps

logs: ## Follow logs, e.g. make logs s=gateway
	$(COMPOSE) logs -f $(s)

compose-check: ## Validate the Compose files (dev, prod-like, security) against .env.example
	$(COMPOSE) --env-file .env.example config --quiet
	$(COMPOSE) -f docker-compose.yml -f docker-compose.prod.yml --profile core --env-file .env.example config --quiet
	$(COMPOSE) -f infrastructure/compose/security.yml --env-file .env.example config --quiet

iac-check: ## OpenTofu fmt + validate of the AWS skeleton (dev, prod); provider download (~800 MB) in a temporary volume; never plans or applies
	$(TOFU_FMT)
	docker volume create researchos-tofu-check >/dev/null
	docker run --rm -v "$$PWD/infrastructure/terraform:/src:ro" -v researchos-tofu-check:/work \
		-e TF_PLUGIN_CACHE_DIR=/work/plugins -e TF_IN_AUTOMATION=1 --entrypoint sh $(TOFU_IMAGE) -c \
		'mkdir -p /work/plugins /work/tf && cp -r /src/. /work/tf/ && for env in dev prod; do \
		cd /work/tf/envs/$$env && tofu init -backend=false -input=false -lockfile=readonly >/dev/null && \
		tofu validate || exit 1; done'; status=$$?; docker volume rm researchos-tofu-check >/dev/null; exit $$status

smoke: ## Smoke tests against the running stack (no Groq calls)
	cd backend && uv run pytest -m "smoke and not live"

integration: ## Integration tests inside the Compose network (queue, events) against real services
	$(COMPOSE) --profile core --profile test run --rm --build tests

# Each run overwrites its own data file; `combine --keep` writes a fresh combined file.
COV = backend/.cov
coverage: ## Unit + integration coverage, combined; fails below 80 % on app/ or 90 % on critical modules
	mkdir -p $(COV)
	cd backend && COVERAGE_FILE=.cov/unit uv run pytest -q --cov --cov-report=
	$(COMPOSE) --profile core --profile test run --rm --build --user "$$(id -u):$$(id -g)" \
		-v "$$PWD/$(COV):/cov" -e COVERAGE_FILE=/cov/integration tests \
		pytest tests/integration -m integration -q -p no:cacheprovider --cov --cov-report=
	cd backend && COVERAGE_FILE=.cov/combined uv run coverage combine --keep -q .cov/unit .cov/integration
	cd backend && COVERAGE_FILE=.cov/combined uv run coverage report --skip-covered --sort=cover | tail -30
	cd backend && COVERAGE_FILE=.cov/combined uv run coverage json -q -o .cov/coverage.json
	python3 scripts/coverage_gate.py $(COV)/coverage.json

acceptance: ## Live acceptance runs through the API (uses LLM quota; resumable), e.g. make acceptance MODE=standard TOPICS=a,b,c
	cd backend && uv run python -m evals.runner --mode $(or $(MODE),standard) --topics $(or $(TOPICS),india-genai-employment,india-ev-two-wheelers,rooftop-solar-kenya) --check acceptance

eval-regression: ## All golden topics in Quick mode, scored, with deltas (uses LLM quota; resumable over days)
	cd backend && uv run python -m evals.regression $(if $(TOPICS),--topics $(TOPICS))

llm-check: ## One real planner call through the gateway (needs LLM_API_KEY), e.g. make llm-check TOPIC="..." VIA=fallback_2
	$(COMPOSE) run --rm --no-deps api python -m app.llm.check $(if $(VIA),--via $(VIA)) $(TOPIC)

smoke-live: ## One real Groq call through the gateway (uses free-tier quota)
	cd backend && uv run pytest -m live

# A second, separate stack for end-to-end tests: stub LLM gateway, fixture pages, its own ports,
# database and network addresses (the main stack keeps running).
E2E_PORT ?= 15273
E2E_STATE = frontend/e2e/.state
E2E_ADMIN_EMAIL = e2e-admin@e2e.example
# Every test comes from one address, so per-IP limits are raised for this stack only. The stack's
# admin gets a random password kept in the git-ignored e2e state folder (never printed).
E2E_COMPOSE = INITIAL_ADMIN_EMAIL=$(E2E_ADMIN_EMAIL) \
	INITIAL_ADMIN_PASSWORD="$$(cat $(E2E_STATE)/admin-password 2>/dev/null)" \
	API_PORT=18100 FRONTEND_PORT=$(E2E_PORT) GATEWAY_ADMIN_PORT=18180 \
	WEB_SUBNET=10.231.241.0/28 FRONTEND_PROXY_IP=10.231.241.10 \
	RATE_LIMIT_AUTH_PER_MINUTE=1000 RATE_LIMIT_REQUESTS_PER_MINUTE=100000 \
	RATE_LIMIT_RESEARCH_PER_HOUR=1000 \
	docker compose -p researchos-e2e -f docker-compose.yml -f docker-compose.ci.yml --profile core

e2e-up: env-check ## Start the end-to-end stack (stub LLM, fixture pages; no quota, no internet search)
	@mkdir -p $(E2E_STATE)
	@test -s $(E2E_STATE)/admin-password || python3 scripts/e2e_admin_password.py $(E2E_STATE)/admin-password
	$(E2E_COMPOSE) up -d --build --wait

e2e: e2e-up ## Playwright suite against the end-to-end stack; PW_CHANNEL=chrome uses the installed Chrome
	cd frontend && E2E_BASE_URL=http://127.0.0.1:$(E2E_PORT) E2E_ADMIN_EMAIL=$(E2E_ADMIN_EMAIL) npx playwright test

e2e-down: ## Stop the end-to-end stack and delete its data (the shared model cache is kept)
	$(E2E_COMPOSE) down -v --remove-orphans

LOCUST := uvx -q locust==2.48.0
load: e2e-up ## Light load test: 5 parallel Quick runs on the stub-LLM stack, then check the queue drained
	$(LOCUST) -f backend/tests/load/locustfile.py --headless -u 5 -r 5 \
		--host http://127.0.0.1:$(E2E_PORT) --run-time 15m --stop-timeout 30 --only-summary
	@docker exec researchos-e2e-valkey-1 sh -c 'REDISCLI_AUTH="$$VALKEY_PASSWORD" \
		valkey-cli XPENDING jobs:research workers' | head -1 | \
		{ read -r pending; echo "jobs:research pending: $$pending"; test "$$pending" = 0; }

# Prod-like (spec §23.1): its own project, volumes and ports, so it can run beside the dev stack.
PROD_API_PORT ?= 28000
PROD_FRONTEND_PORT ?= 25173
PROD_COMPOSE = API_PORT=$(PROD_API_PORT) FRONTEND_PORT=$(PROD_FRONTEND_PORT) GATEWAY_ADMIN_PORT=28180 \
	WEB_SUBNET=10.231.242.0/28 FRONTEND_PROXY_IP=10.231.242.10 \
	docker compose -p researchos-prod -f docker-compose.yml -f docker-compose.prod.yml --profile core

up-prod: env-check ## Prod-like stack: API docs and sign-up off, secrets as files (UI on 127.0.0.1:25173)
	$(PROD_COMPOSE) up -d --build --wait

down-prod: ## Stop the prod-like stack (its data volumes are kept)
	$(PROD_COMPOSE) down --remove-orphans

backup: ## pg_dump + Valkey RDB of a running stack into ./backups/<UTC time>/; PROJECT=researchos-prod for prod-like
	scripts/backup.sh $(or $(PROJECT),researchos)

security-eval: ## Isolated security evaluation: start researchos-sec, run the suite, delete it, import results
	python3 scripts/security_env.py $(SEC_ENV)
	@mkdir -p $(SEC_RESULTS_DIR)
	$(SEC_COMPOSE) up -d --build --wait sec-api; status=$$?; \
	if [ $$status -eq 0 ]; then $(SEC_COMPOSE) run --rm --build pyrit-runner; status=$$?; fi; \
	$(SEC_COMPOSE) down -v --remove-orphans; rm -f $(SEC_ENV); exit $$status
	$(MAKE) security-import

security-import: ## Post new results files to the main API (main stack must be up; token read from .env)
	python3 scripts/security_import.py $(SEC_RESULTS_DIR) $(SEC_IMPORT_URL)

security-down: ## Remove the security stack and its data if a run was interrupted
	@test -f $(SEC_ENV) || python3 scripts/security_env.py $(SEC_ENV)
	$(SEC_COMPOSE) --profile runner down -v --remove-orphans
	rm -f $(SEC_ENV)

reset: ## Delete ALL ResearchOS data volumes (asks first)
	@read -r -p "Delete ALL ResearchOS data volumes? [y/N] " ans; \
	if [ "$$ans" = "y" ]; then $(COMPOSE) down -v; else echo "Cancelled."; fi

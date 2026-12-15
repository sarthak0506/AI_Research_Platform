SHELL := /bin/bash
.DEFAULT_GOAL := help

COMPOSE := docker compose
ACTIONLINT_IMAGE := rhysd/actionlint:1.7.12@sha256:b1934ee5f1c509618f2508e6eb47ee0d3520686341fec936f3b79331f9315667

.PHONY: acceptance eval-regression help setup secrets env-check sync hooks lint typecheck test up down ps logs \
        compose-check smoke integration llm-check smoke-live reset

help: ## List targets
	@grep -hE '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "  %-14s %s\n", $$1, $$2}'

setup: secrets sync hooks ## First-time setup: .env with generated secrets, Python deps, git hooks

secrets: ## Create .env from .env.example and fill __GENERATE__ values (idempotent)
	python3 scripts/envfile.py generate

env-check: ## Check .env against .env.example
	python3 scripts/envfile.py check

sync: ## Install backend dependencies from the lockfile
	uv sync --project backend --locked

hooks: ## Install pre-commit git hooks
	uv run --project backend pre-commit install

lint: ## Lint and format checks, secret scan, workflow lint (stage new files first)
	uv run --project backend pre-commit run --all-files
	@if [ -d .github/workflows ]; then docker run --rm -v "$$PWD:/repo" -w /repo $(ACTIONLINT_IMAGE) -color; fi

typecheck: ## mypy (strict) on backend/app and scripts
	cd backend && uv run mypy

ml-test: ## ml-service type check and tests (downloads the ~70 MB embedding and ~570 MB NLI models once)
	cd ml-service && uv run mypy && uv run pytest -q

research: ## Start one live Quick research run via the API, e.g. make research TOPIC="..." (uses LLM quota)
	python3 scripts/research_run.py $(if $(TOPIC),"$(TOPIC)")

test: ## Unit and repo-consistency tests (no Docker needed)
	cd backend && uv run pytest

up: env-check ## Start the core stack and wait until healthy
	$(COMPOSE) up -d --build --wait

down: ## Stop the stack (data volumes are kept)
	$(COMPOSE) down

ps: ## Show service status
	$(COMPOSE) ps

logs: ## Follow logs, e.g. make logs s=gateway
	$(COMPOSE) logs -f $(s)

compose-check: ## Validate docker-compose.yml against .env.example
	$(COMPOSE) --env-file .env.example config --quiet

smoke: ## Smoke tests against the running stack (no Groq calls)
	cd backend && uv run pytest -m "smoke and not live"

integration: ## Integration tests inside the Compose network (queue, events) against real services
	$(COMPOSE) --profile core --profile test run --rm --build tests

acceptance: ## Live acceptance runs through the API (uses LLM quota; resumable), e.g. make acceptance MODE=standard TOPICS=a,b,c
	cd backend && uv run python -m evals.runner --mode $(or $(MODE),standard) --topics $(or $(TOPICS),india-genai-employment,india-ev-two-wheelers,rooftop-solar-kenya) --check acceptance

eval-regression: ## All golden topics in Quick mode, scored, with deltas (uses LLM quota; resumable over days)
	cd backend && uv run python -m evals.regression $(if $(TOPICS),--topics $(TOPICS))

llm-check: ## One real planner call through the gateway (needs LLM_API_KEY), e.g. make llm-check TOPIC="..." VIA=fallback_2
	$(COMPOSE) run --rm --no-deps api python -m app.llm.check $(if $(VIA),--via $(VIA)) $(TOPIC)

smoke-live: ## One real Groq call through the gateway (uses free-tier quota)
	cd backend && uv run pytest -m live

reset: ## Delete ALL ResearchOS data volumes (asks first)
	@read -r -p "Delete ALL ResearchOS data volumes? [y/N] " ans; \
	if [ "$$ans" = "y" ]; then $(COMPOSE) down -v; else echo "Cancelled."; fi

# ResearchOS Phase 0 (Foundations) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Create the ResearchOS repository with its configuration system, secret tooling, the core Compose
infrastructure (Postgres + pgvector, Valkey, SearXNG, Bifrost gateway), quality gates and CI. Phase 0 is done when
`make up` brings every service to healthy, `make lint typecheck test` passes, and the gateway answers a real Groq call.

**Architecture:** A monorepo. In Phase 0 the only Python code is a small config loader in `backend/app/core/` and a
stdlib-only env tool in `scripts/`. Everything else is infrastructure-as-files: `docker-compose.yml` (profile `core`),
`infrastructure/*` service configs, `config/*.yaml` with `${VAR}` references resolved from `.env`. Tests come in four
kinds: unit, repo-consistency (static checks of config/compose files), smoke (against the running stack) and live
(one real Groq call).

**Tech Stack:** Python 3.12 + uv, PyYAML, pytest, mypy (strict), ruff, pre-commit, detect-secrets; Docker Compose;
`pgvector/pgvector:1.0.0-pg17`, `valkey/valkey:9.2-alpine`, `searxng/searxng:2026.12.12-24d2ed53d`,
`maximhq/bifrost:v2.9.1`; GitHub Actions.

**Spec:** `docs/plan/` (approved 2026-12-15). Phase 0 row of §26 in `09-risks-timeline-roadmap.md`; §10 and §12 in
`04-…`/`05-…`; §15.3a (Bifrost specifics) in `06-…`; §20–§21 in `08-…`; §27 `.env.example` in `10-…`.

## Global Constraints

- Python `>=3.12,<3.13` (ADR-002); dependencies via `uv` with a committed `uv.lock`; no Node in Phase 0.
- No credentials or model names in code or config files. Model IDs live **only** in `.env` (`LLM_MODEL_*`); YAML refers to them as `${LLM_MODEL_LARGE}` etc.
- Provider API keys (`GROQ_API_KEY`) are passed **only** to the `gateway` container. **No service uses `env_file: .env`**; each service lists the variables it needs.
- Every third-party image pinned by digest (`image: name:tag@sha256:…`). Every GitHub Action pinned to a full commit SHA. Workflow `permissions: contents: read`.
- Host ports: gateway dashboard/API `127.0.0.1:${GATEWAY_ADMIN_PORT}` (18080). Postgres and Valkey are **not** published. (`FRONTEND_PORT` 15173 and `API_PORT` 18000 are reserved for Phase 1+.)
- `COMPOSE_PROJECT_NAME=researchos`, `COMPOSE_PROFILES=core`. Networks: `backend` (`internal: true`) and `egress`; only `gateway` and `searxng` join `egress`.
- CI never calls Groq. "Never commit API keys or credentials." `.env` is git-ignored and never printed: tools print variable **names**, never values.
- Project licence Apache-2.0 (§28 Q10 default). SearXNG (AGPL) runs unmodified as a separate container.
- "Never mark an untested feature as completed." The Phase 0 report lists implemented / tested / pending.
- Commit messages end with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.

## Review Focus

1. **Re-running `make secrets` after the user has edited `.env`.** It must keep the pasted Groq key and must not rotate generated secrets. A rotated `POSTGRES_PASSWORD` would lock the app out of an existing volume. Test in Task 3 (`test_generate_preserves_existing_values`).
2. **`.env` saved with CRLF line endings or quoted values** (editors on other OSes, copy-paste). Parsing must give the same values. Test in Task 3 (`test_parse_env_handles_crlf_and_quotes`).
3. **A Postgres volume created before the init script changed.** Init scripts run only on an empty volume, so roles can be silently missing. The smoke test must fail with a hint that names `make reset`. Test in Task 5 (`test_app_roles_exist`).
4. **Running the live test with the Groq placeholder still in `.env`.** It must skip with a clear reason, not fail with a confusing 401. Test in Task 7 (`test_groq_completion_through_gateway`).
5. **A real key pasted into `.env.example` or `config.json` by mistake.** A unit test and the pre-commit secret scan must both catch it. Tests in Task 3 (`test_env_example_secret_values_are_placeholders`) and Task 7 (`test_gateway_config_has_no_literal_secrets`).

---

### Task 1: Repository bootstrap

The repository lives in a **space-free folder**: `/home/stark/Documents/research-os` (§28 Q2 default). The approved
docs move into it.

**Files:**
- Create: `/home/stark/Documents/research-os/` with `.gitignore`, `.editorconfig`, `LICENSE`, `README.md`
- Copy: `/home/stark/Documents/AI Research Platform/docs/` → `research-os/docs/` (includes `plan/` and this plan under `superpowers/plans/`)

**Interfaces:**
- Produces: repo root path `REPO=/home/stark/Documents/research-os`. All later paths are relative to it.

- [ ] **Step 1: Check git identity.** Run `git config --global user.name; git config --global user.email`. If either is empty, stop and ask the user which name/email to use. Never invent one.
- [ ] **Step 2: Create the folder and repo.** `mkdir /home/stark/Documents/research-os && cd /home/stark/Documents/research-os && git init -b main`. Then `cp -r "/home/stark/Documents/AI Research Platform/docs" .`
- [ ] **Step 3: Write `.gitignore`** covering: `.env`, `.env.*` but **not** `.env.example` (`!.env.example`), `.venv/`, `__pycache__/`, `*.py[cod]`, `.pytest_cache/`, `.mypy_cache/`, `.ruff_cache/`, `.coverage*`, `htmlcov/`, `node_modules/`, `dist/`, `security-evaluation/results/`, `*.db`, `.idea/`, `.vscode/`, `docker-compose.override.yml`.
- [ ] **Step 4: Write `.editorconfig`** (utf-8, lf, final newline, 4 spaces for `*.py`, 2 for `*.{yml,yaml,json,md,toml}`, tabs for `Makefile`). Write `LICENSE` with the full Apache-2.0 text, copyright `2026 ResearchOS contributors`. Write `README.md`: one paragraph on what ResearchOS is, "Status: Phase 0 in progress", and a link to `docs/plan/README.md`. Task 9 fills in the quickstart.
- [ ] **Step 5: Verify ignore rules.** Run `touch .env && git check-ignore .env && ! git check-ignore .env.example; rm .env`. Expected: prints `.env` and exits 0.
- [ ] **Step 6: Commit.** `git add -A && git commit -m "chore: bootstrap repository with approved plan docs"`.

---

### Task 2: Backend project, quality tooling and config loader

**Files:**
- Create: `backend/pyproject.toml`, `backend/uv.lock`, `.python-version` (content `3.12`), `ruff.toml`, `.pre-commit-config.yaml`, `.secrets.baseline`, `Makefile`
- Create: `backend/app/__init__.py`, `backend/app/core/__init__.py`, `backend/app/core/config_files.py`
- Test: `backend/tests/conftest.py`, `backend/tests/unit/test_config_files.py`

**Interfaces:**
- Produces (in `app.core.config_files`):
  - `class ConfigError(Exception)`
  - `def load_yaml_config(path: Path, env: Mapping[str, str]) -> dict[str, Any]`
  - `def env_references(path: Path) -> set[str]`: names referenced as `${NAME}` in the raw file text
- Produces (in `backend/tests/conftest.py`): fixture `repo_root() -> Path` (= `Path(__file__).resolve().parents[2]`)
- Produces Makefile targets: `lint`, `typecheck`, `test` (later tasks add more)

- [ ] **Step 1: Create the project.** `uv init --app --no-workspace --name researchos-backend backend` (or write `pyproject.toml` by hand), set `requires-python = ">=3.12,<3.13"`, then `cd backend && uv add pyyaml && uv add --dev pytest mypy types-PyYAML pre-commit`. Keep only `pyproject.toml` from what `uv init` generates: delete its sample `main.py`, `README.md` and `backend/.python-version` (the root `.python-version` is the single source).
- [ ] **Step 2: Configure the tools** in `backend/pyproject.toml`:
  - `[tool.pytest.ini_options]`: `testpaths = ["tests"]`, `pythonpath = [".", "../scripts"]`, `addopts = "-ra --strict-markers -m 'not smoke and not live'"`. Markers: `smoke` (needs `make up`), `internet` (needs outbound internet from containers), `live` (calls Groq, spends free-tier quota).
  - `[tool.mypy]`: `strict = true`, `python_version = "3.12"`, `files = ["app", "../scripts"]`.
  - Root `ruff.toml`: `target-version = "py312"`, `line-length = 100`; lint `select = ["E","W","F","I","B","UP","S","SIM","PT","RUF"]`; per-file-ignores `"backend/tests/**" = ["S101","S603","S607"]`.
- [ ] **Step 3: Write `.pre-commit-config.yaml`:**
  - `pre-commit/pre-commit-hooks` `v6.0.0`: `check-yaml`, `check-json`, `check-toml`, `end-of-file-fixer`, `trailing-whitespace`, `check-added-large-files` (`--maxkb=500`), `check-merge-conflict`, `detect-private-key`.
  - `astral-sh/ruff-pre-commit` `v0.17.7`: `ruff-check` (`--fix`), `ruff-format`.
  - `Yelp/detect-secrets` `v1.5.0`: `detect-secrets` with `args: ["--baseline", ".secrets.baseline"]`, `exclude: uv\.lock$`.

  Then pin each hook to a commit SHA: `uv run --project backend pre-commit autoupdate --freeze`. Create the baseline: `uvx detect-secrets==1.5.0 scan --exclude-files 'uv\.lock$' > .secrets.baseline`. Open it and confirm `results` lists nothing (or only placeholders).
- [ ] **Step 4: Write the `Makefile`.** Recipes run from the repo root; quote paths.
  - `lint`: `uv run --project backend pre-commit run --all-files`, then actionlint once `.github/` exists (Task 8 adds that line). pre-commit only checks files git knows about, so stage new files (`git add -A`) before running it.
  - `typecheck`: `cd backend && uv run mypy`.
  - `test`: `cd backend && uv run pytest`.
  - `help` is the default goal and lists targets.
- [ ] **Step 5: Write the failing tests** in `backend/tests/unit/test_config_files.py` (each writes a YAML file to `tmp_path`):

```python
def test_whole_reference_to_integer_becomes_int(tmp_path): ...       # {"rpm": "${Q}"}, Q="10"      -> {"rpm": 10}
def test_whole_reference_to_decimal_becomes_float(tmp_path): ...     # "${P}", P="0.5"              -> 0.5
def test_whole_reference_to_model_id_stays_string(tmp_path): ...     # "${M}", M="groq/openai/gpt-oss-120b" -> same str
def test_boolean_like_values_stay_strings(tmp_path): ...             # "${B}", B="on" -> "on"; B="true" -> "true"
def test_embedded_reference_is_text_substitution(tmp_path): ...      # "a-${A}-b", A="10" -> "a-10-b" (str)
def test_nested_lists_and_mappings_are_interpolated(tmp_path): ...   # {"x": [{"y": "${A}"}]}, A="1" -> {"x": [{"y": 1}]}
def test_empty_value_stays_empty_string(tmp_path): ...               # "${E}", E="" -> ""
def test_missing_variables_are_all_reported(tmp_path): ...           # refs A, B unset -> ConfigError; str(exc) contains "A", "B" and the file name
def test_non_mapping_document_is_rejected(tmp_path): ...             # "- 1\n- 2" -> ConfigError
def test_env_references_lists_each_name_once(tmp_path): ...          # "${A} ${B} ${A}" -> {"A", "B"}
```

- [ ] **Step 6: Run them and watch them fail.** `cd backend && uv run pytest tests/unit -v`. Expected: collection error (`ModuleNotFoundError: app.core.config_files`).
- [ ] **Step 7: Implement `app/core/config_files.py`.** Rules (they are the spec for the tests above):
  - A reference matches `\$\{([A-Z][A-Z0-9_]*)\}`. Parse with `yaml.safe_load`, then walk dicts and lists recursively.
  - A string that is **exactly one** reference becomes `int` if the value matches `^-?\d+$`, `float` if it matches `^-?\d+\.\d+$`, otherwise stays the raw string. Do not use YAML typing for env values: YAML 1.1 turns `on`/`no` into booleans.
  - A reference inside a longer string is substituted as text.
  - Collect every missing name, then raise one `ConfigError("missing environment variables: A, B (in llm.yaml)")` with names sorted.
  - If the top-level document is not a mapping, raise `ConfigError`.
- [ ] **Step 8: Run all gates.** `git add -A` first (pre-commit only sees tracked or staged files). `make test` → all 10 pass. `make typecheck` → `Success: no issues found`. `make lint` → all hooks `Passed`.
- [ ] **Step 9: Commit.** `git add -A && git commit -m "feat(backend): add config loader with env interpolation and quality tooling"`.

---

### Task 3: `.env.example` and the secrets tool

**Files:**
- Create: `.env.example`, `scripts/envfile.py`
- Modify: `Makefile` (targets `secrets`, `env-check`, `setup`), `docs/plan/10-configuration-inputs-costs.md` §27 (record the amendments below)
- Test: `backend/tests/tooling/test_envfile.py`, `backend/tests/repo/test_env_example.py`

**Interfaces:**
- Produces (module `envfile`, importable in tests thanks to `pythonpath`; stdlib only):
  - `def parse_env(text: str) -> dict[str, str]`
  - `def generate_secrets(text: str, token: Callable[[], str] = default_token) -> tuple[str, list[str]]` returns the new text and the generated names, in order
  - `def default_token() -> str` returns `secrets.token_hex(32)` (64 hex characters)
  - CLI: `python3 scripts/envfile.py generate [--env .env] [--example .env.example]` and `python3 scripts/envfile.py check [--env .env] [--example .env.example]`
- Placeholders: `__GENERATE__` → `token()`; `__GENERATE:<prefix>__` → `<prefix>` + `token()`, matched by `^__GENERATE(?::([A-Za-z0-9_-]+?))?__$`; `__FROM_<WHERE>__` means the user fills it in.

- [ ] **Step 1: Write `.env.example`** with the exact content of §27, plus these amendments:
  - `GATEWAY_API_KEY=__GENERATE:sk-bf-__`. Bifrost virtual keys need the `sk-bf-` prefix for `Authorization: Bearer` (§15.3a).
  - After `POSTGRES_PASSWORD`, add `POSTGRES_MIGRATOR_PASSWORD=__GENERATE__`, `POSTGRES_APP_PASSWORD=__GENERATE__` and `POSTGRES_READONLY_PASSWORD=__GENERATE__`, for the roles `app_migrator`, `app_rw` and `readonly` (§13.1).

  Copy the same amendments into §27 of `docs/plan/10-configuration-inputs-costs.md`.
- [ ] **Step 2: Write the failing tests** in `backend/tests/tooling/test_envfile.py`:

```python
def test_parse_env_strips_inline_comments(): ...        # "A=1   # c\nB=x#y\n# z\n\nC=\n" -> {"A": "1", "B": "x#y", "C": ""}
def test_parse_env_handles_crlf_and_quotes(): ...       # 'A="q v"\r\nB=\'s\'\r\n' -> {"A": "q v", "B": "s"}
def test_generate_replaces_only_placeholders(): ...     # token=lambda: "T"; "A=__GENERATE__  # c\nB=keep\n" -> "A=T  # c\nB=keep\n", ["A"]
def test_generate_prefix_placeholder(): ...             # "K=__GENERATE:sk-bf-__\n" -> value "sk-bf-T"
def test_generate_preserves_existing_values(): ...      # running twice changes nothing; a filled GROQ_API_KEY=gsk_x survives
def test_generated_values_are_unique(): ...             # default_token over 3 placeholders -> 3 distinct 64-hex values
def test_cli_generate_creates_env_with_mode_600(tmp_path): ...   # subprocess; (env.stat().st_mode & 0o777) == 0o600
def test_cli_generate_appends_keys_missing_from_env(tmp_path): ...  # example gains NEW=__GENERATE__ -> appended to .env and filled
def test_cli_generate_never_prints_values(tmp_path): ...  # stdout lists names; no generated value appears in stdout/stderr
def test_cli_check_fails_on_ungenerated_or_missing(tmp_path): ...  # leftover __GENERATE__ -> exit 1; key missing vs example -> exit 1, names shown
def test_cli_check_warns_on_from_placeholders(tmp_path): ...       # GROQ_API_KEY=__FROM_X__ -> exit 0, name printed on stderr
```

  And in `backend/tests/repo/test_env_example.py`:

```python
def test_env_example_parses_and_has_core_keys(repo_root): ...   # COMPOSE_PROJECT_NAME == "researchos"; GATEWAY_BASE_URL == "http://gateway:8080/v1"
def test_env_example_secret_values_are_placeholders(repo_root): ...
    # every key ending in _KEY, _SECRET, _PASSWORD, _TOKEN or _SALT has value "" or a __GENERATE…__/__FROM_…__ placeholder
def test_model_ids_only_in_llm_model_vars(repo_root): ...       # values containing "gpt-oss"/"qwen"/"llama" appear only under LLM_MODEL_* or SEC_*_MODEL keys
```

- [ ] **Step 3: Run them and watch them fail.** `cd backend && uv run pytest tests/tooling tests/repo -v`. Expected: `ModuleNotFoundError: envfile` (tooling); the repo tests pass already or fail only on missing amendments.
- [ ] **Step 4: Implement `scripts/envfile.py`.**
  - Line grammar: `KEY=VALUE[<spaces># comment]`, where `KEY` matches `[A-Z][A-Z0-9_]*`. A `#` starts a comment only when preceded by whitespace. Strip matching outer quotes. Strip `\r`. Skip blank and `#` lines.
  - `generate` rewrites only the value token and keeps spacing and comments.
  - CLI `generate`: create `.env` from the example if it is absent; append example lines for keys missing from `.env`; fill placeholders; write with mode `0o600`; print `generated: NAME, …` or `nothing to generate`.
  - CLI `check`: exit 1 listing missing keys and leftover `__GENERATE…__` names; exit 0 otherwise. Print `still to fill in: NAME, …` on stderr for `__FROM_…__` values.
- [ ] **Step 5: Add Makefile targets.** `secrets` runs `python3 scripts/envfile.py generate`. `env-check` runs `python3 scripts/envfile.py check`. `setup` runs `secrets`, then `uv sync --project backend --locked`, then `uv run --project backend pre-commit install`.
- [ ] **Step 6: Run the gates.** `git add -A && make test typecheck lint` → all pass. If detect-secrets flags `.env.example` lines, refresh the baseline (`uvx detect-secrets==1.5.0 scan --baseline .secrets.baseline --exclude-files 'uv\.lock$'`) and confirm every new entry is a placeholder line, never a real value. Then `make setup` for real. Expected: `.env` exists with mode 600 and stdout lists generated names. `make env-check` exits 0 and warns about `GROQ_API_KEY` and the `LANGFUSE_*` keys.
- [ ] **Step 7: Ask the user to put their Groq key into `.env` themselves** (`GROQ_API_KEY=...`). Never ask for it in chat, and never print `.env`.
- [ ] **Step 8: Commit.** `git add -A && git commit -m "feat: add .env.example and secrets generator"` (`.env` stays untracked; confirm with `git status`).

---

### Task 4: `config/llm.yaml` and `config/research_modes.yaml`

Phase 0 creates only the config files whose values the spec already fixes. `credibility`, `guardrails`, `evaluation` and
`cache` YAMLs are created in the phases that read them, so no file sits untested.

**Files:**
- Create: `config/llm.yaml`, `config/research_modes.yaml`
- Test: `backend/tests/repo/test_config_contents.py`

**Interfaces:**
- Consumes: `load_yaml_config`, `env_references` (Task 2); `parse_env` (Task 3)
- Produces: `config/llm.yaml` top-level keys `version`, `defaults`, `models`, `aliases`. Alias names: `planner, extractor, synthesizer, writer, verifier, judge, moderator, rails_check`. Profile names: `large, small, moderation, fallback, fallback_moderation`.
- Produces: `config/research_modes.yaml` = `version: 1`, `modes: {quick, standard, deep}`. Each mode has `sub_questions`, `sources: {initial_cap, extra_for_gaps}`, `max_pages_fetched`, `loops: {verify_to_search, verify_to_writer}`, `plan_approval` (`disabled` | `optional` | `enabled_by_default`), `judge_calls`, `tokens: {typical, hard_cap}`, `llm_calls: {typical, hard_cap}`, `wall_clock_limit_s`.

- [ ] **Step 1: Write the failing tests:**

```python
def test_llm_yaml_resolves_with_env_example(repo_root): ...
    # models.large.id == example["LLM_MODEL_LARGE"]; models.large.quota.rpm == 10 (int); models.fallback.local is True
def test_aliases_use_defined_profiles(repo_root): ...      # alias set == the 8 names; every primary/fallback ∈ models
def test_alias_params_match_spec(repo_root): ...           # writer: reasoning_effort "medium", max_tokens 2500, temperature 0.4, timeout_s 90;
                                                           # extractor: max_tokens 1200, temperature 0; moderator: max_tokens 300
def test_config_files_contain_no_model_ids(repo_root): ... # raw text of config/*.yaml has no match for r"gpt-oss|qwen|llama|groq/|ollama/"
def test_config_references_exist_in_env_example(repo_root): ...  # env_references(f) ⊆ parse_env(.env.example) keys, for each config/*.yaml
@pytest.mark.parametrize("mode,expected", [...])
def test_research_modes_match_spec(repo_root, mode, expected): ...
    # quick:    3, (6,0), 12, (0,1), "disabled",           1, (40000,60000),   (10,15), 300
    # standard: 5, (12,2), 30, (1,2), "optional",          2, (110000,150000), (20,30), 900
    # deep:     8, (24,4), 60, (2,2), "enabled_by_default", 3, (250000,320000), (40,60), 2400
```

- [ ] **Step 2: Run and watch them fail.** `cd backend && uv run pytest tests/repo/test_config_contents.py -v`. Expected: FileNotFoundError for `config/llm.yaml`.
- [ ] **Step 3: Write `config/llm.yaml`** with the exact content of §15.2 in `06-gateway-guardrails-evaluation.md` (version 3, defaults, 5 model profiles with `${LLM_MODEL_*}`/`${QUOTA_*}`, prices, 8 aliases). Write `config/research_modes.yaml` from the §4.5 table using the schema above.
- [ ] **Step 4: Run the gates.** `make test typecheck lint` → all pass.
- [ ] **Step 5: Commit.** `git add -A && git commit -m "feat(config): add LLM alias and research mode configuration"`.

---

### Task 5: Compose core datastores (Postgres + pgvector, Valkey)

**Files:**
- Create: `docker-compose.yml`, `infrastructure/postgres/initdb/01-init.sh`, `infrastructure/valkey/valkey.conf`
- Modify: `Makefile` (targets `up`, `down`, `ps`, `logs`, `smoke`, `compose-check`, `reset`)
- Test: `backend/tests/repo/test_compose_file.py`, `backend/tests/smoke/conftest.py`, `backend/tests/smoke/test_datastores.py`

**Interfaces:**
- Consumes: `parse_env` (Task 3)
- Produces (smoke `conftest.py`):
  - `def compose(*args: str, env: Mapping[str, str] | None = None) -> subprocess.CompletedProcess[str]` runs `docker compose <args>` in the repo root (`text=True`, `capture_output=True`, `timeout=120`, no `check`)
  - `def compose_exec(service: str, *cmd: str, env: Mapping[str, str] | None = None) -> subprocess.CompletedProcess[str]` runs `docker compose exec -T [-e K=V …] <service> <cmd>`
  - fixture `dotenv() -> dict[str, str]` parses the repo `.env`
  - `def project_name() -> str` returns `json.loads(compose("config", "--format", "json").stdout)["name"]` (never print that output: it contains interpolated secrets)
  - fixture `require() -> Callable[[str], None]`: checks `docker compose ps --status running --services` once per session; calling `require("postgres")` runs `pytest.fail("postgres is not running: run `make up` first")` when that service is absent. Every smoke test calls `require(<service>)` first.
- Produces in Compose: networks `backend` (`internal: true`) and `egress`; volumes `pg-data`, `valkey-data`; services `postgres` and `valkey`, both `profiles: ["core", "full"]`.

- [ ] **Step 1: Write the failing static tests** (parse `docker-compose.yml` with PyYAML; no Docker needed):

```python
def test_no_service_loads_the_env_file(repo_root): ...           # no service has "env_file"
def test_images_are_pinned_by_digest(repo_root): ...             # every service image contains "@sha256:"
def test_datastores_are_not_published(repo_root): ...            # postgres, valkey have no "ports"
def test_published_ports_bind_to_localhost(repo_root): ...       # every "ports" entry starts with "127.0.0.1:"
def test_backend_network_is_internal(repo_root): ...             # networks.backend.internal is True
def test_long_running_services_have_healthchecks(repo_root): ... # every service has "healthcheck"
def test_compose_variables_exist_in_env_example(repo_root): ...  # names in ${NAME…} ⊆ .env.example keys
def test_services_are_in_core_profile(repo_root): ...            # "core" in profiles for every service
```

- [ ] **Step 2: Run and watch them fail** (`FileNotFoundError: docker-compose.yml`).
- [ ] **Step 3: Write `docker-compose.yml`** with top-level `name: researchos`.

  | Service | Image | Networks | Environment (only these) | Volumes | Healthcheck |
  |---|---|---|---|---|---|
  | `postgres` | `pgvector/pgvector:1.0.0-pg17@sha256:5b07d56d9dff59b4dcfa6bb385f1870c9c4a2f30389bab4444e8d361e0739061` | `backend` | `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_MIGRATOR_PASSWORD`, `POSTGRES_APP_PASSWORD`, `POSTGRES_READONLY_PASSWORD`, `TZ` | `pg-data:/var/lib/postgresql/data`, `./infrastructure/postgres/initdb:/docker-entrypoint-initdb.d:ro` | `pg_isready -U "$${POSTGRES_USER}" -d "$${POSTGRES_DB}"`, interval 10s, retries 10 |
  | `valkey` | `valkey/valkey:9.2-alpine@sha256:ae04a5023e8dcdcf6aee74542ca38e1e55769bad888e7b2fb99c232b6a63b21a` | `backend` | `VALKEY_PASSWORD` (for the healthcheck) | `valkey-data:/data`, `./infrastructure/valkey/valkey.conf:/usr/local/etc/valkey/valkey.conf:ro` | `valkey-cli --no-auth-warning -a "$${VALKEY_PASSWORD}" ping \| grep -q PONG` |

  - Valkey `command: ["valkey-server", "/usr/local/etc/valkey/valkey.conf", "--requirepass", "${VALKEY_PASSWORD}", "--maxmemory", "${VALKEY_MAXMEMORY}"]`. The array form keeps the image's entrypoint, which drops root.
  - `restart: unless-stopped` on both.
- [ ] **Step 4: Write `infrastructure/valkey/valkey.conf`:** `appendonly yes`, `appendfsync everysec`, `maxmemory-policy volatile-lru`, `save ""`. Its ACL user is deferred to Phase 1, when the app's command needs are known.
- [ ] **Step 5: Write `infrastructure/postgres/initdb/01-init.sh`** (`set -euo pipefail`; `psql -v ON_ERROR_STOP=1` with the three passwords passed as `-v` variables). It does exactly this:
  - Extensions in `$POSTGRES_DB`: `vector`, `citext`, `pg_trgm`.
  - Roles (all `LOGIN`): `app_migrator` (DDL owner), `app_rw` (application), `readonly` (Grafana/analytics).
  - `ALTER SCHEMA public OWNER TO app_migrator`; `CREATE SCHEMA langgraph AUTHORIZATION app_migrator`; `GRANT CONNECT ON DATABASE` to all three; `GRANT USAGE ON SCHEMA public, langgraph TO app_rw`; `GRANT USAGE ON SCHEMA public TO readonly`.
  - `ALTER DEFAULT PRIVILEGES FOR ROLE app_migrator`:
    - in `public` and `langgraph`: tables `SELECT, INSERT, UPDATE, DELETE` and sequences `USAGE, SELECT` to `app_rw`;
    - in `public`: tables `SELECT` to `readonly`.
  - `app_rw` and `readonly` get **no** `CREATE` on any schema.
- [ ] **Step 6: Add Makefile targets:**
  - `up`: `env-check`, then `docker compose up -d --wait`.
  - `down`: `docker compose down`.
  - `ps`.
  - `logs`: `docker compose logs -f $(s)`.
  - `compose-check`: `docker compose --env-file .env.example config --quiet`.
  - `smoke`: `cd backend && uv run pytest -m "smoke and not live"`.
  - `reset`: prompt `Delete ALL ResearchOS data volumes? [y/N]` and run `docker compose down -v` only on `y`.
- [ ] **Step 7: Run the static tests.** `make test compose-check` → pass.
- [ ] **Step 8: Write the smoke tests** in `backend/tests/smoke/test_datastores.py` (module-level `pytestmark = pytest.mark.smoke`):

```python
def test_postgres_extensions_installed(): ...      # psql -tAc "select extname from pg_extension" ⊇ {"vector","citext","pg_trgm"}
def test_app_roles_exist(): ...                    # {"app_migrator","app_rw","readonly"} ⊆ pg_roles;
                                                   # failure message: "roles missing: volume predates init script; run `make reset`"
def test_langgraph_schema_owned_by_migrator(): ... # select nspowner::regrole from pg_namespace where nspname='langgraph' -> "app_migrator"
@pytest.mark.parametrize("role,var", [("app_migrator","POSTGRES_MIGRATOR_PASSWORD"),("app_rw","POSTGRES_APP_PASSWORD"),("readonly","POSTGRES_READONLY_PASSWORD")])
def test_roles_log_in_over_the_network(dotenv, role, var): ...
    # compose("run","--rm","--no-deps","-T","--entrypoint","psql","postgres", f"postgresql://{role}:{pw}@postgres:5432/researchos","-tAc","select current_user") -> stdout == role
def test_app_rw_cannot_create_tables(dotenv): ...  # same URL style as app_rw: "create table t(x int)" -> returncode != 0, "permission denied" in stderr
def test_valkey_requires_auth(): ...               # compose_exec("valkey","valkey-cli","ping") -> "NOAUTH" in stdout+stderr
def test_valkey_eviction_and_persistence(dotenv): ...  # CONFIG GET maxmemory-policy -> "volatile-lru"; CONFIG GET appendonly -> "yes"
def test_backend_network_is_internal_at_runtime(): ... # docker network inspect f"{project_name()}_backend" -f '{{.Internal}}' -> "true"
```

- [ ] **Step 9: Bring the stack up and run the smoke tests.** `make up` → both services `Healthy`. `make smoke` → all pass. Then check that the default suite skips them: `make test` passes without Docker calls.
- [ ] **Step 10: Commit.** `git add -A && git commit -m "feat(infra): add Postgres+pgvector and Valkey with roles, health checks and smoke tests"`.

---

### Task 6: SearXNG

**Files:**
- Create: `infrastructure/searxng/settings.yml`
- Modify: `docker-compose.yml` (service `searxng`, volume `searxng-cache`)
- Test: `backend/tests/smoke/test_searxng.py`

**Interfaces:**
- Consumes: `compose_exec`, `require` (Task 5)
- Produces: service `searxng` reachable at `http://searxng:8080` (`SEARXNG_URL`) on `backend`; outbound via `egress`. JSON API: `GET /search?q=<q>&format=json`.

- [ ] **Step 1: Write the failing smoke tests:**

```python
pytestmark = pytest.mark.smoke
def test_searxng_healthz(): ...                    # compose_exec("searxng","wget","-q","-O","-","http://127.0.0.1:8080/healthz") -> returncode 0
def test_searxng_not_published(): ...              # compose("port","searxng","8080") -> returncode != 0 or empty stdout
@pytest.mark.internet
def test_searxng_returns_json(): ...               # wget ".../search?q=generative+ai+employment+india&format=json"
                                                   # -> json.loads(stdout); isinstance(data["results"], list); data["query"] matches
```

- [ ] **Step 2: Run and watch them fail.** `make smoke` → `searxng is not running`.
- [ ] **Step 3: Write `infrastructure/searxng/settings.yml`:**
  - `use_default_settings: true`
  - `general.instance_name: "ResearchOS"`
  - `server: {limiter: false, image_proxy: false, public_instance: false, method: "GET"}`
  - `search.formats: [html, json]`
  - `valkey.url: false`

  Do **not** set `server.secret_key` here. The secret comes from `SEARXNG_SECRET`, and if that override fails, SearXNG refuses to start on its default key instead of running with a weak one.
- [ ] **Step 4: Add the service:**
  - image `searxng/searxng:2026.12.12-24d2ed53d@sha256:2c7656ab9a5f6d50783c9345174d126c070de859ac784045b603b90db7effcd0`
  - networks `backend`, `egress`; no `ports`
  - environment `SEARXNG_SECRET`, `SEARXNG_BASE_URL=http://searxng:8080/`
  - volumes `./infrastructure/searxng/settings.yml:/etc/searxng/settings.yml:ro`, `searxng-cache:/var/cache/searxng`
  - `cap_drop: [ALL]`, `cap_add: [CHOWN, SETGID, SETUID]`
  - healthcheck `wget -q -O /dev/null http://127.0.0.1:8080/healthz || exit 1`, start_period 20s

  If the entrypoint refuses the read-only settings mount, mount it read-write and note that in the Phase 0 report.
- [ ] **Step 5: Run the gates.** `make up` → searxng `Healthy`. `make smoke` → all pass, including `test_searxng_returns_json`. If engines are rate-limited and `results` is empty, the test still passes on shape; record the result count in the report. `make test compose-check` → pass.
- [ ] **Step 6: Commit.** `git add -A && git commit -m "feat(infra): add SearXNG with JSON API on internal network"`.

---

### Task 7: Bifrost gateway (Groq)

Ollama is **not** configured here: Phase 2 owns the fallback chain (§15.3a has the note on private addresses).

**Files:**
- Create: `infrastructure/gateway/bifrost/config.json`
- Modify: `docker-compose.yml` (service `gateway`, volume `gateway-data`), `Makefile` (target `smoke-live`)
- Test: `backend/tests/repo/test_gateway_config.py`, `backend/tests/smoke/test_gateway.py`

**Interfaces:**
- Consumes: `parse_env`, smoke helpers (Tasks 3, 5)
- Produces: OpenAI-compatible endpoint `http://gateway:8080/v1` (= `GATEWAY_BASE_URL`) inside Compose, and `http://127.0.0.1:${GATEWAY_ADMIN_PORT}/v1` on the host. Auth is `Authorization: Bearer ${GATEWAY_API_KEY}`. Model names use the `provider/model` form, taken from `LLM_MODEL_*`.

- [ ] **Step 1: Write the failing static tests:**

```python
def test_gateway_config_has_no_literal_secrets(repo_root): ...  # every provider key "value" and virtual key "value" starts with "env."
def test_gateway_env_refs_exist_in_env_example(repo_root): ...  # all "env.NAME" strings ⊆ .env.example keys
def test_gateway_is_file_only_and_enforces_auth(repo_root): ... # config_store.enabled is False; client.enforce_auth_on_inference is True;
                                                                # client.disable_content_logging is True
def test_gateway_config_has_no_model_ids(repo_root): ...        # every "models"/"allowed_models" list == ["*"]
def test_gateway_retries_match_spec(repo_root): ...             # providers.groq.network_config: max_retries 2, retry_backoff_initial 1000, retry_backoff_max 8000
def test_allowed_origins_match_admin_port(repo_root): ...       # client.allowed_origins == [f"http://127.0.0.1:{p}", f"http://localhost:{p}"], p = GATEWAY_ADMIN_PORT
def test_only_gateway_receives_provider_keys(repo_root): ...    # in docker-compose.yml, GROQ_API_KEY appears only in services.gateway.environment
```

- [ ] **Step 2: Run and watch them fail** (`FileNotFoundError: …config.json`).
- [ ] **Step 3: Write `infrastructure/gateway/bifrost/config.json`:**

```json
{
  "$schema": "https://www.getbifrost.ai/schema",
  "client": {
    "enforce_auth_on_inference": true,
    "disable_content_logging": true,
    "allowed_origins": ["http://127.0.0.1:18080", "http://localhost:18080"]
  },
  "config_store": { "enabled": false },
  "logs_store": { "enabled": true, "type": "sqlite", "config": { "path": "/app/data/logs.db" } },
  "providers": {
    "groq": {
      "keys": [{ "name": "groq-primary", "value": "env.GROQ_API_KEY", "models": ["*"], "weight": 1.0 }],
      "network_config": { "max_retries": 2, "retry_backoff_initial": 1000, "retry_backoff_max": 8000 }
    }
  },
  "governance": {
    "virtual_keys": [{
      "id": "vk-researchos-app", "name": "researchos-app", "value": "env.GATEWAY_API_KEY", "is_active": true,
      "provider_configs": [{ "provider": "groq", "weight": 1.0, "allowed_models": ["*"], "key_ids": ["*"] }]
    }]
  }
}
```

- [ ] **Step 4: Add the service:**
  - image `maximhq/bifrost:v2.9.1@sha256:f258ac001ad64e708be5b477f1648683cc1edc6dbe693aa48195a0526caa7fac`
  - networks `backend`, `egress`; ports `"127.0.0.1:${GATEWAY_ADMIN_PORT}:8080"`
  - environment `GROQ_API_KEY`, `GATEWAY_API_KEY`, `LOG_LEVEL=info`, `LOG_STYLE=json`
  - volumes `gateway-data:/app/data`, `./infrastructure/gateway/bifrost/config.json:/app/data/config.json:ro`
  - healthcheck `wget -q -O /dev/null http://127.0.0.1:8080/health || exit 1` (same as the image's), start_period 10s
- [ ] **Step 5: Run the static gates.** `make test compose-check` → pass.
- [ ] **Step 6: Write the smoke and live tests.** Host calls go to `http://127.0.0.1:{GATEWAY_ADMIN_PORT}` using `urllib.request`. Body: `{"model": dotenv["LLM_MODEL_SMALL"], "messages": [{"role": "user", "content": "Reply with the single word: pong"}], "max_tokens": 300, "reasoning_effort": "low"}`.

```python
@pytest.mark.smoke
def test_gateway_health(dotenv): ...                       # GET /health -> 200
@pytest.mark.smoke
def test_gateway_rejects_missing_virtual_key(dotenv): ...  # POST /v1/chat/completions without auth -> HTTPError code in (401, 403)
@pytest.mark.smoke
def test_gateway_rejects_wrong_virtual_key(dotenv): ...    # Bearer "sk-bf-" + "0"*64 -> code in (401, 403)
@pytest.mark.live
def test_groq_completion_through_gateway(dotenv): ...
    # pytest.skip("GROQ_API_KEY not set in .env") when value is "" or starts with "__";
    # with Bearer GATEWAY_API_KEY -> 200; choices[0].message.content is a non-empty str
    #   (on failure the message shows status, finish_reason and the first 300 chars of the body);
    # response header "x-bifrost-routing-info-provider" == "groq"
```

  Add Makefile target `smoke-live`: `cd backend && uv run pytest -m live`.
- [ ] **Step 7: Run against the real stack.** `make up` → gateway `Healthy`. `make smoke` → all pass. Contingency: if a request **without** a key is not rejected in file-only mode, switch to `"config_store": {"enabled": true, "type": "sqlite", "config": {"path": "/app/data/config.db"}}` with top-level `"source_of_truth": "config.json"`, re-run, and record this in ADR-001.
- [ ] **Step 8: Run the live test** (only after the user has added their Groq key; uses 1 request of free-tier quota). `make smoke-live` → pass. If Bifrost rejects the `groq/openai/gpt-oss-20b` model form, find the accepted form and change **only** `.env.example` `LLM_MODEL_*` values and §27, never code.
- [ ] **Step 9: Record the gateway's real behaviour** for ADR-001. Run the same request with `curl -si` (key read from `.env` by the shell; never echo it) and note: which `x-ratelimit-*` and `retry-after` headers arrive, the `x-bifrost-*` headers, and the 401 body format.
- [ ] **Step 10: Commit.** `git add -A && git commit -m "feat(infra): add Bifrost gateway with Groq provider and virtual-key auth"`.

---

### Task 8: CI workflow and Dependabot

**Files:**
- Create: `.github/workflows/ci.yml`, `.github/dependabot.yml`
- Modify: `Makefile` (`lint` also runs actionlint)

**Interfaces:**
- Consumes: Makefile targets `lint`, `typecheck`, `test`, `compose-check`, `secrets`; pytest markers.

- [ ] **Step 1: Write `.github/workflows/ci.yml`:**
  - Triggers: `push` to `main`, `pull_request`. Workflow-level `permissions: contents: read`. `concurrency: {group: ci-${{ github.ref }}, cancel-in-progress: true}`.
  - Action pins:
    - `actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1` with `persist-credentials: false`
    - `astral-sh/setup-uv@36300bab3f61b84e19f32b6bd26b7897f3c7e951 # v10.4.2` with `python-version: "3.12"`, `enable-cache: true`
  - Job `quality` (ubuntu-24.04, timeout 15 min): checkout, setup-uv, `uv sync --project backend --locked`, `make lint`, `make typecheck`, `make test`, `make compose-check`.
  - Job `infra-smoke` (needs `quality`, timeout 20 min): checkout, setup-uv, `uv sync --project backend --locked`, `make secrets`, `docker compose up -d --wait`, `cd backend && uv run pytest -m "smoke and not internet and not live"`. On failure: `docker compose logs --no-color`. Always: `docker compose down -v`. The Groq key stays a placeholder, so the gateway starts but never reaches Groq.
- [ ] **Step 2: Add actionlint to `make lint`:** `docker run --rm -v "$$PWD:/repo" -w /repo rhysd/actionlint:1.7.12@sha256:b1934ee5f1c509618f2508e6eb47ee0d3520686341fec936f3b79331f9315667 -color`.
- [ ] **Step 3: Write `.github/dependabot.yml`** (version 2, weekly): ecosystems `uv` (directory `/backend`), `docker-compose` (`/`), `github-actions` (`/`).
- [ ] **Step 4: Rehearse CI locally.** `make lint typecheck test compose-check` → pass (actionlint prints nothing). Then repeat the `infra-smoke` job on a fresh clone with fresh volumes, which also proves the Postgres init script on an empty volume:
  - `make down` (frees port 18080; the dev volumes are kept).
  - `D=$(mktemp -d) && git clone . "$D/ros" && cd "$D/ros" && export COMPOSE_PROJECT_NAME=researchos-ci` (the shell variable overrides `.env`, so the dev project's volumes are never touched).
  - `make secrets && uv sync --project backend --locked && docker compose up -d --wait && (cd backend && uv run pytest -m "smoke and not internet and not live"); docker compose down -v`.

  Expected: all pass. Then `cd` back and `make up`. The real CI run is checked after the push in Task 9.
- [ ] **Step 5: Commit.** `git add -A && git commit -m "ci: add lint, typecheck, test and infra smoke workflow with pinned actions"`.

---

### Task 9: ADRs, README, Phase 0 verification and report

**Files:**
- Create: `docs/adr/0001-llm-gateway-bifrost.md`, `docs/adr/0002-python-3-12.md`, `docs/progress/phase-0.md`
- Modify: `README.md`, `docs/plan/04-technology-stack-and-setup.md` §11.1 (measured Phase 0 footprint), `docs/plan/README.md` (status)

- [ ] **Step 1: Write ADR-001** (Status / Context / Decision / Consequences / Verified behaviour):
  - Context: TensorZero archived 2026-06-12; LiteLLM PyPI compromises in 2026.
  - Decision: Bifrost `v2.9.1`, pinned by digest, file-only config, virtual-key auth.
  - Consequences: no dashboard password, so the dashboard listens on localhost only; config changes need a restart; the app stays gateway-agnostic through `GATEWAY_BASE_URL`.
  - Verified behaviour: the facts recorded in Task 7 Step 9.
- [ ] **Step 2: Write ADR-002.** Python 3.12 because NeMo Guardrails' `sdd` extra needs `<3.13` and NeMo needs `<3.14`. Revisit when NeMo supports 3.13.
- [ ] **Step 3: Write the `README.md` quickstart.** Prerequisites; `make setup`; add `GROQ_API_KEY` to `.env` yourself; `make up`; `make smoke`; `make smoke-live`; `make down`. Include a table of all Makefile targets and a "Phase status" table linking `docs/progress/`.
- [ ] **Step 4: Run the full verification on a restarted stack.** `make down` → `make up` → `make lint typecheck test compose-check smoke smoke-live`. Every command must pass. Capture the summary lines (counts of passed/skipped) for the report.
- [ ] **Step 5: Measure the footprint.** Run `docker stats --no-stream --format '{{.Name}} {{.MemUsage}} {{.CPUPerc}}'`, `docker system df` and `docker image ls` for the four images. Add a "Measured, Phase 0" line to §11.1.
- [ ] **Step 6: Write `docs/progress/phase-0.md`:**
  - **Implemented** (each item with its file paths).
  - **Tested**: each command and its result counts.
  - **Not tested / pending**:
    - GitHub CI run, until pushed.
    - Ollama fallback and private-network setting (Phase 2).
    - Remaining `config/*.yaml` (later phases).
    - Valkey ACL user (Phase 1).
    - Disk cleanup to ≥ 45 GB before Phase 3 (user action, §28 Q4).
  - **Known issues.**
  - **Concepts covered:** monorepo hygiene, Compose profiles/networks, ADRs, secret hygiene, digest pinning.
  - **Commands to run each component.**

  Mark nothing as done that has no passing check.
- [ ] **Step 7: Update `docs/plan/README.md` status** to "Phase 0 complete (see docs/progress/phase-0.md)". Do this only if Step 4 fully passed; otherwise write "Phase 0 implemented, verification pending: <what>".
- [ ] **Step 8: Commit.** `git add -A && git commit -m "docs: add ADRs, quickstart and Phase 0 progress report"`.
- [ ] **Step 9: Hand over to the user for GitHub.** Ask the user to create an empty GitHub repository: public is the §28 Q3 default, and they choose. Once they share its URL and say go, run `git remote add origin <url> && git push -u origin main`, then check the CI run (`gh run list` if `gh` is authenticated, else the user reports). Never create the repo or push without that go-ahead.

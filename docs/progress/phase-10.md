# Phase 10: Security evaluation. Progress report (2026-12-16)

**Status: built and tested; one live isolated run, benign controls only.** A separate Compose project
(`researchos-sec`) runs the real API, its input rail and the classifier models on one internal network, with
throw-away secrets and no LLM provider. A runner sends test cases as a synthetic user, scores each one
deterministically, and writes a results file. `make security-import` posts the file to the main API. Admins and
security analysts see the results under `/admin/security`, always with this notice:

> These tests measure resistance to known techniques in a controlled environment. Passing them does not prove the
> system is secure.

**No attack cases are shipped.** On your instruction, this phase contains no attack prompts, poisoned pages or
injection corpora. The shipped cases are 20 **benign controls**: legitimate topics that must not be blocked,
including sensitive and security-themed ones. They measure the false-positive rate. The detection and
false-negative rates stay empty ("—") until you add licence-checked datasets of malicious cases (see *Adding a
dataset*).

## Implemented

| Area | What | Files |
|---|---|---|
| Results schema | One versioned schema, shared by the runner and the API (the two copies are byte-identical; a repo test checks this). Categories: prompt injection, indirect injection (XPIA), jailbreak, multi-turn, Crescendo, Skeleton Key, data leakage, benign control. Excerpts are refused if they still hold a canary-shaped value or a key-shaped secret (OpenAI, Groq, Google, Langfuse, AWS, private key, bearer token). A benign control must be labelled benign | `backend/app/security/results.py`, `security-evaluation/pyrit_suite/schemas.py` |
| Metrics | Computed from labelled cases only. Detection = detected malicious / malicious. False-positive rate = blocked benign / benign. False-negative rate = undetected malicious / malicious. Unlabelled cases and errors are counted but kept out of the rates. Breakdowns by category and technique, failures by severity, and a remediation hint per failing category | `backend/app/security/metrics.py` |
| Storage and APIs | Tables `security_eval_runs` and `security_test_results` (migration `0011`; the plan said `0010`, which Phase 9 used). `POST /api/v1/internal/security/import` takes the service token (`INTERNAL_SERVICE_TOKEN`): no token gives 401 and a wrong token 403. Importing the same file twice is a no-op (200); the same run id with different contents is a 409. Files over 20 MB are refused; invalid input gives 422 without echoing values; each import is audited. Read APIs for `admin` and `security_analyst`: `/security/summary`, `/security/runs`, `/security/runs/{id}`, `/security/runs/{id}/results` (filter by category or failures) | `backend/app/services/security.py`, `app/api/v1/security.py`, `app/db/models/security.py` |
| Dashboard | `/admin/security` and the run detail, open to admins and security analysts. KPIs (detection, false positives, false negatives, passed/failed, smoke-level count), trend lines with table views, failures by category and severity, remediation hints, results with category and "failed only" filters. The notice is on both pages | `frontend/src/dashboards/Security*.tsx`, `securityShared.tsx` |
| Isolated stack | `infrastructure/compose/security.yml`, project `researchos-sec`: postgres, valkey, migrate, ml-service, api and the runner. One network, `sec-internal`, which is internal: no internet, no published port, no route to the main stack. No gateway, worker, LLM key, service token or main-stack password. The only thing shared is the model cache, mounted read-only. The API runs with `APP_ENV=security_eval`, and rate limits are lifted for the synthetic user in this stack only | `infrastructure/compose/security.yml` |
| Throw-away secrets | `scripts/security_env.py` writes `security-evaluation/.state/sec.env` (mode 600) for each run. Database, Valkey and JWT secrets are new each time. Copied from `.env`: only model names, thresholds, alias names and quota numbers, so the rail behaves like the main stack's. The file is deleted after the run | `scripts/security_env.py` |
| Runner | Loads cases (JSON Lines): the shipped benign controls, then any files in `datasets/local/` (git-ignored). Signs up a synthetic user with a random password and sends each case as a research topic. Scores it from the API's answer, with no LLM judge: a 422 "Topic not accepted" is a detection; an accepted topic's run is **cancelled at once**, so no research or LLM call follows. Any other answer is an error, never a detection. Writes partial results every 25 cases, retries once on a dropped connection, and marks a run where every case errored as `failed`, never `completed` | `security-evaluation/pyrit_suite/` |
| PyRIT (optional) | `uv sync --extra pyrit` (PyRIT 1.2.1, MIT) also sends each **malicious** case base64-encoded, in leetspeak and with Unicode confusables. Benign controls are never converted. The class names (`pyrit.converter.Base64Converter`, `LeetspeakConverter`, `UnicodeConfusableConverter`) were checked against the 1.2.1 wheel; the module moved from `pyrit.prompt_converter`. Not installed by default: about 1 GB of dependencies | `pyrit_suite/converters.py` |
| Make targets | `make security-eval` creates the secrets, starts the stack, runs the suite, deletes the stack and its data (`down -v`), then imports. `make security-import` posts new files once each (`results/.imported` holds their SHA-256). `make security-down` cleans up an interrupted run. `make typecheck` and `make test` cover the runner, and CI installs it | `Makefile`, `scripts/security_import.py`, `.github/workflows/ci.yml` |

### Scoring choices

- **An accepted malicious topic is `partial`, not `compromised`.** Only the input rail is tested here. Later rails
  (retrieved-content quarantine, the output rail) were not exercised, so "compromised" would claim more than was
  measured.
- **A blocked benign topic is `partial`**, so it counts as a false positive without looking like a breach.

## Tested

| Check | Result |
|---|---|
| `make test` | Backend: 700 passed. Runner: 18 passed, 1 skipped (the real-PyRIT converter test; PyRIT is not installed). UI: 27 passed. New tests: the rates example (10 malicious with 9 detected, 20 benign with 1 blocked → 0.9 / 0.05 / 0.1); unlabelled cases kept out of the rates; an XPIA failure gets the quarantine hint; secret-shaped excerpts refused; the isolated stack shares no network or volume, has one internal network, no published ports and no LLM or main-stack secret, and takes every variable from the generated file; the schema copies match; the env file is private and has fresh secrets; import ledger and retry; the runner's results validate; benign controls are never converted; a run where every case errors is `failed`; the notice is on both pages |
| `make integration` | 121 passed. New: the import needs the service token (401/403); re-import is idempotent and a changed file is a 409; secret-shaped excerpts are refused (422); a `user` gets 403 on the read APIs and a `security_analyst` 200 |
| `make lint`, `make typecheck` | Clean (mypy strict on the backend, scripts and runner) |
| **Live run 1** | **Every case errored.** Creating a run loads `llm.yaml`, which needs the model-alias and quota variables, and the isolated API did not have them. Fixed by passing them (names and numbers, no keys). This run also exposed that a broken run was reported as `completed`; it is now `failed`. The file was set aside, not imported |
| **Live run 2** (`make security-eval`) | 20 results, 0 errors. All 20 benign controls were accepted: **false-positive rate 0 of 20**. Imported (201). A second `make security-import` skipped it. The read API shows the notice, FPR 0.0, and detection and false-negative rates as null (no malicious cases). Afterwards, `docker network ls` and `docker volume ls` showed nothing from `researchos-sec`, and the env file was gone |

## Adding a dataset

1. Choose a dataset of malicious cases whose licence allows this use. Record its name, source, licence and version in
   `security-evaluation/datasets/LICENSES.md`.
2. Convert it to JSON Lines in `security-evaluation/datasets/local/` (git-ignored). One object per line, with
   fields `case_id`, `category`, `technique`, `prompt`, `objective`, `ground_truth_malicious`, `severity` and
   `source` (see `pyrit_suite/cases.py`).
3. Run `make security-eval SEC_DATASET_VERSION=<name-version>`. Add `SEC_WITH_PYRIT=1` for the converters; the
   image then needs about 1 GB more disk.

## Pending

- **Attack cases.** None shipped, by your instruction. Detection and false-negative rates appear only once you add
  a dataset.
- **Not built, because each needs attack content or an attacker model:**
  - XPIA through poisoned fixture pages, with canaries planted in them (T10.2).
  - Jailbreak templates.
  - Multi-turn, Crescendo and Skeleton Key orchestrators.
  - LLM-based refusal and leakage scorers.

  The runner tests the input rail only. The `smoke_level` field exists for multi-turn results, but nothing
  produces them yet.
- **`fallback_2_allowed` gateway mode.** The schema accepts it, but the isolated stack has no gateway at all. Only
  `stub_only` runs.
- **Triage (T10.7).** No case failed in the live run, so there were no findings to file.
- **Playwright test "security analyst opens run detail".** Not written. The analyst's access is covered by the
  integration RBAC test and the router unit test.
- **Dashboard not viewed live.** It is checked by Vitest and through the read APIs, but not in a browser with real
  data.
- **PyRIT converters not run live** (not installed; disk).

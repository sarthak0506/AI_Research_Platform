# Phase 11: hardening and release — progress report (2026-12-16)

**Status: built and checked locally; not released.**

Phase 11 added:
- CI image builds with a CVE scan, security scans, image publishing, and a manual evaluation
  workflow. None of these workflows has run on GitHub: the repository has no remote yet.
- A coverage gate, a prod-like stack, and backups with a tested restore.
- A light load test.
- Architecture, API and workflow docs, runbooks, and a demo script.
- A validated AWS skeleton that has never been applied.

The [acceptance sweep](#acceptance-sweep-222) below shows **7 of 16 capabilities met, 7 partly
met, 2 not met**. v1.0.0 is **not tagged**: it needs green CI on GitHub, the open items below, and
your sign-off.

## Implemented

| Task | What | Commit |
|---|---|---|
| T11.1, T11.2 | `ci.yml`: unit + integration coverage gate; build and grype scan of 4 images. `security.yml`: gitleaks over the full history, pip-audit, npm audit, CodeQL. `images.yml`: publish to GHCR. `eval.yml`: manual regression with a repository secret. Dependabot for every project. Actions pinned to commit SHAs | `7cbcf43` |
| T11.3 | Coverage gate: ≥ 80 % on `app/`, ≥ 90 % on critical modules; unit and integration runs combined | `95cfe8f` |
| T11.4 | `make load`: 5 users start Quick runs at once on the stub-LLM stack | `c4721e4` |
| T11.5 | Prod-like stack (secrets as files, docs and sign-up off); `make backup`; [restore runbook](../runbooks/restore-backup.md) | `95cfe8f` |
| T11.6 | [Architecture](../architecture.md), [workflow](../workflow.md), [API guide](../api-guide.md), five [runbooks](../runbooks/), [demo script](../demo-script.md), [changelog](../../CHANGELOG.md); link check in `make lint` | `c4721e4` |
| T11.7 | [AWS target](../deployment/aws-target.md) and `infrastructure/terraform/`: 13 modules, dev and prod. Validated with OpenTofu, never planned or applied | `c4721e4` |

### Decisions

- **Scanners as pinned images, not third-party Actions.** Gitleaks 8.30.1 (MIT) and grype 0.122.1
  (Apache-2.0) run as images pinned by digest. The plan noted that a widely used scanner Action was
  compromised in 2026. An image pinned by digest runs exactly the bytes that were reviewed.
- **Gitleaks false positives allowlisted by value, not by folder.** A real key pasted into a test
  would still be found. All 16 history findings were reviewed: test constants named as such, the
  detect-secrets baseline's hashes, and one prose line in an old plan revision.
- **OpenTofu (MPL-2.0) instead of Terraform (BUSL-1.1)** for the AWS skeleton. The HCL is the same,
  and the brief asks for open source first. See the [AWS target](../deployment/aws-target.md#what-was-checked).
- **CodeQL only on public repositories.** It is free there; private repositories need GitHub
  Advanced Security.
- **Grype fails only on critical vulnerabilities that have a fix.** Failing on unfixable
  findings would block every build without making anything safer.

## Tested

| Check | Result |
|---|---|
| `make lint` | Clean: pre-commit (ruff, detect-secrets, check-yaml), eslint, prettier, actionlint on all 4 workflows, promtool, `tofu fmt`, Markdown links |
| `make typecheck` | mypy strict: 158 and 13 files, no issues; `tsc` clean |
| `make test` | Backend 765 passed (50 new repo tests for workflows, docs and IaC); security-eval runner 18 passed, 1 skipped (needs PyRIT installed); Vitest 27 passed |
| `make coverage` | 121 integration tests passed; 90.3 % total; every critical module ≥ 90 %; gate passed |
| Gitleaks, full history | 0 findings with `.gitleaks.toml` (72 commits scanned, after the last commit); 16 without it, all reviewed false positives |
| pip-audit 2.10.1 | backend, ml-service, security-evaluation: no known vulnerabilities. One ml-service package (`en-core-web-sm`, a spaCy model installed from a URL) cannot be audited by version |
| `npm audit --omit=dev` (frontend) | 0 vulnerabilities |
| Grype | Not run to completion locally. Its vulnerability database needs about 3.7 GB, which this disk does not have; the run was stopped and its data removed. It runs in CI |
| `make load` | 5/5 Quick runs completed. 380 requests, 0 failures, status poll p95 28 ms. `jobs:research` 0 pending and 0 dead letters afterwards. With `WORKER_CONCURRENCY=1` the runs went through one at a time, about 60 s each |
| `make up-prod` (live) | All healthy. Docs 404, sign-up 403. No secret-named environment variables in any container. Secret files mode 444. Refresh cookie `HttpOnly; Secure; SameSite=Strict` |
| `make backup` + restore | Restored into throw-away containers: 23 tables with identical row counts, owners kept, Alembic at 0011; Valkey 3,992 keys |
| `make iac-check` | `tofu fmt -check`; `init -backend=false` and `validate` for dev and prod with AWS provider 6.75.0: valid |
| GitHub Actions | **Not run**: no remote. The workflows are checked by actionlint and by repo tests (SHA pins, minimal permissions, no LLM key outside `eval.yml`) |

## Acceptance sweep (§22.2)

Status key:
- **Met:** the criterion is checked by a passing test, or by a dated record of a manual check.
- **Partly:** what is checked is stated, and the gap is named.
- **Not met:** nothing checks the criterion yet.

| Capability | Status | Evidence |
|---|---|---|
| Auth & RBAC | Met | `test_rbac_matrix`: every admin and analyst read route gives 401 without a token, 403 for a user, the right answer for an analyst, and 200 for an admin. Isolation tests: `test_runs_are_private_to_their_owner`, `test_other_users_evaluation_404`, `test_other_users_export_404`, `test_recent_queries_are_kept_per_user_and_forgotten`; cache: `test_other_user_misses` |
| Research pipeline | **Partly** | Quick runs complete end to end with cited reports, both live (Phase 3) and on the stub (`make e2e`, `make load`). Every report has 13 sections; citations point only to fetched sources (verifier checks 1–2). **No live Standard run on 3 golden topics has met ≥ 8 sources and ≥ 80 % supported claims yet** ([Phase 6](phase-6.md)): this needs fresh daily quota |
| Verification loops | Met | `test_injected_gap_triggers_exactly_one_targeted_search`, `test_writing_issue_triggers_revision_of_only_that_section`, `test_loop_caps_respected`, `test_quick_never_runs_targeted_search` |
| Checkpoint/resume | Met | `test_crash_in_writer_resumes_without_duplicates`. Live: the worker was killed during `summarize`; the run was reclaimed after 120 s and resumed at `summarize` without repeating earlier nodes ([Phase 3](phase-3.md)) |
| Cancel | Met | `test_cancel_during_search_stops_within_one_node`, `test_resume_after_cancel_completes`, `test_cancel_and_resume_endpoints` |
| HITL | Met | Playwright: a Standard run pauses, sub-question 1 is edited and sub-question 3 removed, and the run follows the edit and completes ([Phase 8](phase-8.md)). Also `test_plan_rejection_cancels_the_run` |
| Gateway fallback | **Partly** | The plan's criterion named Ollama; you replaced it with OpenAI then Gemma. Live: with OpenAI failing (no credits), Gemma answered and `fallback_used: true` was recorded ([Phase 2](phase-2.md)). **Not done: a full Quick run with Groq switched off. No test covers the run page's fallback banner** |
| Quotas & budgets | Met | `test_token_cap_triggers_degraded_path_and_warning`, `test_unresolved_claims_disclosed_with_warnings_status`, `test_quick_call_cap_15`. Daily quota: `test_rpd_exhausted_on_101st_request`, `test_tpd_exhausted`, `test_reported_daily_exhaustion_wins_over_local_counts` (the model is skipped for the day). Breaker: `test_opens_on_fifth_consecutive_failure`, `test_429_reset_61s_opens_but_60s_does_not` |
| Semantic cache | **Partly** | On real pgvector and Valkey: `test_paraphrase_same_user_hits`, `test_india_vs_us_misses_on_entity_guard`, `test_other_user_misses`, `test_prompt_bundle_change_misses`, `test_admin_invalidate_by_version`. **No live cache hit yet, so the < 2 s figure is unmeasured** ([Phase 7](phase-7.md)) |
| Memory | **Partly** | Short-term memory per user: recent queries are kept and forgotten (`test_recent_queries_are_kept_per_user_and_forgotten`). "Forget everything" removes cache entries and their keys (`test_forget_user_removes_entries_and_l1_keys`). **Long-term memory (`memory_context` from related past research) is not built** |
| Guardrails | **Not met** | Input, tool and output rails are built and tested ([Phase 5](phase-5.md)). Live isolated evaluation: 0 of 20 benign controls blocked (0 % false positives). **Detection rate unmeasured:** there is no attack dataset yet; you choose and licence-check one. **Not tested:** whether poisoned page content stays out of the report. Retrieved-content classification is not built |
| Evaluation | Met | Every finished report gets an evaluation (8 metrics; skipped ones carry a reason): `test_judge_skipped_on_budget_records_reason`, `test_unavailable_judge_is_skipped_not_raised`, `test_judge_skipped_renormalises`. The scoring formula is unit-tested |
| Exports | **Partly** | Automated: `[n]` citations and References in the PDF text, 13 headings in DOCX, `test_pdf_and_docx_downloads_are_cached_by_sha256`. Live downloads work. **No person has opened the files in a viewer yet** |
| Observability | **Partly** | Prometheus and Grafana were run live on the real stack, and the dashboard was populated ([Phase 9](phase-9.md)). Tracing code is tested. **Langfuse has not been run live** (disk and RAM) |
| Security dashboard | **Partly** | One isolated run was imported and is shown with categories, the false-positive rate and the "does not prove security" notice. **No PyRIT run yet, and no false-negative or detection figures**: both need attack cases |
| CI | **Not met** | The workflows pass actionlint and the repo tests, and their checks pass locally. **No run on GitHub yet: no remote** |

## Pending

### Needs you

1. **GitHub.**
   - Create the repository, add it as a remote and push.
   - Then add the repository secret `LLM_API_KEY` for `eval.yml` only.
   - Watch the first `ci.yml` and `security.yml` runs.
2. **Quota and credits.**
   - Fresh Groq quota for the Standard acceptance runs (`make acceptance`) and the golden-topic
     regression.
   - OpenAI credits, if you want `fallback_1` to work.
3. **Security datasets.** Choose attack datasets and approve their licences (see
   [Phase 10](phase-10.md#adding-a-dataset)). Then run `make security-eval` with
   `SEC_WITH_PYRIT=1`.
4. **Manual checks.**
   - Open a downloaded PDF and DOCX in a viewer.
   - Rehearse the README quick-start from a fresh clone.
5. **Sign-off,** then the `v1.0.0` tag.

### Still to do in code

- Long-term memory.
- Retrieved-content classification and moderation (Phase 5).
- The fallback drill with Groq switched off.
- A live cache-hit timing.
- Langfuse live (needs about 16 GB RAM and 3 GB disk).
- `fallback_2_allowed` is not wired.
- A Playwright test for the security dashboard.
- The [code changes needed before any AWS move](../deployment/aws-target.md#code-changes-before-a-move).

### State left on this machine

- The dev stack plus Prometheus and Grafana are running.
- The prod-like volumes `researchos-prod_*` are kept. `make down-prod` was used, not `-v`.
- One dead-letter entry from Phase 3 is still in `jobs:research:dlq` on the dev stack; see the
  [DLQ runbook](../runbooks/dlq.md).

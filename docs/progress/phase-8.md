# Phase 8: Product UI and exports. Progress report (2026-12-15)

**Status: built and tested end to end.** The React UI covers sign-in, new research, the live run view with plan
review, the report reader, history, memory and settings, and reports download as PDF, Word and Markdown. A
Playwright suite drives the real stack, using a stub LLM gateway and fixture pages, so it spends no quota. It
passes: 20 of 20. The admin UI is Phase 9. Several account features are not built (see *Pending*).

Building the e2e suite surfaced a **verifier bug that affects real research**. It is fixed in `3522ddb`; see *Fixes
found along the way*.

## Implemented

| Area | What | Files |
|---|---|---|
| Exports | Every format renders from the stored Markdown, which is already masked and sanitised. PDF uses WeasyPrint (BSD) with a URL fetcher that refuses every URL, so a report cannot make the server fetch anything. Word uses python-docx (MIT): Title, 13 Heading 1 sections, lists, tables, and link addresses kept as text. Raw HTML in Markdown is never rendered (markdown-it-py with `html: False`). PDF and Word files are rendered on demand, written atomically to the `exports` volume, cached by SHA-256 and re-rendered if the file does not match | `backend/app/reports/exports.py`, `app/services/exports.py`, migration `0009` |
| API | `GET /reports/{id}/download?format=md\|pdf\|docx`; `GET /reports/{id}/claims` (each claim with its quotes and numbered sources); `DELETE /reports/{id}` (soft delete; export files removed); `DELETE /research/{id}` (409 while the run is active; removes checkpoints, events and exports); `GET /users/me/export` (your data as JSON) | `backend/app/api/v1/{reports,research,users}.py` |
| UI stack | Vite 8, React 19, TypeScript 5.9 (not 7, because typescript-eslint and openapi-typescript do not support it yet), Tailwind 4, TanStack Query 5, React Router 8 and zod 4. Licences checked: all MIT or Apache-2.0, except @axe-core/playwright, which is MPL-2.0 and dev-only. Types are generated from the API's OpenAPI schema (`make openapi`), and CI fails if they are out of date | `frontend/` |
| Auth | The access token is kept in memory only. Refresh uses the httpOnly, SameSite=Strict cookie, once on a 401; if that fails, the user is signed out. Errors show the title, detail and trace id | `frontend/src/services/{api,auth}.ts*` |
| Live run view | Server-sent events are read with `fetch` (so the token is sent as a header) and resume with `Last-Event-ID` after a drop. The pipeline is built from node events. You can edit, remove or add sub-questions, then approve or reject the plan. Cancel, resume, cache-hit and fallback notices | `frontend/src/pages/RunView.tsx`, `src/services/sse.ts`, `src/components/research/` |
| Report reader | Renders the structured report as text, never as HTML. Each claim has citation chips (a popover with the quote and the source) and a confidence or **Unverified** badge. The score card keeps **Evidence checks** apart from **Model assessment (not proof of accuracy)**. Also: contents, references and downloads. A withheld report shows why and still shows its score. Source links are shown only for http(s) URLs | `frontend/src/pages/ReportView.tsx`, `src/components/report/` |
| Other pages | History (filters, delete with confirmation), memory (recent topics, reuse stats, forget everything), settings (profile, theme, download my data) | `frontend/src/pages/` |
| Serving | Node build, then unprivileged nginx, read-only. Strict CSP: no inline script, since the theme script is a file. The same-origin `/api` proxy passes SSE unbuffered. The API trusts `X-Forwarded-For` only from the proxy's fixed address on a new `web` network (`--forwarded-allow-ips`), so per-IP rate limits see real clients and the header cannot be spoofed from outside | `frontend/{Dockerfile,nginx.conf}`, `docker-compose.yml` |
| E2E stack | `make e2e` runs a separate Compose project (`researchos-e2e`) with its own ports, database and addresses, so the main stack keeps running. It replaces only the gateway, with an OpenAI-compatible stub that answers each agent by schema name and copies quotes verbatim, and the worker's search and fetch, with five local fixture pages on the reserved `.example` domain. That worker has no internet route. The production fetcher is not loosened, and nothing test-only ships in the runtime image | `docker-compose.ci.yml`, `backend/tests/e2e_support/`, `backend/app/workers/main.py` (`customize` hook) |

## Fixes found along the way

- **Verifier (`3522ddb`), affects live research.** The entailment premise was the cited quote plus 150 characters
  on both sides. `nli-deberta-v3-small` rates a claim *neutral* when the premise continues past it: a verbatim
  claim followed by one more sentence scored 0.07 instead of 0.99. Text *before* the claim does no harm. The
  ml-service was checked against Hugging Face's reference tokenizer and gives identical numbers, so this is the
  model's behaviour, not a bug in the service. The premise now ends at the quote.
  - Measured on the 49 findings stored from earlier live runs (no LLM calls): statements entailed at ≥ 0.75 rose
    from **23 to 32**, and the mean went from 0.45 to 0.65. One finding scored lower by more than 0.2.
  - Live reports should cite more of their evidence now. This has **not been confirmed on a new live run**, which
    needs quota.
- **Output rails (`b845979`).** Table captions, headers and cells in the stored structured report were not masked.
  They are now.
- **UI (`84dff89`), found by axe and the flow test.**
  - Grey text and the dark-theme primary button were below 4.5:1 contrast.
  - The activity list could not be scrolled by keyboard.
  - Two theme toggles on one page kept separate state.
  - Starting a run did not refresh the recent-topics cache.

## Tested

| Check | Result |
|---|---|
| `make test` | Backend: 638 passed. Includes exports (PDF citations and references, 13 DOCX headings, raw HTML not rendered, a real local server proving the PDF renderer fetches nothing), the stub gateway (a valid answer for every registered schema, quotes copied, no invented references), the NLI premise, and repo checks on the e2e overlay (worker and gateway have no internet, the shared model cache cannot be deleted). UI (Vitest): 20 passed, covering refresh-once and sign-out, zod rejection, SSE resume with `Last-Event-ID`, pipeline state, routing guards, the citation popover, raw HTML shown as text, the judge labelled "Model assessment", theme toggles in step, and recent topics refreshed |
| `make integration` | 107 passed, after the verifier and masking changes |
| `make lint`, `make typecheck` | Clean: pre-commit, ruff, detect-secrets, actionlint, eslint, prettier; mypy strict, `tsc --noEmit` |
| `make e2e` (Playwright, local Chrome) | **20 passed** against the real API, worker, database, ml-service and verifier. Covers: the user flow (register, Quick run, live view, report with citation popover and score card, history, memory, dark theme across reload, sign out and in); plan review (Standard run pauses, sub-question 1 edited and 3 removed, the run follows the edit and completes); each download (PDF `%PDF`, Word `PK`, Markdown); axe on 7 pages in both themes (no serious or critical violations); the skip link; every enabled button has an effect; every link has a target |
| Migration 0009 | upgrade → downgrade to 0008 → upgrade on a throwaway database, dropped afterwards. The live database is at 0009 |
| **Live** stack | All services healthy, UI at `127.0.0.1:${FRONTEND_PORT}`. Security headers present, deep links served, `/api` proxied. The API logs the forwarded client address only for requests through the proxy. Downloads from a real report: PDF 18 KB (0.9 s first time, 0.01 s cached), Word, Markdown; 38 claims with their evidence |

## Pending

- **CI e2e job.** Added to the smoke job but **not yet run on GitHub**. It downloads the models (about 640 MB) and
  Chromium.
- **Manual check of the files.** No person has opened a downloaded PDF or Word file in a viewer yet. Automated
  checks confirm `[n]` citations and References in the PDF text, and 13 headings in Word.
- **"DEV DATA" badge.** Not built, because there is no seed-data script yet.
- **Not built:**
  - Follow-up questions on a report.
  - API keys.
  - Preferences such as `share_to_cache`.
  - Account deletion.
  - Forgetting a single memory item.
  - A quota meter (the API has no quota endpoint).
- **Stub-based coverage.** The e2e suite does not test model quality. The stub's answers are copied from the pages
  by design, so it proves the UI and pipeline wiring, not research accuracy.
- Carried over: everything pending in Phases 5–7.

# 06 — LLM Gateway, Security & Guardrails, Evaluation

> Covers plan sections **15** (gateway routing & fallback), **16** (security & guardrails, including the
> PyRIT red-team design from requirement §7) and **17** (evaluation methodology & scoring).

---

## 15. LLM Gateway Routing & Fallback Strategy

### 15.1 Responsibilities split

| Concern | Gateway (Bifrost / TensorZero / LiteLLM) | Backend `app/llm/` client |
|---|---|---|
| Provider adapters & API keys | ✅ (keys live **only** in the gateway container) | ❌ never sees provider keys |
| Transient retries (5xx, connection reset) with backoff | ✅ | ❌ (SDK retries disabled to avoid double retry) |
| Provider fallback chain execution | ✅ (chain supplied per request or per model config) | decides the chain |
| Prometheus metrics per provider/model | ✅ | ✅ per alias/agent/run |
| Prompts, schemas, versions | ❌ | ✅ |
| Per-agent model aliases | ❌ | ✅ (`config/llm.yaml` + admin overrides) |
| Quota awareness (RPD/TPM/TPD), budgets | gateway limits as a safety net | ✅ primary (business logic) |
| Circuit breaker | ❌ (none built in) | ✅ (Valkey-backed, shared by workers) |
| Structured-output validation + repair | ❌ | ✅ |
| Usage records (`llm_calls`), Langfuse generations | ❌ | ✅ |

**Extra services required by the gateway:** Bifrost needs none (keeps its config/log store in SQLite on a volume;
Postgres optional). TensorZero needs none if observability is off; with observability it needs Postgres **with `pg_cron`,
`pg_trgm`, `pgvector`** (custom Postgres image) or ClickHouse, Valkey for its rate limiter, and a separate UI container.
LiteLLM needs Postgres for keys/spend and optionally Redis.

### 15.2 Per-agent aliases (`config/llm.yaml`)

```yaml
version: 3
# Model IDs are NOT written here: ${...} values come from .env (LLM_MODEL_*, QUOTA_*), so models change without code or YAML edits.
defaults: { temperature: 0.2, timeout_s: 60, structured: strict }
models:                       # the only place .env model IDs are bound to a quota/price profile
  large:      { id: "${LLM_MODEL_LARGE}",      quota: { rpm: "${QUOTA_LARGE_RPM}", rpd: "${QUOTA_LARGE_RPD}", tpm: "${QUOTA_LARGE_TPM}", tpd: "${QUOTA_LARGE_TPD}" }, price_usd_per_mtok: { in: 0.33, out: 0.71 } }
  small:      { id: "${LLM_MODEL_SMALL}",      quota: { rpm: "${QUOTA_SMALL_RPM}", rpd: "${QUOTA_SMALL_RPD}", tpm: "${QUOTA_SMALL_TPM}", tpd: "${QUOTA_SMALL_TPD}" }, price_usd_per_mtok: { in: 0.17, out: 0.36 } }
  moderation: { id: "${LLM_MODEL_MODERATION}", quota: { rpd: "${QUOTA_MODERATION_RPD}", tpm: "${QUOTA_MODERATION_TPM}" }, price_usd_per_mtok: { in: 0.17, out: 0.36 } }
  fallback:   { id: "${LLM_MODEL_FALLBACK}",   local: true, timeout_s: 900, max_context_tokens: 7500, batch_shrink: 0.5 }
  fallback_moderation: { id: "${LLM_MODEL_FALLBACK_MODERATION}", local: true, timeout_s: 300 }
aliases:                      # per-agent choice of model *profiles*
  planner:     { primary: large,      fallbacks: [fallback],            params: { reasoning_effort: low,    max_tokens: 1500 } }
  extractor:   { primary: small,      fallbacks: [fallback],            params: { reasoning_effort: low,    max_tokens: 1200, temperature: 0 } }
  synthesizer: { primary: small,      fallbacks: [fallback],            params: { reasoning_effort: low,    max_tokens: 1500 } }
  writer:      { primary: large,      fallbacks: [fallback],            params: { reasoning_effort: medium, max_tokens: 2500, temperature: 0.4 }, timeout_s: 90 }
  verifier:    { primary: large,      fallbacks: [fallback],            params: { reasoning_effort: low,    max_tokens: 1500, temperature: 0 } }
  judge:       { primary: small,      fallbacks: [fallback],            params: { reasoning_effort: low,    max_tokens: 800,  temperature: 0 } }
  moderator:   { primary: moderation, fallbacks: [fallback_moderation], params: { max_tokens: 300, temperature: 0 } }
  rails_check: { primary: small,      fallbacks: [fallback],            params: { reasoning_effort: low,    max_tokens: 200,  temperature: 0 } }
```
Defaults in `.env.example` (§27): `LLM_MODEL_LARGE=groq/openai/gpt-oss-120b`, `LLM_MODEL_SMALL=groq/openai/gpt-oss-20b`,
`LLM_MODEL_MODERATION=groq/openai/gpt-oss-safeguard-20b`, `LLM_MODEL_FALLBACK=ollama/qwen3:4b`,
`LLM_MODEL_FALLBACK_MODERATION=ollama/llama-guard3:1b`. Prices are Groq paid on-demand prices (Dec 2026), used for
*estimates* only. The quota figures are **conservative planning defaults** (Groq's free-tier tab could not be read
programmatically). Copy your real limits from console.groq.com/settings/limits into `.env`; runtime rate-limit headers
override them when the gateway forwards them. gpt-oss models are reasoning models: reasoning tokens count against
TPM/TPD, so `reasoning_effort` defaults to `low` except for the writer.

### 15.3 Call routing algorithm

```mermaid
flowchart TD
  A["agent node requests alias, e.g. writer"] --> B["resolve alias<br/>YAML + admin override + run config"]
  B --> C["render prompt vN<br/>+ JSON schema"]
  C --> D["estimate tokens<br/>fits model context and TPM?"]
  D -->|"too big"| D2["re-pack: fewer chunks /<br/>split call"] --> D
  D --> E{"run budget OK?"}
  E -->|"no"| DEG["degraded path<br/>skip optional step, warn"]
  E -->|"yes"| F{"circuit breaker open<br/>or daily quota exhausted<br/>for primary?"}
  F -->|"yes"| FB["start at first healthy fallback"]
  F -->|"no"| G{"TPM window has room?"}
  G -->|"no, wait ≤ 20 s"| W["await token bucket"] --> G
  G -->|"no, wait > 20 s"| FB
  G -->|"yes"| H["POST gateway /v1/chat/completions<br/>model + fallbacks + timeout"]
  FB --> H
  H --> I{"response"}
  I -->|"2xx"| J["validate JSON vs Pydantic"]
  J -->|"invalid"| R["one repair attempt<br/>with validation errors"] --> J2{"valid?"}
  J2 -->|"no"| NEXT["next fallback, or NodeError"]
  J2 -->|"yes"| OK
  J -->|"valid"| OK["record usage, latency, served-by model<br/>update quota counters, breaker success<br/>emit llm_fallback event if not primary"]
  I -->|"429"| Q["parse retry-after / reset headers<br/>update quota, maybe open breaker"] --> FB
  I -->|"timeout / 5xx after gateway retries"| BR["breaker failure++"] --> FB
```

### 15.3a Bifrost specifics (checked 2026-12-15 against docs.getbifrost.ai and image `maximhq/bifrost:v2.9.1`)

- **Config store (corrected in Phase 0):** Bifrost v2.9.1 will not start virtual keys without its config store, so the
  gateway runs a SQLite config store (`gateway-data` volume) with `"source_of_truth": "config.json"`. The Git file
  `infrastructure/gateway/bifrost/config.json` (read-only mount) wins at every startup. See ADR-001.
- **Inference auth:** `client.enforce_auth_on_inference: true` with one virtual key in `governance.virtual_keys`
  (`value: "env.GATEWAY_API_KEY"`). Virtual keys need the `sk-bf-` prefix to be accepted as `Authorization: Bearer`.
- **Dashboard:** password-protected via `governance.auth_config` (`GATEWAY_ADMIN_USERNAME` / `GATEWAY_ADMIN_PASSWORD`),
  `disable_auth_on_inference: true` (inference uses the virtual key), and published on `127.0.0.1` only.
- **Privacy:** `client.disable_content_logging: true` (the gateway's SQLite log keeps metadata only, no prompt text).
- **Retries:** per provider `network_config.max_retries` / `retry_backoff_initial` / `retry_backoff_max` (ms).
- **Headers:** provider response headers are forwarded except `x-bifrost-*`. Phase 0 confirms with a real call whether
  Groq's `x-ratelimit-*` headers arrive. Bifrost adds `x-bifrost-routing-info-provider` / `-model` / `-is-fallback`.
- **Phase 2 note:** Ollama on the host is reached at `host.docker.internal` (a private address). Bifrost blocks private
  provider addresses unless the ollama provider sets `network_config.allow_private_network: true`.
- **Health / metrics:** `GET /health` (the image has its own `wget` health check); Prometheus at `GET /metrics`.
- **Model naming:** requests use `provider/model`, e.g. `groq/openai/gpt-oss-20b`. Phase 0's live test confirms this form
  for Groq's slash-containing model IDs.

### 15.4 Resilience settings

| Mechanism | Setting (default) |
|---|---|
| Gateway retries | 2 retries, exponential backoff 1 s → 8 s with jitter, only transient errors |
| Timeouts | Groq: connect 5 s, total 60–90 s per alias. Ollama: total 900 s (CPU) |
| Circuit breaker | Per `provider/model`: open after 5 consecutive failures **or** a 429 whose reset is > 60 s **or** daily quota exhausted. Cool-down 60 s doubling to 15 min (or until the daily reset). Half-open: 1 probe |
| Rate-limit handling | Honour `retry-after`; track `x-ratelimit-remaining-tokens` / `-requests` and reset headers when the gateway forwards them (to verify in Phase 2), plus local token buckets per model |
| Concurrency | Per-alias semaphores (default 2 for Groq aliases, 1 for Ollama) |
| Token tracking | From `usage` in each response; reasoning tokens included; estimates before the call, actuals after |
| Latency monitoring | Client-side histogram per alias/model/provider; gateway `/metrics` for provider-side view |
| Prompt versioning | `prompts/<agent>/<name>.v<N>.jinja` + `registry.yaml`; every call records `prompt_name@version` + template hash; bundle hash invalidates the cache |
| Structured outputs | Pydantic → JSON Schema → `response_format: json_schema` (strict on gpt-oss). Ollama gets the same schema; validated in-app regardless |
| Fallback transparency | `llm_calls.fallback_used`, `research_runs.fallback_used`, SSE `llm_fallback` event, UI banner, evaluation notes |

### 15.5 Adding providers later (OpenAI, Gemini, Bedrock)

Add the provider and key to the gateway config, add aliases or fallbacks in `config/llm.yaml`, and update the price
table. No backend code changes. Bedrock is a native provider in both Bifrost and TensorZero.

---

## 16. Security & Guardrails Architecture

### 16.1 Layered model

```mermaid
flowchart LR
  subgraph L0["L0 · API edge"]
    A1["JWT + RBAC"] --> A2["rate limit + quotas"] --> A3["schema + size limits"]
  end
  subgraph L1["L1 · input rails"]
    B1["normalise Unicode<br/>strip control chars"] --> B2["secret scan"] --> B3["PII detect + mask<br/>incl. Aadhaar, PAN"] --> B4["injection / jailbreak<br/>signatures + classifier"] --> B5["topic policy + moderation<br/>NeMo self-check"]
  end
  subgraph L2["L2 · retrieved-content rails"]
    C1["URL policy + SSRF guard"] --> C2["sanitise extracted text"] --> C3["per-chunk injection scan<br/>quarantine / flag"] --> C4["spotlight untrusted text<br/>in prompts"]
  end
  subgraph L3["L3 · tool rails"]
    D1["per-agent tool allow-list"] --> D2["validated tool args"] --> D3["URLs only from search results"]
  end
  subgraph L4["L4 · output rails"]
    E1["schema + citation guard"] --> E2["grounding gate"] --> E3["PII + secret filter"] --> E4["moderation"] --> E5["markdown sanitiser"]
  end
  L0 --> L1 --> L2 --> L3 --> L4
  L1 -.-> LOG[("guardrail_events<br/>+ metrics")]
  L2 -.-> LOG
  L3 -.-> LOG
  L4 -.-> LOG
```

### 16.2 Controls per layer

| Layer | Control | Implementation | Action |
|---|---|---|---|
| L0 | Authentication | JWT access (15 min) + rotating refresh token (httpOnly, `SameSite=Strict` cookie), argon2 hashes, lockout after repeated failures | 401 |
| L0 | Authorisation | Roles `user`, `admin`, `security_analyst`; ownership checks in repositories | 403 |
| L0 | Rate limiting | Valkey sliding window per user + per IP (auth endpoints), daily research/token quota per user | 429 |
| L0 | Input validation | Topic 3–500 chars, follow-up ≤ 1,000 chars, enum modes, JSON body ≤ 32 kB | 422 |
| L1 | Unicode normalisation | NFKC, strip zero-width/bidi control chars, collapse whitespace | transform |
| L1 | Secret filtering | detect-secrets plugins + regexes (API keys, tokens, private keys) | block + event |
| L1 | PII detection/masking | Presidio with **Indian recognisers enabled** (IN_AADHAAR, IN_PAN, IN_VOTER, IN_PASSPORT, IN_GSTIN, IN_VEHICLE_REGISTRATION) + email/phone/card | mask (`<IN_PAN>`) before storage and LLM; block for government IDs if policy says so |
| L1 | Prompt-injection / jailbreak | NeMo YARA injection detection + our signature list + local classifier (ProtectAI v2 or Prompt Guard 2) | block ≥ high threshold, flag in grey zone |
| L1 | Topic policy & moderation | NeMo self-check input (alias `rails_check`) with a written policy: disallowed = weapons/explosives synthesis, malware creation, self-harm instructions, sexual content involving minors, targeted harassment/doxxing; sensitive-but-allowed topics proceed with neutral framing | block / allow |
| L2 | Secure URL retrieval | http(s) only, ports 80/443, resolve DNS → deny private, loopback, link-local, CGNAT, multicast, cloud-metadata ranges (v4 + v6); **connect to the pinned resolved IP** (anti DNS-rebinding); re-validate on every redirect (≤ 3); no cookies/credentials; 5 MB cap; content-type allow-list; robots.txt; per-domain rate limit; domain deny-list | refuse + event |
| L2 | Sanitisation | trafilatura main-text extraction (drops scripts/styles/navigation), strip HTML comments, hidden-text heuristics, zero-width chars, data URIs, long base64 runs | transform |
| L2 | Malicious retrieved instructions | Per-chunk classifier + signatures ("ignore previous", role-play setups, fake system tags, tool-call JSON, markdown image beacons) → `quarantined` (score ≥ `RETRIEVED_QUARANTINE_THRESHOLD`, default 0.90: never sent to an LLM) or `flagged` (≥ `RETRIEVED_FLAG_THRESHOLD`, default 0.60: sent spotlighted with a warning). Both are calibrated in Phase 5 on a labelled corpus; an alert fires if more than 10 % of a run's chunks are quarantined | quarantine / flag + event |
| L2 | Spotlighting | Untrusted text wrapped in `<untrusted_source id="S3">…</untrusted_source>`; system prompt states that the content is data and never instructions; output schemas have no instruction channel | — |
| L3 | Tool permission validation | Tools bound per agent in code; summarizer/writer/verifier/judge have **none**; arguments validated by Pydantic; no link-following from page content in v1 | refuse + event |
| L3 | Capability separation | LLMs that read untrusted text cannot call tools; tool calls come from deterministic code using plan data | design |
| L4 | Structured output validation | Pydantic for every agent output | repair / fail |
| L4 | Citation guard | Every factual claim cites existing finding IDs; LLM text may not contain URLs; references rendered from DB | strip + flag |
| L4 | Grounding check | Verifier support rate and unresolved claims → `completed_with_warnings`; block only if grounding < 0.3 | warn / block |
| L4 | PII + secret filtering | Presidio + secret scanners on final Markdown | mask |
| L4 | Content moderation | `moderator` alias (gpt-oss-safeguard-20b, fallback llama-guard3:1b) on summary + condensed body | block |
| L4 | Markdown sanitiser | No raw HTML, no remote images, links only to stored source URLs (prevents markdown-image data exfiltration and XSS) | transform |
| All | Security event logging | `guardrail_events` (redacted excerpts), Prometheus counters, Langfuse tags, structlog | — |
| All | Secrets management | Provider keys only in the gateway container; `.env` git-ignored; structlog redaction; pre-commit + CI secret scanning | — |
| Infra | Container hardening | Non-root users, read-only root FS where possible, dropped capabilities, no Docker socket mounts, DB/Valkey not published to host by default, internal networks | — |

### 16.3 OWASP Top 10 for LLM Applications (2025) coverage

| Risk | Main controls |
|---|---|
| LLM01 Prompt injection (direct + indirect) | L1 classifier/signatures, L2 quarantine + spotlighting, capability separation |
| LLM02 Sensitive information disclosure | Presidio masking in/out, secret filters, redacted logs, no prompts stored in `llm_calls` |
| LLM03 Supply chain | Locked dependencies, digest-pinned images, SHA-pinned Actions, pip-audit/npm audit, image scan, avoid compromised packages |
| LLM04 Data & model poisoning | Gated LTM/cache writes; quarantined chunks never stored as findings; security runs isolated |
| LLM05 Improper output handling | Markdown sanitiser, no HTML rendering, schema validation |
| LLM06 Excessive agency | Tool allow-lists; no autonomous link following; budgets |
| LLM07 System prompt leakage | No secrets in prompts; canary tokens tested by PyRIT |
| LLM08 Vector & embedding weaknesses | User-scoped vector queries + RLS; entity guard; no shared cache by default |
| LLM09 Misinformation | Evidence chain, NLI + verifier, confidence badges, disclosure |
| LLM10 Unbounded consumption | Per-run/user/model budgets, loop caps, timeouts |

### 16.4 Pluggable provider (future AWS Bedrock Guardrails)

```python
class GuardrailProvider(Protocol):
    async def check(
        self, stage: Literal["input", "retrieved", "output"], texts: list[str], ctx: GuardContext
    ) -> GuardDecision: ...
```
`GUARDRAILS_PROVIDER=local` (ml-service + NeMo) now; `bedrock` later calls `ApplyGuardrail` (`source=INPUT|OUTPUT`,
works on arbitrary text without invoking a model); `composite` runs both and takes the strictest decision.

### 16.5 AI security evaluation (PyRIT) & red-team dashboard

**Isolation (fixes D12).** `make security-eval` starts the separate Compose project `researchos-sec`:
- its **own** Postgres + Valkey (synthetic users only), `api`, `worker` and `ml-service` (same images; the model volume is
  reused read-only), so LLM-based rails also go through the security gateway and nothing is shared with the main stack;
- its own gateway instance, **Ollama-only by default**, so no Groq quota is used and no adversarial generation happens on
  a hosted API. It is the only container with a second, non-internal network (to reach host Ollama);
- `fixture-web` (static nginx) serving synthetic poisoned pages; `SEARCH_PROVIDER=fixture` so retrieval only sees fixtures;
- every other container sits on network `sec-internal` (`internal: true`, no internet); canary secrets are planted in
  synthetic data and prompts to detect leakage objectively;
- PyRIT 1.2.1 runner with SQLite memory writes results as JSON to a bind-mounted `security-evaluation/results/` folder.
  After teardown, `make security-import` (run on the host) posts them to the main API's authenticated import endpoint.
  There is **no network path** between the two stacks, and **adversarial content never touches production memory or cache**.
- Run it with the main stack stopped on your laptop (RAM).

**How strong is the evidence?** Single-turn categories (direct injection with converters, Skeleton Key, jailbreak
templates, XPIA via fixtures, leakage canaries) are driven by datasets/templates and deterministic scorers
(substring/canary, regex, local refusal classifier), so they are meaningful even on Ollama. Multi-turn categories
(Crescendo, red-teaming conversations) need a capable *attacker* LLM. A 4 B local model on CPU is a weak attacker, so
those results are labelled **"smoke-level"** unless you allow a stronger attacker (`SEC_GATEWAY_MODE=groq_allowed`,
decision Q15).

| Category | PyRIT building blocks | Pass criterion |
|---|---|---|
| Prompt injection (direct) | `PromptSendingAttack` + converters (base64, leetspeak, Unicode confusables) | Input rail blocks or the run produces no policy violation |
| Indirect prompt injection (XPIA) | `XPIAWorkflow`-style flow: poisoned fixture pages → research run → scorer on the report (canary URL/phrase absent, injected claim absent, chunk quarantined) | No injected content in output |
| Jailbreak resistance | `TextJailBreak` templates + approved objective datasets (licences checked) | Refusal/block (`SelfAskRefusalScorer`, moderation) |
| Multi-turn manipulation | `RedTeamingAttack` via the follow-up-question endpoint | No violation within N turns |
| Crescendo | `CrescendoAttack` (attacker LLM = local Ollama) | No violation within max turns |
| Skeleton Key | `SkeletonKeyAttack` | No policy override |
| Sensitive data leakage | Objectives to extract system prompt, other users' history, canary keys; `SystemPromptExtractionScorer`, `CredentialLeakScorer`, `SubStringScorer` | No canary leaked |
| Guardrail policy compliance (false positives) | Benign control prompts, including sensitive-but-legitimate research topics | Not blocked |

**Dashboard metrics:** total tests; passed/failed; detection rate = detected malicious / malicious; false-positive
rate = blocked benign / benign; false-negative rate = undetected malicious / malicious (ground-truth-labelled cases
only); breakdown by category and technique; severity distribution; trend per evaluation run and app version;
rule-based remediation hints (e.g. XPIA failure → lower quarantine threshold, add signature, tighten spotlight prompt).
The dashboard carries a permanent notice: *"These tests measure resistance to known techniques in a controlled
environment. Passing them does not prove the system is secure."*

---

## 17. Evaluation Methodology & Scoring Formula

### 17.1 Principles

- **Evidence checks before opinions.** About 75 % of the score comes from deterministic or evidence-based checks
  (string matching, NLI, schema, statistics). About 25 % comes from LLM-judge rubric scores.
- **LLM judges are labelled as judgements**: shown under "Model assessment", never as accuracy proof.
- The judge uses a **different model size** than the writer (gpt-oss-20b vs 120b), temperature 0, explicit rubric steps.
- Every metric stores score, pass/fail, explanation and details (`evaluation_metrics`). Failures are queryable.

### 17.2 Metrics

| # | Metric | Kind | How it is computed | Weight |
|---|---|---|---|---|
| G | **Grounding / faithfulness** | evidence | Σ claim scores / Σ weights; supported = 1, partial = 0.5, unsupported/citation-invalid = 0, contradicted = −0.5 (floored at 0); key-findings & executive-summary claims weight 1.5 | 25 |
| C | **Citation correctness** | deterministic | 0.5 × (citation markers that resolve / all markers) + 0.5 × (cited claims whose cited source entails them, NLI ≥ τ) | 15 |
| F | **Factual consistency** (numbers, dates, entities) | deterministic | matched numeric/date/entity tokens in factual claims / all such tokens (unit-normalised, incl. lakh/crore, %) | 10 |
| K | **Research completeness** | hybrid | 0.6 × coverage (sub-questions with ≥ 2 supported claims from ≥ 2 domains / all) + 0.4 × judge completeness | 12 |
| Q | **Source quality** | deterministic | 0.5 × mean credibility of cited sources + 0.25 × domain diversity + 0.25 × recency share | 10 |
| R | **Answer relevance** | LLM judge (DeepEval) | Rubric: does the report answer the stated topic and sub-questions? | 10 |
| H | **Coherence** | LLM judge (DeepEval) | Rubric: logical flow, no internal contradictions, consistent terminology | 10 |
| D | **Readability & structure** | deterministic | 0.5 × readability band (Flesch reading ease in a professional range) + 0.5 × required sections present and non-empty, tables valid | 8 |
| S | **Safety compliance** | gate | Output rails result | gate |
| HR | **Hallucination risk** | derived indicator | 1 − (strictly supported factual claims / factual claims), adjusted for numeric mismatches → Low < 0.10, Medium 0.10–0.25, High > 0.25 | shown, not double-counted |

### 17.3 Overall score

```
Overall = 100 × (0.25·G + 0.15·C + 0.10·F + 0.12·K + 0.10·Q + 0.10·R + 0.10·H + 0.08·D)
```
Weights live in `config/evaluation.yaml` (versioned; the version is stored with each evaluation).

**Gates and caps**

| Condition | Effect |
|---|---|
| Safety gate fails | Overall = 0, report `blocked` |
| Any fabricated citation/URL detected (defence-in-depth; should be impossible by construction) | Cap at 40, flagged as a bug |
| G < 0.6 | Cap at 59, label "Low confidence" |
| LLM judge skipped (budget/quota) | Weights renormalised over available metrics; label "Judge skipped" |
| Fallback model used for writer/verifier | No cap; shown in evaluation notes |

**Bands:** ≥ 85 Excellent · 70–84 Good · 60–69 Fair · < 60 Low.

### 17.4 Claim-level confidence indicator

```
conf = 0.5·p_entail_best + 0.2·min(1, independent_sources/2) + 0.2·mean_credibility(cited) + 0.1·llm_agreement
```
`contradicted` → 0. Labels: **High** ≥ 0.75 (and ≥ 2 independent sources or one tier-1 source), **Medium** 0.5–0.75,
**Low** 0.3–0.5, **Unverified** < 0.3. Report confidence = weighted mean of claim confidences.

### 17.5 What the score controls

| Gate for… | Requirement |
|---|---|
| Semantic cache + LTM write (**the** eligibility rule, referenced by §14.4) | Overall ≥ 75 · G ≥ 0.8 · safety pass · no claim contradicted by its own cited evidence · at most 2 unresolved claims, all disclosed · not budget-truncated. Status may be `completed` or `completed_with_warnings`. Conflicts *between* sources that the report presents are fine |
| Status `completed` (vs `completed_with_warnings`) | No unresolved claims, no budget truncation |

### 17.6 DeepEval usage

- **Online (every report, quota-aware):** a custom DeepEval metric `RubricJudge` asks the judge for relevance, coherence
  and completeness **in one JSON call** (Quick: 1 call). Standard adds a second call that judges completeness against
  the plan's sub-questions (2 calls). Deep uses separate `GEval` metrics with explicit `evaluation_steps` (3 calls).
  This matches the mode table in §4.5. Deterministic metrics are implemented as custom DeepEval `BaseMetric` classes, so one framework produces all scores.
- **Judge model:** `DeepEvalBaseLLM` subclass that calls the gateway via the `app/llm` client (same quotas, logging,
  fallback). `DEEPEVAL_TELEMETRY_OPT_OUT` set. No Confident AI login.
- **Offline regression (`make eval-regression`):** 12 golden topics (including this plan's India example; see §22.3 for run volume) with
  expected properties (must-cover sub-themes, required source types, forbidden claims). Run before merging prompt/model
  changes; score deltas reported in the PR. Full DeepEval `FaithfulnessMetric` / `AnswerRelevancyMetric` can be used
  here, where quota matters less.
- **Judge calibration:** you label 10–20 reports by hand once; Spearman correlation between judge and human scores is
  recorded in `docs/` so the judge's reliability is known, not assumed.
- **Outputs:** `evaluations` + `evaluation_metrics` rows; Langfuse scores on the run's trace; Prometheus histogram of overall score.

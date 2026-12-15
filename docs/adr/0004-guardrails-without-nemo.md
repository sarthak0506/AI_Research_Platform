# ADR-0004: Guardrails are composed in-house from Presidio, an ONNX injection classifier and rules; no NeMo Guardrails

- Status: accepted (builder's call, 2026-12-15). It changes plan P5 T5.3, which wanted NeMo Guardrails "IORails".
- Checked against official sources on 2026-12-15: PyPI JSON, the projects' GitHub release tags and Hugging Face API/model cards.

## Context

P5 needs four things: PII masking (including Indian identifiers), prompt-injection detection on user input and on
retrieved pages, secret detection, and a topic policy. All of it has to run on a CPU, offline, at no cost, and
without torch: the ml-service uses ONNX Runtime and fastembed, and disk space is tight.

## Decision

| Need | Choice | Licence | Notes |
|---|---|---|---|
| PII | `presidio-analyzer` / `presidio-anonymizer` 2.2.366 + spaCy `en_core_web_sm` 3.8.0 (12.8 MB) | MIT | The India recognisers (`IN_AADHAAR`, `IN_PAN`, `IN_VOTER`, `IN_PASSPORT`, `IN_GSTIN`, `IN_VEHICLE_REGISTRATION`) are **disabled by default**, so they are added in code. Presidio's default model is `en_core_web_lg` and it downloads it at runtime if missing, so the model is set explicitly and baked in. No torch. **Masked:** contact and identity numbers only (email, phone, card, IBAN, US SSN, the six Indian IDs). **Not masked:** names, places, organisations: research reports legitimately discuss public figures, companies and countries, and masking them would destroy the report. So spaCy's NER is not used for masking, and the small model suffices (the plan named `en_core_web_md`). |
| Prompt injection | `protectai/deberta-v3-base-prompt-injection-v2`, official ONNX export (738.6 MB), pinned to commit `90c9989b1a342275dd0d1a95aad283c04e075671`, run with plain `onnxruntime` + `tokenizers` | Apache-2.0, not gated | Labels `0 SAFE`, `1 INJECTION`; 512 tokens. **Limits:** the project is archived, it is English-only, and its card says it does not detect jailbreaks. Signatures and the topic policy cover part of that gap. |
| Known attack patterns | Our own signature list (`backend/app/guardrails/signatures.py`) on NFKC-normalised text with zero-width and bidi characters removed | — | Kept deliberately narrow so ordinary research text is not flagged. |
| Secrets | Our own patterns (`backend/app/guardrails/secrets.py`): Groq, OpenAI, Anthropic, Google, AWS, GitHub, Slack and Hugging Face keys, private keys, JWTs, `password=` assignments | — | detect-secrets 1.5.0 (last release 2024-05) keeps global settings that would need a lock; for these patterns plain regexes are simpler. |
| Topic policy | Optional LLM self-check through the gateway (alias `rails_check`), off by default | — | `GUARDRAILS_LLM_SELFCHECK_ENABLED`. It uses LLM quota, so it is opt-in. |

### Why not NeMo Guardrails 0.25.0

It is Apache-2.0 and pulls no torch, but it adds nothing we can use on a CPU without an LLM:

- its YARA "injection detection" rail targets code, SQL, template and XSS injection in *outputs*, not prompt injection;
- "self check input" needs an LLM call, which our optional gateway self-check already covers;
- its jailbreak heuristics need GPT-2-large through torch;
- 0.25.0 deprecates `LLMRails` and Colang, so the API is changing under us.

### Not chosen

- **Meta `Llama-Prompt-Guard-2-22M`.** It is gated, under the Llama 4 Community License (not OSI open source), and Meta
  publishes no official ONNX. Meta's own AgentDojo table scores it much higher (78.4 % vs 22.2 %), so it stays an
  optional swap if the user accepts that licence.
- **`optimum`.** It requires torch.

## Consequences

- About 1 GB more disk: the classifier, the spaCy model and the libraries.
- On CPU the classifier is the slowest step, roughly 0.2–0.4 s per 512-token chunk. Only chunks of *selected*
  sources are classified.
- The detection rate and false-positive rate are measured on our own labelled set and reported in the phase report.
  Passing those tests does not prove the rails stop every attack.

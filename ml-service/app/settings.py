"""ml-service settings, read from the environment once at startup.

- `EMBEDDING_MODEL` (default `BAAI/bge-small-en-v1.5`): fastembed model id served by `/embed`.
- `NLI_MODEL` (default `cross-encoder/nli-deberta-v3-small`): Hugging Face repo served by `/nli`.
  It must hold an ONNX export at `onnx/model.onnx`, a `tokenizer.json` and a `config.json` whose
  `id2label` names exactly entailment, contradiction and neutral.
- `NLI_MODEL_REVISION` (default: `DEFAULT_NLI_REVISION` when `NLI_MODEL` is the default, else
  the repo's default branch): the commit (or branch or tag) of `NLI_MODEL` to download and load.
- `INJECTION_MODEL` (default `protectai/deberta-v3-base-prompt-injection-v2`) and
  `INJECTION_MODEL_REVISION` (pinned like the NLI model): the classifier served by
  `/injection/classify`; an ONNX export under `onnx/` with labels SAFE and INJECTION.
- `PII_SPACY_MODEL` (default `en_core_web_sm`, installed in the image) and `PII_SCORE_THRESHOLD`
  (default 0.5): Presidio's pipeline and the lowest score that masks a span (`/pii/mask`).
- `MODEL_CACHE_DIR` (default `/models`): Hugging Face cache directory for every model (the
  `hf-cache` volume).
- `MODELS_OFFLINE` (default `0`): `1` never downloads; a model missing from the cache keeps
  `/health/ready` at 503 with the reason.
- `OMP_NUM_THREADS` (default: all usable CPUs): onnxruntime intra-op threads per model session.

onnxruntime does not read `OMP_NUM_THREADS` itself, so the value is passed explicitly as the
session's thread count.
"""

import os
from collections.abc import Mapping
from dataclasses import dataclass

DEFAULT_EMBEDDING_MODEL = "BAAI/bge-small-en-v1.5"
DEFAULT_MODEL_CACHE_DIR = "/models"
DEFAULT_NLI_MODEL = "cross-encoder/nli-deberta-v3-small"
DEFAULT_NLI_REVISION = "fa2804872c3b4bd748f38c0185cc85775361e735"  # pragma: allowlist secret
"""Pinned commit of `DEFAULT_NLI_MODEL`: the head of `main` on 2025-04-15, with its ONNX exports."""

DEFAULT_INJECTION_MODEL = "protectai/deberta-v3-base-prompt-injection-v2"
DEFAULT_INJECTION_REVISION = "90c9989b1a342275dd0d1a95aad283c04e075671"  # pragma: allowlist secret
"""Pinned commit of `DEFAULT_INJECTION_MODEL`: the head of `main` on 2026-12-15 (ADR-0004)."""
DEFAULT_PII_SPACY_MODEL = "en_core_web_sm"
DEFAULT_PII_THRESHOLD = 0.5

_TRUE = {"1", "true", "yes", "on"}
_FALSE = {"", "0", "false", "no", "off"}


def _parse_bool(name: str, raw: str) -> bool:
    value = raw.strip().lower()
    if value in _TRUE:
        return True
    if value in _FALSE:
        return False
    raise ValueError(f"{name} must be 1/0 (or true/false), got {raw!r}")


def _parse_threads(name: str, raw: str) -> int | None:
    value = raw.strip()
    if not value:
        return None
    try:
        threads = int(value)
    except ValueError:
        raise ValueError(f"{name} must be a positive integer, got {raw!r}") from None
    if threads < 1:
        raise ValueError(f"{name} must be a positive integer, got {raw!r}")
    return threads


@dataclass(frozen=True)
class Settings:
    embedding_model: str = DEFAULT_EMBEDDING_MODEL
    model_cache_dir: str = DEFAULT_MODEL_CACHE_DIR
    models_offline: bool = False
    threads: int | None = None
    nli_model: str = DEFAULT_NLI_MODEL
    nli_revision: str | None = DEFAULT_NLI_REVISION
    """None means the repo's default branch. Pass it whenever `nli_model` is not the default."""
    injection_model: str = DEFAULT_INJECTION_MODEL
    injection_revision: str | None = DEFAULT_INJECTION_REVISION
    pii_spacy_model: str = DEFAULT_PII_SPACY_MODEL
    pii_threshold: float = DEFAULT_PII_THRESHOLD

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "Settings":
        source = os.environ if env is None else env
        nli_model = source.get("NLI_MODEL", "").strip() or DEFAULT_NLI_MODEL
        pinned = DEFAULT_NLI_REVISION if nli_model == DEFAULT_NLI_MODEL else None
        injection_model = source.get("INJECTION_MODEL", "").strip() or DEFAULT_INJECTION_MODEL
        injection_pinned = (
            DEFAULT_INJECTION_REVISION if injection_model == DEFAULT_INJECTION_MODEL else None
        )
        threshold = float(source.get("PII_SCORE_THRESHOLD", "").strip() or DEFAULT_PII_THRESHOLD)
        if not 0 < threshold <= 1:
            raise ValueError(f"PII_SCORE_THRESHOLD must be in (0, 1], got {threshold}")
        return cls(
            embedding_model=source.get("EMBEDDING_MODEL", "").strip() or DEFAULT_EMBEDDING_MODEL,
            model_cache_dir=source.get("MODEL_CACHE_DIR", "").strip() or DEFAULT_MODEL_CACHE_DIR,
            models_offline=_parse_bool("MODELS_OFFLINE", source.get("MODELS_OFFLINE", "")),
            threads=_parse_threads("OMP_NUM_THREADS", source.get("OMP_NUM_THREADS", "")),
            nli_model=nli_model,
            nli_revision=source.get("NLI_MODEL_REVISION", "").strip() or pinned,
            injection_model=injection_model,
            injection_revision=(
                source.get("INJECTION_MODEL_REVISION", "").strip() or injection_pinned
            ),
            pii_spacy_model=(source.get("PII_SPACY_MODEL", "").strip() or DEFAULT_PII_SPACY_MODEL),
            pii_threshold=threshold,
        )

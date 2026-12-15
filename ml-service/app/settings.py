"""ml-service settings, read from the environment once at startup.

- `EMBEDDING_MODEL` (default `BAAI/bge-small-en-v1.5`): fastembed model id served by `/embed`.
- `MODEL_CACHE_DIR` (default `/models`): fastembed `cache_dir` (the `hf-cache` volume).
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

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "Settings":
        source = os.environ if env is None else env
        return cls(
            embedding_model=source.get("EMBEDDING_MODEL", "").strip() or DEFAULT_EMBEDDING_MODEL,
            model_cache_dir=source.get("MODEL_CACHE_DIR", "").strip() or DEFAULT_MODEL_CACHE_DIR,
            models_offline=_parse_bool("MODELS_OFFLINE", source.get("MODELS_OFFLINE", "")),
            threads=_parse_threads("OMP_NUM_THREADS", source.get("OMP_NUM_THREADS", "")),
        )

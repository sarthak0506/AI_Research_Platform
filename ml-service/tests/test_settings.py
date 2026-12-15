import re

import pytest
from app.settings import (
    DEFAULT_EMBEDDING_MODEL,
    DEFAULT_MODEL_CACHE_DIR,
    DEFAULT_NLI_MODEL,
    DEFAULT_NLI_REVISION,
    Settings,
)


def test_defaults() -> None:
    assert Settings.from_env({}) == Settings(
        embedding_model=DEFAULT_EMBEDDING_MODEL,
        model_cache_dir=DEFAULT_MODEL_CACHE_DIR,
        models_offline=False,
        threads=None,
        nli_model=DEFAULT_NLI_MODEL,
        nli_revision=DEFAULT_NLI_REVISION,
    )
    assert Settings.from_env({}) == Settings()
    assert DEFAULT_EMBEDDING_MODEL == "BAAI/bge-small-en-v1.5"
    assert DEFAULT_MODEL_CACHE_DIR == "/models"
    assert DEFAULT_NLI_MODEL == "cross-encoder/nli-deberta-v3-small"
    assert re.fullmatch(r"[0-9a-f]{40}", DEFAULT_NLI_REVISION), "pin a full commit hash"


def test_reads_environment() -> None:
    settings = Settings.from_env(
        {
            "EMBEDDING_MODEL": "BAAI/bge-base-en-v1.5",
            "MODEL_CACHE_DIR": "/cache",
            "MODELS_OFFLINE": "1",
            "OMP_NUM_THREADS": "2",
        }
    )
    assert settings == Settings("BAAI/bge-base-en-v1.5", "/cache", True, 2)


def test_nli_revision_is_pinned_only_for_the_default_model() -> None:
    assert Settings.from_env({"NLI_MODEL": DEFAULT_NLI_MODEL}).nli_revision == DEFAULT_NLI_REVISION
    other = Settings.from_env({"NLI_MODEL": "org/other-nli"})
    assert (other.nli_model, other.nli_revision) == ("org/other-nli", None)
    pinned = Settings.from_env({"NLI_MODEL": "org/other-nli", "NLI_MODEL_REVISION": " abc123 "})
    assert (pinned.nli_model, pinned.nli_revision) == ("org/other-nli", "abc123")
    assert Settings.from_env({"NLI_MODEL_REVISION": "main"}).nli_revision == "main"


@pytest.mark.parametrize(("name", "value"), [("MODELS_OFFLINE", "maybe"), ("OMP_NUM_THREADS", "0")])
def test_invalid_values_fail_fast(name: str, value: str) -> None:
    with pytest.raises(ValueError, match=name):
        Settings.from_env({name: value})

import pytest
from app.settings import DEFAULT_EMBEDDING_MODEL, DEFAULT_MODEL_CACHE_DIR, Settings


def test_defaults() -> None:
    assert Settings.from_env({}) == Settings(
        embedding_model=DEFAULT_EMBEDDING_MODEL,
        model_cache_dir=DEFAULT_MODEL_CACHE_DIR,
        models_offline=False,
        threads=None,
    )
    assert DEFAULT_EMBEDDING_MODEL == "BAAI/bge-small-en-v1.5"
    assert DEFAULT_MODEL_CACHE_DIR == "/models"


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


@pytest.mark.parametrize(("name", "value"), [("MODELS_OFFLINE", "maybe"), ("OMP_NUM_THREADS", "0")])
def test_invalid_values_fail_fast(name: str, value: str) -> None:
    with pytest.raises(ValueError, match=name):
        Settings.from_env({name: value})

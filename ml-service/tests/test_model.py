"""The real embedding model through the real app (fastembed, ONNX Runtime on CPU).

Tests marked `model` download bge-small-en-v1.5 (~70 MB) once into MODEL_CACHE_DIR, or
~/.cache/researchos-ml when it is unset. Skip them with `-m "not model"`.
"""

import math
import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from app.main import create_app
from app.settings import Settings
from fastapi.testclient import TestClient

from tests.conftest import wait_for_status

MODEL = "BAAI/bge-small-en-v1.5"


def model_cache_dir() -> str:
    return os.environ.get("MODEL_CACHE_DIR") or str(Path.home() / ".cache" / "researchos-ml")


def _cosine(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))  # the vectors are unit length


@pytest.fixture(scope="module")
def real_client() -> Iterator[TestClient]:
    settings = Settings(embedding_model=MODEL, model_cache_dir=model_cache_dir(), threads=2)
    with TestClient(create_app(settings)) as client:
        response = wait_for_status(client, "ok", timeout_s=600)
        assert response.status_code == 200, response.json()
        yield client


@pytest.mark.model
def test_embed_returns_384_dim_unit_vectors(real_client: TestClient) -> None:
    texts = ["Generative AI and employment in India", "", "word " * 1000]
    response = real_client.post("/embed", json={"texts": texts})
    assert response.status_code == 200
    body = response.json()
    assert body["model"] == MODEL
    assert body["dim"] == 384
    assert len(body["vectors"]) == len(texts)
    for vector in body["vectors"]:
        assert len(vector) == 384
        assert math.isclose(math.sqrt(sum(x * x for x in vector)), 1.0, abs_tol=1e-5)
    assert real_client.get("/health/ready").json() == {
        "status": "ok",
        "models": {"embedding": MODEL},
    }


@pytest.mark.model
def test_similar_texts_closer_than_unrelated(real_client: TestClient) -> None:
    texts = [
        "A cat is sleeping on the sofa.",
        "A kitten naps on the couch.",
        "India's central bank raised interest rates to curb inflation.",
    ]
    anchor, similar, unrelated = real_client.post("/embed", json={"texts": texts}).json()["vectors"]
    close, far = _cosine(anchor, similar), _cosine(anchor, unrelated)
    assert close > far + 0.1, (close, far)


@pytest.mark.model
def test_same_text_same_vector_across_batches(real_client: TestClient) -> None:
    text = "Retrieval-augmented generation grounds answers in sources."
    alone = real_client.post("/embed", json={"texts": [text]}).json()["vectors"][0]
    batched = real_client.post("/embed", json={"texts": ["x " * 300, text]}).json()["vectors"][1]
    assert _cosine(alone, batched) > 0.9999


def test_offline_without_cached_model_stays_503_with_reason(tmp_path: Path) -> None:
    # Real loader, empty cache, MODELS_OFFLINE=1: must not download, must say why it is not ready.
    settings = Settings(embedding_model=MODEL, model_cache_dir=str(tmp_path), models_offline=True)
    with TestClient(create_app(settings)) as client:
        response = wait_for_status(client, "failed", timeout_s=60)
        assert response.status_code == 503
        reason = response.json()["reason"]
        assert "MODELS_OFFLINE=1" in reason
        assert str(tmp_path) in reason
        assert client.post("/embed", json={"texts": ["x"]}).status_code == 503
    assert not any(path.suffix == ".onnx" for path in tmp_path.rglob("*")), "it downloaded"

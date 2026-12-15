"""The real embedding model through the real app (fastembed, ONNX Runtime on CPU).

Tests marked `model` use the session's `real_client`, which loads every default model (the NLI
model too); they download them once into MODEL_CACHE_DIR, or ~/.cache/researchos-ml when it is
unset (bge-small-en-v1.5 ~70 MB, nli-deberta-v3-small ~580 MB). Skip them with `-m "not model"`.
"""

import math
import time
from pathlib import Path

import pytest
from app.main import create_app
from app.settings import DEFAULT_INJECTION_MODEL, DEFAULT_NLI_MODEL, Settings
from fastapi.testclient import TestClient

from tests.conftest import GUARD_MODELS, wait_for_status

MODEL = "BAAI/bge-small-en-v1.5"


def _cosine(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b, strict=True))  # the vectors are unit length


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
        "models": {"embedding": MODEL, "nli": DEFAULT_NLI_MODEL, **GUARD_MODELS},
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
    # Real loaders, empty cache, MODELS_OFFLINE=1: must not download, must say why it is not ready.
    settings = Settings(embedding_model=MODEL, model_cache_dir=str(tmp_path), models_offline=True)
    with TestClient(create_app(settings)) as client:
        deadline = time.monotonic() + 60
        while True:  # "failed" as soon as one model fails; wait for the three downloaded ones
            response = wait_for_status(client, "failed", timeout_s=60)
            reason = response.json()["reason"]
            loaded = response.json()["models"]
            done = reason.count("failed to load") == 3 and "pii" in loaded
            if done or time.monotonic() > deadline:
                break
            time.sleep(0.02)
        assert response.status_code == 503
        assert f"embedding model {MODEL} failed to load" in reason
        assert f"nli model {DEFAULT_NLI_MODEL} failed to load" in reason
        assert f"injection model {DEFAULT_INJECTION_MODEL} failed to load" in reason
        assert reason.count("MODELS_OFFLINE=1") == 3
        assert reason.count(str(tmp_path)) == 3
        # The PII pipeline is a package in the image, so it loads without the cache.
        assert response.json()["models"] == {"pii": GUARD_MODELS["pii"]}
        assert client.post("/embed", json={"texts": ["x"]}).status_code == 503
        pair = {"premise": "a", "hypothesis": "b"}
        assert client.post("/nli", json={"pairs": [pair]}).status_code == 503
        assert client.post("/injection/classify", json={"texts": ["x"]}).status_code == 503
    assert not any(path.suffix == ".onnx" for path in tmp_path.rglob("*")), "it downloaded"

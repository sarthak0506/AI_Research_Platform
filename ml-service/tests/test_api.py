"""API behaviour with a fake embedder injected through the app factory (no model needed)."""

import math

from app.schemas import MAX_TEXT_CHARS, MAX_TEXTS
from app.settings import DEFAULT_EMBEDDING_MODEL, DEFAULT_NLI_MODEL

from tests.conftest import (
    FAKE_DIM,
    FAKE_MODEL,
    GUARD_MODELS,
    FakeEmbedder,
    FakeNliModel,
    LoaderGate,
    serve,
    wait_for_status,
)


def test_live_is_200_while_loading(gate: LoaderGate[FakeEmbedder]) -> None:
    with serve(gate) as client:
        assert client.get("/health/live").status_code == 200
        assert client.get("/health/ready").status_code == 503


def test_ready_503_before_load(
    gate: LoaderGate[FakeEmbedder], nli_gate: LoaderGate[FakeNliModel]
) -> None:
    with serve(gate, nli_gate) as client:
        response = client.get("/health/ready")
        assert response.status_code == 503
        assert response.json() == {
            "status": "loading",
            "models": GUARD_MODELS,
            "reason": (
                f"embedding model {DEFAULT_EMBEDDING_MODEL} is loading; "
                f"nli model {DEFAULT_NLI_MODEL} is loading"
            ),
        }

        gate.release()
        nli_gate.release()
        response = wait_for_status(client, "ok")
        assert response.status_code == 200
        assert response.json() == {
            "status": "ok",
            "models": {
                "embedding": DEFAULT_EMBEDDING_MODEL,
                "nli": DEFAULT_NLI_MODEL,
                **GUARD_MODELS,
            },
        }


def test_ready_503_with_reason_when_load_fails() -> None:
    failing = LoaderGate(FakeEmbedder(), error=RuntimeError("weights not found"))
    failing.release()
    with serve(failing) as client:
        response = wait_for_status(client, "failed")
        assert response.status_code == 503
        assert "weights not found" in response.json()["reason"]
        assert client.post("/embed", json={"texts": ["x"]}).status_code == 503


def test_embed_503_while_loading(gate: LoaderGate[FakeEmbedder]) -> None:
    with serve(gate) as client:
        response = client.post("/embed", json={"texts": ["hello"]})
        assert response.status_code == 503
        assert response.headers["retry-after"] == "5"
        assert "loading" in response.json()["detail"]
        assert gate.model.calls == []


def test_embed_validates_limits(gate: LoaderGate[FakeEmbedder]) -> None:
    gate.release()
    with serve(gate) as client:
        assert wait_for_status(client, "ok").status_code == 200

        assert client.post("/embed", json={"texts": ["t"] * (MAX_TEXTS + 1)}).status_code == 422
        assert client.post("/embed", json={"texts": []}).status_code == 422
        assert client.post("/embed", json={}).status_code == 422
        assert client.post("/embed", json={"texts": [1, 2]}).status_code == 422
        assert client.post("/embed", json={"texts": ["a"], "extra": 1}).status_code == 422
        assert gate.model.calls == []

        ok = client.post("/embed", json={"texts": ["t"] * MAX_TEXTS})
        assert ok.status_code == 200
        assert len(ok.json()["vectors"]) == MAX_TEXTS


def test_embed_truncates_long_texts(gate: LoaderGate[FakeEmbedder]) -> None:
    gate.release()
    with serve(gate) as client:
        wait_for_status(client, "ok")
        long_text = "a" * (MAX_TEXT_CHARS + 500)
        response = client.post("/embed", json={"texts": [long_text, "short"]})
        assert response.status_code == 200
        assert gate.model.calls == [["a" * MAX_TEXT_CHARS, "short"]]


def test_embed_returns_unit_vectors_in_order(gate: LoaderGate[FakeEmbedder]) -> None:
    gate.release()
    with serve(gate) as client:
        wait_for_status(client, "ok")
        response = client.post("/embed", json={"texts": ["a", "bbbbbbbb", ""]})
        assert response.status_code == 200
        body = response.json()
        assert body["model"] == FAKE_MODEL
        assert body["dim"] == FAKE_DIM
        vectors = body["vectors"]
        assert [len(v) for v in vectors] == [FAKE_DIM] * 3
        for vector in vectors:
            assert math.isclose(math.sqrt(sum(x * x for x in vector)), 1.0, rel_tol=1e-6)
        # The fake's first component grows with text length, so the order is observable.
        assert vectors[1][0] > vectors[0][0] > vectors[2][0]

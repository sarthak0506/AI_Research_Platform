import os
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import httpx
import pytest
from app.main import create_app
from app.settings import Settings
from fastapi.testclient import TestClient

FAKE_MODEL = "test/fake-embedder"
FAKE_DIM = 8
FAKE_NLI_MODEL = "test/fake-nli"


class FakeEmbedder:
    """Deterministic, deliberately unnormalised vectors; records what it was asked to embed."""

    model_name = FAKE_MODEL
    dim = FAKE_DIM

    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def embed(self, texts: list[str]) -> list[list[float]]:
        self.calls.append(list(texts))
        return [[float(len(t) + 1), 2.0, *([0.5] * (FAKE_DIM - 2))] for t in texts]


class FakeNliModel:
    """Logits that encode each pair, so the mapping, softmax and order are observable.

    Its labels are deliberately not in the real model's order: the service must map columns by
    label name. The entailment logit is the premise length, contradiction the hypothesis length.
    """

    model_name = FAKE_NLI_MODEL
    labels = ("neutral", "entailment", "contradiction")

    def __init__(self) -> None:
        self.calls: list[list[tuple[str, str]]] = []

    def logits(self, pairs: list[tuple[str, str]]) -> list[list[float]]:
        self.calls.append(list(pairs))
        return [[0.0, float(len(p)), float(len(h))] for p, h in pairs]


class LoaderGate[T]:
    """A model loader that blocks until `release()`, so tests can observe the loading state."""

    def __init__(self, model: T, error: Exception | None = None):
        self.model = model
        self.error = error
        self._event = threading.Event()

    def release(self) -> None:
        self._event.set()

    def __call__(self, settings: Settings) -> T:
        self._event.wait(timeout=30)
        if self.error is not None:
            raise self.error
        return self.model


def wait_for_status(client: TestClient, status: str, timeout_s: float = 10) -> httpx.Response:
    """Poll /health/ready until its body has `status` (or time runs out); returns the response."""
    deadline = time.monotonic() + timeout_s
    while True:
        response = client.get("/health/ready")
        if response.json()["status"] == status or time.monotonic() > deadline:
            return response
        time.sleep(0.02)


@contextmanager
def serve(
    gate: LoaderGate[FakeEmbedder], nli_gate: LoaderGate[FakeNliModel] | None = None
) -> Iterator[TestClient]:
    """Run the app with the gated fake loaders; without `nli_gate` the NLI fake loads at once.

    The gates are released before the client shuts down: the event loop waits for the loader
    threads on exit, so a still-blocked loader would stall the test.
    """
    if nli_gate is None:
        nli_gate = LoaderGate(FakeNliModel())
        nli_gate.release()
    app = create_app(Settings(), embedder_loader=gate, nli_loader=nli_gate)
    with TestClient(app) as client:
        try:
            yield client
        finally:
            gate.release()
            nli_gate.release()


@pytest.fixture
def gate() -> LoaderGate[FakeEmbedder]:
    return LoaderGate(FakeEmbedder())


@pytest.fixture
def nli_gate() -> LoaderGate[FakeNliModel]:
    return LoaderGate(FakeNliModel())


def model_cache_dir() -> str:
    return os.environ.get("MODEL_CACHE_DIR") or str(Path.home() / ".cache" / "researchos-ml")


@pytest.fixture(scope="session")
def real_client() -> Iterator[TestClient]:
    """The app with the real default models (both loaded once per test session)."""
    settings = Settings(model_cache_dir=model_cache_dir(), threads=2)
    with TestClient(create_app(settings)) as client:
        response = wait_for_status(client, "ok", timeout_s=600)
        assert response.status_code == 200, response.json()
        yield client

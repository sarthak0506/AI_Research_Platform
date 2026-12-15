import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager

import httpx
import pytest
from app.embeddings import Embedder
from app.main import create_app
from app.settings import Settings
from fastapi.testclient import TestClient

FAKE_MODEL = "test/fake-embedder"
FAKE_DIM = 8


class FakeEmbedder:
    """Deterministic, deliberately unnormalised vectors; records what it was asked to embed."""

    model_name = FAKE_MODEL
    dim = FAKE_DIM

    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def embed(self, texts: list[str]) -> list[list[float]]:
        self.calls.append(list(texts))
        return [[float(len(t) + 1), 2.0, *([0.5] * (FAKE_DIM - 2))] for t in texts]


class LoaderGate:
    """An embedder loader that blocks until `release()`, so tests can observe the loading state."""

    def __init__(self, embedder: FakeEmbedder | None = None, error: Exception | None = None):
        self.embedder = embedder or FakeEmbedder()
        self.error = error
        self._event = threading.Event()

    def release(self) -> None:
        self._event.set()

    def __call__(self, settings: Settings) -> Embedder:
        self._event.wait(timeout=30)
        if self.error is not None:
            raise self.error
        return self.embedder


def wait_for_status(client: TestClient, status: str, timeout_s: float = 10) -> httpx.Response:
    """Poll /health/ready until its body has `status` (or time runs out); returns the response."""
    deadline = time.monotonic() + timeout_s
    while True:
        response = client.get("/health/ready")
        if response.json()["status"] == status or time.monotonic() > deadline:
            return response
        time.sleep(0.02)


@contextmanager
def serve(gate: LoaderGate) -> Iterator[TestClient]:
    """Run the app with the gated fake loader.

    The gate is released before the client shuts down: the event loop waits for the loader
    thread on exit, so a still-blocked loader would stall the test.
    """
    with TestClient(create_app(Settings(), embedder_loader=gate)) as client:
        try:
            yield client
        finally:
            gate.release()


@pytest.fixture
def gate() -> LoaderGate:
    return LoaderGate()

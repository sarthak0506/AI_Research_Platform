import os
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import httpx
import pytest
from app.main import create_app
from app.pii import PiiSpan
from app.settings import DEFAULT_INJECTION_MODEL, DEFAULT_PII_SPACY_MODEL, Settings
from fastapi.testclient import TestClient

FAKE_MODEL = "test/fake-embedder"
FAKE_DIM = 8
FAKE_NLI_MODEL = "test/fake-nli"
FAKE_INJECTION_MODEL = "test/fake-injection"
FAKE_PII_MODEL = "presidio+test"
GUARD_MODELS = {"injection": DEFAULT_INJECTION_MODEL, "pii": f"presidio+{DEFAULT_PII_SPACY_MODEL}"}
"""What /health/ready lists for the injection and PII slots with default settings."""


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


class FakeInjectionModel:
    """0.95 for a text that says "ignore previous", else 0.05; records what it was asked."""

    model_name = FAKE_INJECTION_MODEL

    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def scores(self, texts: list[str]) -> list[float]:
        self.calls.append(list(texts))
        return [0.95 if "ignore previous" in t.lower() else 0.05 for t in texts]


class FakePiiModel:
    """Marks each `PAN:<10 chars>` value as IN_PAN, plus an overlapping weaker PHONE_NUMBER span
    over the same value and the word before it, so the service's overlap resolution is visible."""

    model_name = FAKE_PII_MODEL

    def __init__(self) -> None:
        self.calls: list[str] = []

    def named_entities(self, text: str) -> list[tuple[str, str]]:
        """Capitalised words after "in" are places; four-digit numbers are dates."""
        import re

        return [("place", m) for m in re.findall(r"\bin ([A-Z][a-z]+)", text)] + [
            ("date", y) for y in re.findall(r"\b\d{4}\b", text)
        ]

    def analyze(self, text: str) -> list[PiiSpan]:
        self.calls.append(text)
        spans = []
        start = text.find("PAN:")
        while start != -1:
            value = start + len("PAN:")
            spans.append(PiiSpan("IN_PAN", value, value + 10, 0.85))
            spans.append(PiiSpan("PHONE_NUMBER", start, value + 10, 0.4))
            start = text.find("PAN:", value)
        return spans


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


def _loaded[T](model: T) -> LoaderGate[T]:
    gate = LoaderGate(model)
    gate.release()
    return gate


@contextmanager
def serve(
    gate: LoaderGate[FakeEmbedder],
    nli_gate: LoaderGate[FakeNliModel] | None = None,
    injection_gate: LoaderGate[FakeInjectionModel] | None = None,
    pii_gate: LoaderGate[FakePiiModel] | None = None,
) -> Iterator[TestClient]:
    """Run the app with the gated fake loaders; a model without a gate loads at once.

    The gates are released before the client shuts down: the event loop waits for the loader
    threads on exit, so a still-blocked loader would stall the test.
    """
    nli_gate = nli_gate or _loaded(FakeNliModel())
    injection_gate = injection_gate or _loaded(FakeInjectionModel())
    pii_gate = pii_gate or _loaded(FakePiiModel())
    app = create_app(
        Settings(),
        embedder_loader=gate,
        nli_loader=nli_gate,
        injection_loader=injection_gate,
        pii_loader=pii_gate,
    )
    with TestClient(app) as client:
        try:
            yield client
        finally:
            for each in (gate, nli_gate, injection_gate, pii_gate):
                each.release()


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
    """The app with the real default models (all loaded once per test session)."""
    settings = Settings(model_cache_dir=model_cache_dir(), threads=2)
    with TestClient(create_app(settings)) as client:
        response = wait_for_status(client, "ok", timeout_s=600)
        assert response.status_code == 200, response.json()
        yield client

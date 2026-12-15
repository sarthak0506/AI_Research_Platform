"""`/nli` and readiness with a fake NLI model injected through the app factory (no model needed)."""

import math

import numpy as np
import pytest
from app.embeddings import ModelLoadError
from app.nli import fit_pair, score_pairs, softmax
from app.schemas import MAX_NLI_PAIRS, MAX_NLI_TEXT_CHARS
from app.settings import DEFAULT_EMBEDDING_MODEL, DEFAULT_NLI_MODEL

from tests.conftest import (
    FAKE_NLI_MODEL,
    GUARD_MODELS,
    FakeEmbedder,
    FakeNliModel,
    LoaderGate,
    serve,
    wait_for_status,
)


def _pairs(n: int) -> list[dict[str, str]]:
    return [{"premise": "p" * i, "hypothesis": "h"} for i in range(n)]


def test_ready_only_when_both_models_load(
    gate: LoaderGate[FakeEmbedder], nli_gate: LoaderGate[FakeNliModel]
) -> None:
    gate.release()
    with serve(gate, nli_gate) as client:
        response = wait_for_status(client, "ok", timeout_s=0.5)
        assert response.status_code == 503
        assert response.json() == {
            "status": "loading",
            "models": {"embedding": DEFAULT_EMBEDDING_MODEL, **GUARD_MODELS},
            "reason": f"nli model {DEFAULT_NLI_MODEL} is loading",
        }
        # The loaded embedding model serves while the NLI model is still loading.
        assert client.post("/embed", json={"texts": ["x"]}).status_code == 200

        nli_gate.release()
        response = wait_for_status(client, "ok")
        assert response.status_code == 200
        assert response.json()["models"] == {
            "embedding": DEFAULT_EMBEDDING_MODEL,
            "nli": DEFAULT_NLI_MODEL,
            **GUARD_MODELS,
        }


def test_nli_503_while_loading(
    gate: LoaderGate[FakeEmbedder], nli_gate: LoaderGate[FakeNliModel]
) -> None:
    gate.release()
    with serve(gate, nli_gate) as client:
        response = client.post("/nli", json={"pairs": _pairs(1)})
        assert response.status_code == 503
        assert response.headers["retry-after"] == "5"
        assert response.json()["detail"] == f"nli model {DEFAULT_NLI_MODEL} is loading"
        assert nli_gate.model.calls == []


def test_nli_503_when_load_failed(gate: LoaderGate[FakeEmbedder]) -> None:
    failing = LoaderGate(FakeNliModel(), error=RuntimeError("no onnx/model.onnx"))
    failing.release()
    gate.release()
    with serve(gate, failing) as client:
        response = wait_for_status(client, "failed")
        assert response.status_code == 503
        assert response.json()["models"] == {"embedding": DEFAULT_EMBEDDING_MODEL, **GUARD_MODELS}
        assert "no onnx/model.onnx" in response.json()["reason"]
        nli = client.post("/nli", json={"pairs": _pairs(1)})
        assert nli.status_code == 503
        assert nli.headers["retry-after"] == "5"
        assert "failed to load: no onnx/model.onnx" in nli.json()["detail"]


def test_nli_validates_limits(
    gate: LoaderGate[FakeEmbedder], nli_gate: LoaderGate[FakeNliModel]
) -> None:
    gate.release()
    nli_gate.release()
    with serve(gate, nli_gate) as client:
        wait_for_status(client, "ok")
        bad_bodies: list[object] = [
            {"pairs": []},
            {"pairs": _pairs(MAX_NLI_PAIRS + 1)},
            {},
            {"pairs": [{"premise": "a"}]},
            {"pairs": [{"premise": "a", "hypothesis": 1}]},
            {"pairs": [{"premise": "a", "hypothesis": "b", "label": "x"}]},
            {"pairs": [["a", "b"]]},
            {"pairs": _pairs(1), "extra": 1},
        ]
        for body in bad_bodies:
            assert client.post("/nli", json=body).status_code == 422, body
        assert nli_gate.model.calls == []

        ok = client.post("/nli", json={"pairs": _pairs(MAX_NLI_PAIRS)})
        assert ok.status_code == 200
        assert len(ok.json()["results"]) == MAX_NLI_PAIRS


def test_nli_returns_probabilities_in_request_order(
    gate: LoaderGate[FakeEmbedder], nli_gate: LoaderGate[FakeNliModel]
) -> None:
    gate.release()
    nli_gate.release()
    pairs = [("aaa", "b"), ("", ""), ("a", "bbbb"), ("aa", "bb")]
    with serve(gate, nli_gate) as client:
        wait_for_status(client, "ok")
        response = client.post(
            "/nli", json={"pairs": [{"premise": p, "hypothesis": h} for p, h in pairs]}
        )
        assert response.status_code == 200
        body = response.json()
        assert body["model"] == FAKE_NLI_MODEL
        assert nli_gate.model.calls == [pairs]

    results = body["results"]
    assert len(results) == len(pairs)
    for (premise, hypothesis), result in zip(pairs, results, strict=True):
        # The fake's logits: neutral 0, entailment len(premise), contradiction len(hypothesis).
        exps = {"n": 1.0, "e": math.exp(len(premise)), "c": math.exp(len(hypothesis))}
        total = sum(exps.values())
        assert result["p_entail"] == pytest.approx(exps["e"] / total)
        assert result["p_contradict"] == pytest.approx(exps["c"] / total)
        assert result["p_neutral"] == pytest.approx(exps["n"] / total)
        assert sum(result.values()) == pytest.approx(1.0)


def test_nli_cuts_texts_to_max_chars(
    gate: LoaderGate[FakeEmbedder], nli_gate: LoaderGate[FakeNliModel]
) -> None:
    gate.release()
    nli_gate.release()
    long_text = "x" * (MAX_NLI_TEXT_CHARS + 10)
    with serve(gate, nli_gate) as client:
        wait_for_status(client, "ok")
        pair = {"premise": long_text, "hypothesis": long_text}
        assert client.post("/nli", json={"pairs": [pair]}).status_code == 200
    [[(premise, hypothesis)]] = nli_gate.model.calls
    assert premise == hypothesis == "x" * MAX_NLI_TEXT_CHARS


class _Logits:
    """A minimal NLI model returning fixed logits."""

    model_name = "test/fixed"

    def __init__(self, labels: tuple[str, ...], logits: list[list[float]]) -> None:
        self.labels = labels
        self._logits = logits

    def logits(self, pairs: list[tuple[str, str]]) -> list[list[float]]:
        return self._logits


def test_score_pairs_maps_columns_by_label_name() -> None:
    model = _Logits(("Contradiction", "ENTAILMENT", "neutral"), [[0.0, 2.0, 1.0]])
    [scores] = score_pairs(model, [("p", "h")])
    probs = softmax(np.array([[0.0, 2.0, 1.0]]))[0]
    assert scores.p_contradict == pytest.approx(probs[0])
    assert scores.p_entail == pytest.approx(probs[1])
    assert scores.p_neutral == pytest.approx(probs[2])
    assert scores.p_entail > scores.p_neutral > scores.p_contradict


@pytest.mark.parametrize(
    ("labels", "logits", "error"),
    [
        (("entailment", "neutral"), [[0.0, 1.0]], ModelLoadError),
        (("entailment", "neutral", "other"), [[0.0, 1.0, 2.0]], ModelLoadError),
        (("entailment", "neutral", "contradiction"), [[0.0, 1.0]], RuntimeError),
        (("entailment", "neutral", "contradiction"), [[0.0, 1.0, 2.0]] * 2, RuntimeError),
        (("entailment", "neutral", "contradiction"), [[0.0, math.nan, 2.0]], RuntimeError),
    ],
    ids=["two-labels", "unknown-label", "wrong-width", "wrong-rows", "nan"],
)
def test_score_pairs_rejects_bad_model_output(
    labels: tuple[str, ...], logits: list[list[float]], error: type[Exception]
) -> None:
    with pytest.raises(error):
        score_pairs(_Logits(labels, logits), [("p", "h")])


def test_softmax_is_stable_for_large_logits() -> None:
    probs = softmax(np.array([[1000.0, 0.0, -1000.0]]))
    assert np.isfinite(probs).all()
    assert probs.sum() == pytest.approx(1.0)
    assert probs[0, 0] == pytest.approx(1.0)


@pytest.mark.parametrize(
    ("premise", "hypothesis", "kept"),
    [
        (10, 20, (10, 20)),  # fits: nothing cut
        (500, 9, (500, 9)),  # exactly the budget
        (1000, 20, (489, 20)),  # long premise: only the premise is cut
        (300, 300, (254, 255)),  # premise first, but it keeps half the budget
        (10, 1000, (10, 499)),  # short premise kept whole, the hypothesis is cut
        (0, 1000, (0, 509)),
        (1000, 1000, (254, 255)),
        (1000, 0, (509, 0)),
    ],
)
def test_fit_pair_truncates_premise_first(
    premise: int, hypothesis: int, kept: tuple[int, int]
) -> None:
    budget = 509  # 512 less [CLS], [SEP], [SEP]
    assert fit_pair(premise, hypothesis, budget) == kept
    assert sum(kept) <= budget

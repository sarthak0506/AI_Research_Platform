"""The real NLI model through the real app (nli-deberta-v3-small on ONNX Runtime, CPU).

Every test here is marked `model`: it downloads the ONNX export (~580 MB) once into
MODEL_CACHE_DIR (or ~/.cache/researchos-ml) unless it is already there.
"""

from pathlib import Path

import pytest
from app.nli import encode_pairs, fetch_nli_model
from app.settings import DEFAULT_NLI_MODEL, DEFAULT_NLI_REVISION
from fastapi.testclient import TestClient
from tokenizers import Tokenizer

from tests.conftest import model_cache_dir

PREMISE = "India's EV sales rose 40% in 2024."


def _nli(client: TestClient, pairs: list[tuple[str, str]]) -> list[dict[str, float]]:
    body = {"pairs": [{"premise": p, "hypothesis": h} for p, h in pairs]}
    response = client.post("/nli", json=body)
    assert response.status_code == 200, response.text
    assert response.json()["model"] == DEFAULT_NLI_MODEL
    results: list[dict[str, float]] = response.json()["results"]
    assert len(results) == len(pairs)
    return results


@pytest.mark.model
def test_nli_entailment(real_client: TestClient) -> None:
    [result] = _nli(real_client, [(PREMISE, "EV sales in India increased in 2024.")])
    assert result["p_entail"] > 0.7, result


@pytest.mark.model
def test_nli_contradiction(real_client: TestClient) -> None:
    [result] = _nli(real_client, [(PREMISE, "EV sales in India fell in 2024.")])
    assert result["p_contradict"] > 0.5, result


@pytest.mark.model
def test_nli_probabilities_sum_to_1(real_client: TestClient) -> None:
    pairs = [
        (PREMISE, "EV sales in India increased in 2024."),
        ("A man is eating pizza", "A man eats something"),
        ("A black race car starts up in front of a crowd of people.", "A man is driving."),
        ("", ""),
        ("word " * 3000, "a claim " * 3000),  # both far over 512 tokens
    ]
    for result in _nli(real_client, pairs):
        assert set(result) == {"p_entail", "p_contradict", "p_neutral"}
        assert all(0.0 <= p <= 1.0 for p in result.values()), result
        assert sum(result.values()) == pytest.approx(1.0, abs=1e-6)


@pytest.mark.model
def test_nli_keeps_request_order_and_is_batch_independent(real_client: TestClient) -> None:
    entail = (PREMISE, "EV sales in India increased in 2024.")
    contradict = (PREMISE, "EV sales in India fell in 2024.")
    long_pair = ("Background. " * 400 + PREMISE, "EV sales in India increased in 2024.")
    alone = _nli(real_client, [contradict])[0]
    batch = _nli(real_client, [entail, long_pair, contradict, ("x", "y"), entail])
    assert batch[0]["p_entail"] > 0.7
    assert batch[4]["p_entail"] > 0.7
    assert batch[2]["p_contradict"] > 0.5
    # Padding and length-sorted micro-batches must not change a pair's scores.
    for key, value in alone.items():
        assert batch[2][key] == pytest.approx(value, abs=1e-4)
    assert batch[0] == pytest.approx(batch[4], abs=1e-6)


@pytest.mark.model
def test_long_premise_is_truncated_first(real_client: TestClient) -> None:
    # The evidence is at the start; 3000 words of filler after it are cut, the claim survives.
    premise = PREMISE + " The rest of this report discusses other topics." * 300
    [result] = _nli(real_client, [(premise, "EV sales in India increased in 2024.")])
    assert result["p_entail"] > 0.7, result


@pytest.mark.model
def test_encode_pairs_truncates_to_512_tokens_premise_first(real_client: TestClient) -> None:
    # real_client has downloaded the model; read its tokenizer from the cache.
    path = fetch_nli_model(
        DEFAULT_NLI_MODEL, model_cache_dir(), revision=DEFAULT_NLI_REVISION, offline=True
    )
    tokenizer = Tokenizer.from_file(str(Path(path) / "tokenizer.json"))
    claim = "EV sales in India increased in 2024."
    short, long_premise, both_long = encode_pairs(
        tokenizer,
        [(PREMISE, claim), ("premise " * 2000, claim), ("premise " * 2000, "claim " * 2000)],
        max_length=512,
    )
    claim_tokens = tokenizer.encode(claim, add_special_tokens=False).tokens
    assert short.tokens[0] == "[CLS]"
    assert short.tokens[-1] == "[SEP]"
    assert short.tokens.count("[SEP]") == 2
    assert short.type_ids.count(1) == len(claim_tokens) + 1  # the claim and its [SEP]

    assert len(long_premise.ids) == 512
    assert long_premise.tokens[-len(claim_tokens) - 1 : -1] == claim_tokens  # claim kept whole

    assert len(both_long.ids) == 512
    sep = both_long.tokens.index("[SEP]")
    assert sep - 1 == 254  # the premise keeps half of the 509-token budget
    assert both_long.tokens[1:sep] == ["▁premise"] * 254
    assert both_long.tokens[sep + 1 : -1] == ["▁claim"] * 255
    # The texts are cut before the pair is encoded, so no truncated-off pieces are kept.
    assert [len(e.overflowing) for e in (short, long_premise, both_long)] == [0, 0, 0]


@pytest.mark.model
def test_encode_pairs_cuts_non_ascii_text_on_token_boundaries(real_client: TestClient) -> None:
    path = fetch_nli_model(
        DEFAULT_NLI_MODEL, model_cache_dir(), revision=DEFAULT_NLI_REVISION, offline=True
    )
    tokenizer = Tokenizer.from_file(str(Path(path) / "tokenizer.json"))
    premise = "Café naïve 中文 résumé, ₹4 lakh crore. " * 200
    [encoding] = encode_pairs(tokenizer, [(premise, "A claim.")], max_length=512)
    assert len(encoding.ids) <= 512
    assert encoding.tokens[:4] == ["[CLS]", "▁Café", "▁naïve", "▁"]
    assert encoding.tokens[-5:] == ["[SEP]", "▁A", "▁claim", ".", "[SEP]"]

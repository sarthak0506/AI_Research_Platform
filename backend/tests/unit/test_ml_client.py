import json

import httpx
import pytest
import respx
from app.tools.ml_client import (
    EMBED_BATCH_SIZE,
    NLI_BATCH_SIZE,
    MlServiceClient,
    MlServiceError,
    NliScores,
)

BASE_URL = "http://ml-service:8001"
DIM = 4


def _vectors_for(request: httpx.Request) -> httpx.Response:
    """Echo each text's number back as its vector, so order and batching are observable."""
    texts = json.loads(request.content)["texts"]
    vectors = [[float(text.removeprefix("t")), 0.0, 0.0, 1.0] for text in texts]
    return httpx.Response(200, json={"vectors": vectors, "model": "m", "dim": DIM})


@pytest.mark.asyncio
async def test_embed_batches_by_64() -> None:
    texts = [f"t{i}" for i in range(2 * EMBED_BATCH_SIZE + 2)]
    with respx.mock(base_url=BASE_URL, assert_all_called=True) as router:
        route = router.post("/embed").mock(side_effect=_vectors_for)
        async with httpx.AsyncClient() as http:
            vectors = await MlServiceClient(f"{BASE_URL}/", http).embed(texts)

    sizes = [len(json.loads(call.request.content)["texts"]) for call in route.calls]
    assert sizes == [64, 64, 2]
    assert [v[0] for v in vectors] == [float(i) for i in range(len(texts))]


@pytest.mark.asyncio
async def test_embed_empty_makes_no_request() -> None:
    with respx.mock(base_url=BASE_URL, assert_all_called=False) as router:
        route = router.post("/embed")
        async with httpx.AsyncClient() as http:
            assert await MlServiceClient(BASE_URL, http).embed([]) == []
    assert route.call_count == 0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(503, json={"detail": "embedding model is loading"}),
        httpx.Response(422, json={"detail": "too many texts"}),
        httpx.Response(200, json={"vectors": [[1.0, 0.0, 0.0, 0.0]], "model": "m", "dim": DIM}),
        httpx.Response(200, text="not json"),
    ],
    ids=["503", "422", "wrong-count", "bad-body"],
)
async def test_embed_error_raises(response: httpx.Response) -> None:
    with respx.mock(base_url=BASE_URL) as router:
        router.post("/embed").mock(return_value=response)
        async with httpx.AsyncClient() as http:
            with pytest.raises(MlServiceError):
                await MlServiceClient(BASE_URL, http).embed(["a", "b"])


@pytest.mark.asyncio
async def test_embed_transport_error_raises() -> None:
    with respx.mock(base_url=BASE_URL) as router:
        router.post("/embed").mock(side_effect=httpx.ConnectError("refused"))
        async with httpx.AsyncClient() as http:
            with pytest.raises(MlServiceError, match="refused"):
                await MlServiceClient(BASE_URL, http).embed(["a"])


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("outcome", "expected"),
    [
        (httpx.Response(200, json={"status": "ok", "models": {}}), True),
        (httpx.Response(503, json={"status": "loading"}), False),
        (httpx.ConnectError("refused"), False),
    ],
    ids=["ready", "loading", "down"],
)
async def test_ready(outcome: httpx.Response | Exception, expected: bool) -> None:
    with respx.mock(base_url=BASE_URL) as router:
        route = router.get("/health/ready")
        if isinstance(outcome, httpx.Response):
            route.mock(return_value=outcome)
        else:
            route.mock(side_effect=outcome)
        async with httpx.AsyncClient() as http:
            assert await MlServiceClient(BASE_URL, http).ready() is expected


def _scores_for(request: httpx.Request) -> httpx.Response:
    """Encode each premise's number in p_entail, so order and batching are observable."""
    pairs = json.loads(request.content)["pairs"]
    results = []
    for pair in pairs:
        n = int(pair["premise"].removeprefix("p"))
        p_entail = n / 1000
        results.append(
            {"p_entail": p_entail, "p_contradict": 0.0, "p_neutral": round(1 - p_entail, 6)}
        )
    return httpx.Response(200, json={"results": results, "model": "nli"})


@pytest.mark.asyncio
async def test_nli_batches_by_32_and_keeps_order() -> None:
    pairs = [(f"p{i}", f"h{i}") for i in range(2 * NLI_BATCH_SIZE + 3)]
    with respx.mock(base_url=BASE_URL, assert_all_called=True) as router:
        route = router.post("/nli").mock(side_effect=_scores_for)
        async with httpx.AsyncClient() as http:
            scores = await MlServiceClient(f"{BASE_URL}/", http).nli(pairs)

    sent = [json.loads(call.request.content)["pairs"] for call in route.calls]
    assert [len(batch) for batch in sent] == [32, 32, 3]
    assert sent[0][0] == {"premise": "p0", "hypothesis": "h0"}
    assert [p for batch in sent for p in batch] == [
        {"premise": p, "hypothesis": h} for p, h in pairs
    ]
    assert [s.p_entail for s in scores] == [i / 1000 for i in range(len(pairs))]
    assert all(isinstance(s, NliScores) for s in scores)


@pytest.mark.asyncio
async def test_nli_returns_frozen_scores() -> None:
    body = {"results": [{"p_entail": 0.9, "p_contradict": 0.04, "p_neutral": 0.06}], "model": "m"}
    with respx.mock(base_url=BASE_URL) as router:
        router.post("/nli").mock(return_value=httpx.Response(200, json=body))
        async with httpx.AsyncClient() as http:
            [scores] = await MlServiceClient(BASE_URL, http).nli([("premise", "hypothesis")])
    assert scores == NliScores(p_entail=0.9, p_contradict=0.04, p_neutral=0.06)
    with pytest.raises(AttributeError):
        scores.p_entail = 0.1  # type: ignore[misc]


@pytest.mark.asyncio
async def test_nli_empty_makes_no_request() -> None:
    with respx.mock(base_url=BASE_URL, assert_all_called=False) as router:
        route = router.post("/nli")
        async with httpx.AsyncClient() as http:
            assert await MlServiceClient(BASE_URL, http).nli([]) == []
    assert route.call_count == 0


_ONE_RESULT = {"p_entail": 0.5, "p_contradict": 0.25, "p_neutral": 0.25}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(503, json={"detail": "nli model is loading"}, headers={"Retry-After": "5"}),
        httpx.Response(422, json={"detail": "too many pairs"}),
        httpx.Response(500, text="Internal Server Error"),
        httpx.Response(200, json={"results": [_ONE_RESULT], "model": "m"}),
        httpx.Response(200, json={"results": [{**_ONE_RESULT, "p_entail": 1.5}] * 2, "model": "m"}),
        httpx.Response(200, json={"results": [{"p_entail": 0.5}] * 2, "model": "m"}),
        httpx.Response(200, text="not json"),
    ],
    ids=["503", "422", "500", "wrong-count", "out-of-range", "missing-field", "bad-body"],
)
async def test_nli_error_raises(response: httpx.Response) -> None:
    with respx.mock(base_url=BASE_URL) as router:
        router.post("/nli").mock(return_value=response)
        async with httpx.AsyncClient() as http:
            with pytest.raises(MlServiceError, match="/nli"):
                await MlServiceClient(BASE_URL, http).nli([("a", "b"), ("c", "d")])


@pytest.mark.asyncio
async def test_nli_error_in_a_later_batch_raises() -> None:
    pairs = [(f"p{i}", "h") for i in range(NLI_BATCH_SIZE + 1)]
    first = {"results": [_ONE_RESULT] * NLI_BATCH_SIZE, "model": "m"}
    with respx.mock(base_url=BASE_URL) as router:
        route = router.post("/nli").mock(
            side_effect=[
                httpx.Response(200, json=first),
                httpx.Response(503, json={"detail": "loading"}),
            ]
        )
        async with httpx.AsyncClient() as http:
            with pytest.raises(MlServiceError, match="503"):
                await MlServiceClient(BASE_URL, http).nli(pairs)
    assert route.call_count == 2


@pytest.mark.asyncio
async def test_nli_transport_error_raises() -> None:
    with respx.mock(base_url=BASE_URL) as router:
        router.post("/nli").mock(side_effect=httpx.ReadTimeout("timed out"))
        async with httpx.AsyncClient() as http:
            with pytest.raises(MlServiceError, match="timed out"):
                await MlServiceClient(BASE_URL, http).nli([("a", "b")])

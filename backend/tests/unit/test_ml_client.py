import json

import httpx
import pytest
import respx
from app.tools.ml_client import EMBED_BATCH_SIZE, MlServiceClient, MlServiceError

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

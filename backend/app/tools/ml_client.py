"""Client for ml-service, the local model service shared by the API and the worker.

`embed` sends at most `EMBED_BATCH_SIZE` (64, the service's per-request limit) texts per call and
returns the vectors in input order. Texts over 2000 characters are truncated by the service.
Any non-200 answer, transport error or malformed body raises `MlServiceError`.
"""

import httpx
from pydantic import BaseModel, ValidationError

EMBED_BATCH_SIZE = 64
READY_TIMEOUT_S = 5.0
_ERROR_BODY_CHARS = 200


class MlServiceError(Exception):
    """ml-service did not return a usable answer."""


class _EmbedResponse(BaseModel):
    vectors: list[list[float]]
    model: str
    dim: int


class MlServiceClient:
    def __init__(self, base_url: str, http: httpx.AsyncClient, timeout_s: float = 60) -> None:
        self._base_url = base_url.rstrip("/")
        self._http = http
        self._timeout_s = timeout_s

    async def embed(self, texts: list[str]) -> list[list[float]]:
        """One L2-normalised vector per text, in order."""
        vectors: list[list[float]] = []
        for start in range(0, len(texts), EMBED_BATCH_SIZE):
            batch = texts[start : start + EMBED_BATCH_SIZE]
            vectors.extend(await self._embed_batch(batch))
        return vectors

    async def ready(self) -> bool:
        """True when ml-service answers 200 on /health/ready (all models loaded)."""
        try:
            response = await self._http.get(
                f"{self._base_url}/health/ready", timeout=min(self._timeout_s, READY_TIMEOUT_S)
            )
        except httpx.HTTPError:
            return False
        return response.status_code == 200

    async def _embed_batch(self, batch: list[str]) -> list[list[float]]:
        url = f"{self._base_url}/embed"
        try:
            response = await self._http.post(url, json={"texts": batch}, timeout=self._timeout_s)
        except httpx.HTTPError as exc:
            raise MlServiceError(f"POST {url} failed: {exc!r}") from exc
        if response.status_code != 200:
            raise MlServiceError(
                f"POST {url} returned {response.status_code}: {response.text[:_ERROR_BODY_CHARS]}"
            )
        try:
            body = _EmbedResponse.model_validate_json(response.content)
        except ValidationError as exc:
            raise MlServiceError(f"POST {url} returned an invalid body: {exc}") from exc
        if len(body.vectors) != len(batch) or any(len(v) != body.dim for v in body.vectors):
            raise MlServiceError(
                f"POST {url} returned {len(body.vectors)} vectors for {len(batch)} texts "
                f"(dim {body.dim})"
            )
        return body.vectors

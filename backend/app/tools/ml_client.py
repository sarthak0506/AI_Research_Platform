"""Client for ml-service, the local model service shared by the API and the worker.

`embed` sends at most `EMBED_BATCH_SIZE` (64, the service's per-request limit) texts per call and
returns the vectors in input order. Texts over 2000 characters are truncated by the service.
`nli` sends at most `NLI_BATCH_SIZE` (32) (premise, hypothesis) pairs per call and returns their
entailment, contradiction and neutral probabilities in input order; the service truncates each
pair to the model's 512 tokens, premise first.
`classify_injection` returns P(prompt injection) per text and `mask_pii` the texts with contact
and identity numbers replaced by `<ENTITY>`; both send at most `GUARD_BATCH_SIZE` (32) texts per
call, each cut by the service to 16 000 characters.
Any non-200 answer, transport error or malformed body raises `MlServiceError`.
"""

from dataclasses import dataclass

import httpx
from pydantic import BaseModel, Field, ValidationError

EMBED_BATCH_SIZE = 64
NLI_BATCH_SIZE = 32
READY_TIMEOUT_S = 5.0
# a CPU worst case is 45-77 s per batch of 32 pairs on 2 threads (measured, Phase 4)
NLI_TIMEOUT_S = 120.0
GUARD_BATCH_SIZE = 32
# DeBERTa-base on CPU: 0.2-0.4 s per 512-token window, up to 8 windows per text
GUARD_TIMEOUT_S = 120.0
_ERROR_BODY_CHARS = 200


class MlServiceError(Exception):
    """ml-service did not return a usable answer."""


@dataclass(frozen=True)
class NliScores:
    """Softmax probabilities for one (premise, hypothesis) pair; they sum to 1."""

    p_entail: float
    p_contradict: float
    p_neutral: float


class _EmbedResponse(BaseModel):
    vectors: list[list[float]]
    model: str
    dim: int


class _NliResult(BaseModel):
    p_entail: float = Field(ge=0.0, le=1.0)
    p_contradict: float = Field(ge=0.0, le=1.0)
    p_neutral: float = Field(ge=0.0, le=1.0)


class _NliResponse(BaseModel):
    results: list[_NliResult]
    model: str


class _InjectionResponse(BaseModel):
    scores: list[float]
    model: str


class _PiiEntity(BaseModel):
    entity: str
    start: int
    end: int
    score: float


class _PiiResult(BaseModel):
    masked: str
    entities: list[_PiiEntity]


class _PiiResponse(BaseModel):
    results: list[_PiiResult]
    model: str


class _NamedEntity(BaseModel):
    label: str  # place | group | org | date
    text: str


class _EntitiesResult(BaseModel):
    entities: list[_NamedEntity]


class _EntitiesResponse(BaseModel):
    results: list[_EntitiesResult]
    model: str


@dataclass(frozen=True)
class PiiMasked:
    masked: str
    entities: list[str]  # entity types masked, in text order, e.g. ["IN_PAN"]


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

    async def nli(self, pairs: list[tuple[str, str]]) -> list[NliScores]:
        """Entailment, contradiction and neutral probabilities per (premise, hypothesis) pair.

        Results are in input order; the pairs go out in requests of `NLI_BATCH_SIZE`.
        """
        scores: list[NliScores] = []
        for start in range(0, len(pairs), NLI_BATCH_SIZE):
            batch = pairs[start : start + NLI_BATCH_SIZE]
            scores.extend(await self._nli_batch(batch))
        return scores

    async def classify_injection(self, texts: list[str]) -> list[float]:
        """P(prompt injection) per text, in order (the highest over the text's windows)."""
        scores: list[float] = []
        for start in range(0, len(texts), GUARD_BATCH_SIZE):
            batch = texts[start : start + GUARD_BATCH_SIZE]
            body = await self._post(
                "/injection/classify", {"texts": batch}, _InjectionResponse, GUARD_TIMEOUT_S
            )
            self._check_count("/injection/classify", len(body.scores), len(batch))
            scores.extend(min(max(s, 0.0), 1.0) for s in body.scores)
        return scores

    async def mask_pii(self, texts: list[str]) -> list[PiiMasked]:
        out: list[PiiMasked] = []
        for start in range(0, len(texts), GUARD_BATCH_SIZE):
            batch = texts[start : start + GUARD_BATCH_SIZE]
            body = await self._post("/pii/mask", {"texts": batch}, _PiiResponse, GUARD_TIMEOUT_S)
            self._check_count("/pii/mask", len(body.results), len(batch))
            out.extend(PiiMasked(r.masked, [e.entity for e in r.entities]) for r in body.results)
        return out

    async def entities(self, texts: list[str]) -> list[list[tuple[str, str]]]:
        """(kind, text) per text: places, groups, organisations and dates (spaCy NER)."""
        body = await self._post("/entities", {"texts": texts}, _EntitiesResponse, GUARD_TIMEOUT_S)
        self._check_count("/entities", len(body.results), len(texts))
        return [[(e.label, e.text) for e in r.entities] for r in body.results]

    def _check_count(self, path: str, got: int, sent: int) -> None:
        if got != sent:
            raise MlServiceError(f"POST {self._base_url}{path} returned {got} results for {sent}")

    async def ready(self) -> bool:
        """True when ml-service answers 200 on /health/ready (all models loaded)."""
        try:
            response = await self._http.get(
                f"{self._base_url}/health/ready", timeout=min(self._timeout_s, READY_TIMEOUT_S)
            )
        except httpx.HTTPError:
            return False
        return response.status_code == 200

    async def _post[T: BaseModel](
        self, path: str, payload: object, model: type[T], timeout_s: float | None = None
    ) -> T:
        url = f"{self._base_url}{path}"
        try:
            response = await self._http.post(
                url, json=payload, timeout=timeout_s or self._timeout_s
            )
        except httpx.HTTPError as exc:
            raise MlServiceError(f"POST {url} failed: {exc!r}") from exc
        if response.status_code != 200:
            raise MlServiceError(
                f"POST {url} returned {response.status_code}: {response.text[:_ERROR_BODY_CHARS]}"
            )
        try:
            return model.model_validate_json(response.content)
        except ValidationError as exc:
            raise MlServiceError(f"POST {url} returned an invalid body: {exc}") from exc

    async def _embed_batch(self, batch: list[str]) -> list[list[float]]:
        url = f"{self._base_url}/embed"
        body = await self._post("/embed", {"texts": batch}, _EmbedResponse)
        if len(body.vectors) != len(batch) or any(len(v) != body.dim for v in body.vectors):
            raise MlServiceError(
                f"POST {url} returned {len(body.vectors)} vectors for {len(batch)} texts "
                f"(dim {body.dim})"
            )
        return body.vectors

    async def _nli_batch(self, batch: list[tuple[str, str]]) -> list[NliScores]:
        payload = {"pairs": [{"premise": p, "hypothesis": h} for p, h in batch]}
        body = await self._post("/nli", payload, _NliResponse, timeout_s=NLI_TIMEOUT_S)
        if len(body.results) != len(batch):
            raise MlServiceError(
                f"POST {self._base_url}/nli returned {len(body.results)} results "
                f"for {len(batch)} pairs"
            )
        return [NliScores(r.p_entail, r.p_contradict, r.p_neutral) for r in body.results]

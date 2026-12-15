"""ResearchOS ml-service: local models behind HTTP, shared by the API and the worker.

Run with `uvicorn app.main:create_app --factory`. Endpoints:

- `GET /health/live`: 200 once the process serves HTTP.
- `GET /health/ready`: 200 `{"status": "ok", "models": {"embedding": "<id>", "nli": "<id>"}}`
  once every model is loaded; 503 with a `reason` while any is loading or after a load failure.
- `POST /embed {texts}`: `{vectors, model, dim}`, L2-normalised. Limits: at most `MAX_TEXTS` (64)
  texts per request (more is a 422); each text is truncated to `MAX_TEXT_CHARS` (2000)
  characters before embedding. 503 while the model is not loaded.
- `POST /nli {pairs: [{premise, hypothesis}]}`: `{results: [{p_entail, p_contradict,
  p_neutral}], model}`, softmax probabilities in request order. Limits: 1 to `MAX_NLI_PAIRS` (32)
  pairs (otherwise a 422); each pair is truncated to the model's 512 tokens, premise first (see
  `app.nli.fit_pair`). 503 while the model is not loaded.

Models load in a background task at startup. Inference runs in a worker thread, one request per
model at a time, so the event loop keeps answering health checks and the CPU is not
oversubscribed.
"""

import asyncio
import logging
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager, suppress
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse

from app.embeddings import Embedder, FastEmbedder, embed_texts
from app.model_slot import ModelSlot, ModelState
from app.nli import NliModel, OnnxNliModel, score_pairs
from app.schemas import (
    EmbedRequest,
    EmbedResponse,
    ErrorResponse,
    NliRequest,
    NliResponse,
    NliResult,
    ReadyResponse,
)
from app.settings import Settings

RETRY_AFTER_S = "5"


def load_fastembedder(settings: Settings) -> Embedder:
    return FastEmbedder.load(
        settings.embedding_model,
        settings.model_cache_dir,
        offline=settings.models_offline,
        threads=settings.threads,
    )


def load_onnx_nli(settings: Settings) -> NliModel:
    return OnnxNliModel.load(
        settings.nli_model,
        settings.model_cache_dir,
        revision=settings.nli_revision,
        offline=settings.models_offline,
        threads=settings.threads,
    )


def configure_logging() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")


def create_app(
    settings: Settings | None = None,
    *,
    embedder_loader: Callable[[Settings], Embedder] | None = None,
    nli_loader: Callable[[Settings], NliModel] | None = None,
) -> FastAPI:
    """Build the app. Tests inject the loaders; production loads fastembed and ONNX NLI."""
    configure_logging()
    cfg = settings or Settings.from_env()
    load_embedder = embedder_loader or load_fastembedder
    load_nli = nli_loader or load_onnx_nli
    embedding: ModelSlot[Embedder] = ModelSlot(
        "embedding", cfg.embedding_model, lambda: load_embedder(cfg)
    )
    nli: ModelSlot[NliModel] = ModelSlot("nli", cfg.nli_model, lambda: load_nli(cfg))
    slots: list[ModelSlot[Any]] = [embedding, nli]
    # One inference at a time per model; created inside the lifespan so it binds to the
    # server's event loop.
    gates: dict[str, asyncio.Semaphore] = {}

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        gates.clear()
        gates.update({slot.kind: asyncio.Semaphore(1) for slot in slots})
        tasks = [asyncio.create_task(slot.load()) for slot in slots]
        try:
            yield
        finally:
            for task in tasks:
                task.cancel()
            for task in tasks:
                with suppress(asyncio.CancelledError):
                    await task

    app = FastAPI(title="ResearchOS ml-service", version="0.1.0", lifespan=lifespan)

    @app.get("/health/live")
    async def live() -> dict[str, str]:
        return {"status": "ok"}

    @app.get(
        "/health/ready",
        response_model=ReadyResponse,
        response_model_exclude_none=True,
        responses={503: {"model": ReadyResponse, "description": "Loading or failed"}},
    )
    async def ready() -> JSONResponse:
        models = {s.kind: s.model_id for s in slots if s.state is ModelState.READY}
        reasons = [reason for s in slots if (reason := s.reason()) is not None]
        if not reasons:
            return JSONResponse({"status": "ok", "models": models})
        failed = any(s.state is ModelState.FAILED for s in slots)
        body = ReadyResponse(
            status="failed" if failed else "loading", models=models, reason="; ".join(reasons)
        )
        return JSONResponse(body.model_dump(), status_code=503)

    @app.post(
        "/embed",
        response_model=EmbedResponse,
        responses={503: {"model": ErrorResponse, "description": "Model not loaded"}},
    )
    async def embed(body: EmbedRequest) -> EmbedResponse:
        """Embed 1-64 texts; each is truncated to 2000 characters first."""
        embedder = loaded(embedding)
        async with gates[embedding.kind]:
            vectors = await asyncio.to_thread(embed_texts, embedder, body.texts)
        return EmbedResponse(vectors=vectors, model=embedder.model_name, dim=embedder.dim)

    @app.post(
        "/nli",
        response_model=NliResponse,
        responses={503: {"model": ErrorResponse, "description": "Model not loaded"}},
    )
    async def classify_pairs(body: NliRequest) -> NliResponse:
        """Entailment, contradiction and neutral probabilities for 1-32 (premise, hypothesis)."""
        model = loaded(nli)
        pairs = [(pair.premise, pair.hypothesis) for pair in body.pairs]
        async with gates[nli.kind]:
            scores = await asyncio.to_thread(score_pairs, model, pairs)
        return NliResponse(
            results=[
                NliResult(p_entail=s.p_entail, p_contradict=s.p_contradict, p_neutral=s.p_neutral)
                for s in scores
            ],
            model=model.model_name,
        )

    return app


def loaded[T](slot: ModelSlot[T]) -> T:
    """The slot's model, or a 503 with `Retry-After` while it is loading or after it failed."""
    value = slot.value
    if value is None:
        raise HTTPException(
            status_code=503, detail=slot.reason(), headers={"Retry-After": RETRY_AFTER_S}
        )
    return value

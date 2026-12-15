"""ResearchOS ml-service: local models behind HTTP, shared by the API and the worker.

Run with `uvicorn app.main:create_app --factory`. Endpoints:

- `GET /health/live`: 200 once the process serves HTTP.
- `GET /health/ready`: 200 `{"status": "ok", "models": {"embedding": "<model id>"}}` once every
  model is loaded; 503 with a `reason` while loading or after a load failure.
- `POST /embed {texts}`: `{vectors, model, dim}`, L2-normalised. Limits: at most `MAX_TEXTS` (64)
  texts per request (more is a 422); each text is truncated to `MAX_TEXT_CHARS` (2000)
  characters before embedding. 503 while the model is not loaded.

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
from app.schemas import EmbedRequest, EmbedResponse, ErrorResponse, ReadyResponse
from app.settings import Settings

RETRY_AFTER_S = "5"


def load_fastembedder(settings: Settings) -> Embedder:
    return FastEmbedder.load(
        settings.embedding_model,
        settings.model_cache_dir,
        offline=settings.models_offline,
        threads=settings.threads,
    )


def configure_logging() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")


def create_app(
    settings: Settings | None = None,
    *,
    embedder_loader: Callable[[Settings], Embedder] | None = None,
) -> FastAPI:
    """Build the app. Tests inject `embedder_loader`; production loads fastembed."""
    configure_logging()
    cfg = settings or Settings.from_env()
    loader = embedder_loader or load_fastembedder
    embedding: ModelSlot[Embedder] = ModelSlot(
        "embedding", cfg.embedding_model, lambda: loader(cfg)
    )
    slots: list[ModelSlot[Any]] = [embedding]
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
        embedder = embedding.value
        if embedder is None:
            raise HTTPException(
                status_code=503,
                detail=embedding.reason(),
                headers={"Retry-After": RETRY_AFTER_S},
            )
        async with gates[embedding.kind]:
            vectors = await asyncio.to_thread(embed_texts, embedder, body.texts)
        return EmbedResponse(vectors=vectors, model=embedder.model_name, dim=embedder.dim)

    return app

"""ResearchOS API application factory."""

import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

import httpx
import structlog
from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1 import (
    admin,
    auth,
    evaluations,
    health,
    memory,
    reports,
    research,
    security,
    users,
)
from app.core.errors import install_error_handlers
from app.core.logging import configure_logging
from app.core.settings import Settings, get_settings
from app.core.valkey import make_valkey
from app.db.session import make_engine, make_session_factory
from app.guardrails import GuardrailProvider
from app.guardrails.providers import get_guardrail_provider
from app.observability import metric_hooks, metrics
from app.tools.ml_client import MlServiceClient


def create_app(
    settings: Settings | None = None, guardrails: GuardrailProvider | None = None
) -> FastAPI:
    """The API app; `guardrails` replaces the provider built from settings (tests)."""
    settings = settings or get_settings()
    settings.require("JWT_SECRET", "POSTGRES_APP_PASSWORD", "VALKEY_PASSWORD")
    configure_logging(settings.LOG_LEVEL, settings.LOG_FORMAT)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = make_engine(settings)
        app.state.session_factory = make_session_factory(engine)
        app.state.valkey = make_valkey(settings)
        http = httpx.AsyncClient()
        ml = MlServiceClient(settings.ML_SERVICE_URL, http)
        app.state.guardrails = guardrails or get_guardrail_provider(settings, ml)
        metric_hooks.install()
        metrics.serve(settings.METRICS_PORT)
        yield
        await http.aclose()
        await app.state.valkey.aclose()
        await engine.dispose()

    docs = settings.API_DOCS_ENABLED
    app = FastAPI(
        title=settings.APP_NAME,
        version="0.1.0",
        lifespan=lifespan,
        docs_url="/docs" if docs else None,
        redoc_url="/redoc" if docs else None,
        openapi_url="/openapi.json" if docs else None,
    )
    app.state.settings = settings
    install_error_handlers(app)
    if settings.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origins,
            allow_credentials=True,
            allow_methods=["*"],
            allow_headers=["*"],
        )

    @app.middleware("http")
    async def trace_id_middleware(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        trace_id = request.headers.get("x-trace-id", "")[:64] or uuid.uuid4().hex
        request.state.trace_id = trace_id
        structlog.contextvars.bind_contextvars(trace_id=trace_id)
        try:
            response = await call_next(request)
        finally:
            structlog.contextvars.clear_contextvars()
        response.headers["x-trace-id"] = trace_id
        return response

    api_prefix = "/api/v1"
    app.include_router(health.router)
    app.include_router(auth.router, prefix=api_prefix)
    app.include_router(users.router, prefix=api_prefix)
    app.include_router(research.router, prefix=api_prefix)
    app.include_router(reports.router, prefix=api_prefix)
    app.include_router(evaluations.router, prefix=api_prefix)
    app.include_router(memory.router, prefix=api_prefix)
    app.include_router(admin.router, prefix=api_prefix)
    app.include_router(admin.models_router, prefix=api_prefix)
    app.include_router(security.router, prefix=api_prefix)
    app.include_router(security.internal_router, prefix=api_prefix)
    return app

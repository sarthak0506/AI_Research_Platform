"""Liveness and readiness probes."""

from typing import Any

import httpx
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text

router = APIRouter(prefix="/health", tags=["health"])


@router.get("/live")
async def live() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/ready")
async def ready(request: Request) -> JSONResponse:
    state = request.app.state
    checks: dict[str, Any] = {}
    try:
        async with state.session_factory() as session:
            await session.execute(text("select 1"))
        checks["database"] = "ok"
    except Exception as exc:
        checks["database"] = f"error: {type(exc).__name__}"
    try:
        await state.valkey.ping()
        checks["valkey"] = "ok"
    except Exception as exc:
        checks["valkey"] = f"error: {type(exc).__name__}"
    gateway_health = state.settings.GATEWAY_BASE_URL.removesuffix("/v1") + "/health"
    for name, url in (
        ("gateway", gateway_health),
        ("searxng", state.settings.SEARXNG_URL + "/healthz"),
    ):
        try:
            async with httpx.AsyncClient(timeout=3) as client:
                reply = await client.get(url)
            checks[name] = "ok" if reply.status_code == 200 else f"http {reply.status_code}"
        except Exception as exc:
            checks[name] = f"error: {type(exc).__name__}"
    healthy = all(value == "ok" for value in checks.values())
    return JSONResponse(
        {"status": "ok" if healthy else "degraded", "checks": checks},
        status_code=200 if healthy else 503,
    )

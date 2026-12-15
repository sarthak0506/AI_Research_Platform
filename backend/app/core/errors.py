"""RFC 9457 problem+json error responses with a trace_id."""

import uuid
from typing import Any

import structlog
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

PROBLEM_JSON = "application/problem+json"
log = structlog.get_logger()


class ApiError(Exception):
    def __init__(
        self, status: int, title: str, detail: str = "", headers: dict[str, str] | None = None
    ) -> None:
        super().__init__(detail or title)
        self.status = status
        self.title = title
        self.detail = detail
        self.headers = headers or {}


def problem(
    status: int, title: str, detail: str = "", trace_id: str = "", **extra: Any
) -> dict[str, Any]:
    body: dict[str, Any] = {"type": "about:blank", "title": title, "status": status}
    if detail:
        body["detail"] = detail
    body["trace_id"] = trace_id or uuid.uuid4().hex
    body.update(extra)
    return body


def _trace_id(request: Request) -> str:
    return str(getattr(request.state, "trace_id", "")) or uuid.uuid4().hex


def install_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(ApiError)
    async def _api_error(request: Request, exc: ApiError) -> JSONResponse:
        body = problem(exc.status, exc.title, exc.detail, _trace_id(request))
        return JSONResponse(body, exc.status, headers=exc.headers, media_type=PROBLEM_JSON)

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        body = problem(exc.status_code, str(exc.detail), "", _trace_id(request))
        headers = dict(exc.headers) if exc.headers else None
        return JSONResponse(body, exc.status_code, headers=headers, media_type=PROBLEM_JSON)

    @app.exception_handler(RequestValidationError)
    async def _validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
        errors = [
            {"loc": list(e.get("loc", [])), "msg": e.get("msg", ""), "type": e.get("type", "")}
            for e in exc.errors()
        ]
        body = problem(422, "Validation error", "", _trace_id(request), errors=errors)
        return JSONResponse(body, 422, media_type=PROBLEM_JSON)

    @app.exception_handler(Exception)
    async def _unhandled(request: Request, exc: Exception) -> JSONResponse:
        trace_id = _trace_id(request)
        log.exception("unhandled_error", trace_id=trace_id, error_type=type(exc).__name__)
        body = problem(500, "Internal server error", "", trace_id)
        return JSONResponse(body, 500, media_type=PROBLEM_JSON)

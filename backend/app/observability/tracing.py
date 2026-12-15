"""Langfuse tracing (plan T9.2): one trace per research run, a span per graph node, a generation
per LLM attempt (alias, model, token usage, status) and the evaluation scores.

Off unless ``TRACING_ENABLED=true`` and both Langfuse keys are set; then the no-op tracer is used
and nothing leaves the process. With ``LANGFUSE_MASK_CONTENT=true`` (the default) no prompt, model
answer, topic or web text is sent at all: only names, models, counts, timings and statuses. A mask
function also blanks any string payload, in case a later change passes one by mistake.

Tracing never breaks a run: every call into the SDK is guarded and logs a warning on failure.
"""

import hashlib
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import structlog

from app.core.settings import Settings

log = structlog.get_logger(__name__)
MASKED = "[masked]"


def langfuse_trace_id(run_id: str) -> str:
    """One trace per run: 32 lowercase hex chars (W3C trace id), derived from the run id so the
    worker and the admin page agree on it without storing anything."""
    return hashlib.sha256(f"researchos-run:{run_id}".encode()).hexdigest()[:32]


def langfuse_trace_url(ui_url: str, project_id: str, run_id: str) -> str:
    """Browser link to a run's trace, in the format the Langfuse SDK's ``get_trace_url`` builds:
    ``{ui}/project/{project_id}/traces/{trace_id}``."""
    return f"{ui_url.rstrip('/')}/project/{project_id}/traces/{langfuse_trace_id(run_id)}"


def mask_content(*, data: Any, **_: Any) -> Any:
    """Langfuse ``mask`` hook: keep structure and numbers, blank every string."""
    if isinstance(data, str):
        return MASKED
    if isinstance(data, dict):
        return {k: mask_content(data=v) for k, v in data.items()}
    if isinstance(data, list | tuple):
        return [mask_content(data=v) for v in data]
    return data


class Tracer:
    """The no-op tracer; :class:`LangfuseTracer` overrides every method."""

    enabled = False
    mask = True

    @contextmanager
    def node_span(
        self,
        run_id: str,
        name: str,
        branch: str | None = None,
        expected: tuple[type[BaseException], ...] = (),
    ) -> Iterator[None]:
        yield

    def generation_start(
        self,
        alias: str,
        model: str,
        *,
        provider: str,
        attempt: int,
        prompt_name: str | None = None,
        prompt_version: str | None = None,
        messages: Any = None,
    ) -> Any:
        return None

    def generation_end(
        self,
        handle: Any,
        *,
        status: str,
        input_tokens: int = 0,
        output_tokens: int = 0,
        cost_usd: float = 0.0,
        output: str | None = None,
    ) -> None:
        return None

    def score(self, run_id: str, name: str, value: float, comment: str | None = None) -> None:
        return None

    def flush(self) -> None:
        return None


class LangfuseTracer(Tracer):
    enabled = True

    def __init__(self, client: Any, mask: bool = True) -> None:
        self.client = client
        self.mask = mask

    @contextmanager
    def node_span(
        self,
        run_id: str,
        name: str,
        branch: str | None = None,
        expected: tuple[type[BaseException], ...] = (),
    ) -> Iterator[None]:
        """``expected`` exceptions (a pause for the user, a cancellation) end the span normally."""
        try:
            manager = self.client.start_as_current_observation(
                trace_context={"trace_id": langfuse_trace_id(run_id)},
                name=name,
                as_type="agent",
                metadata={"run_id": run_id, "branch": branch} if branch else {"run_id": run_id},
            )
            manager.__enter__()
        except Exception:
            log.warning("trace_span_failed", node=name, exc_info=True)
            yield
            return
        try:
            yield
        except expected:
            self._exit(manager, None, None, None)
            raise
        except BaseException as exc:
            self._exit(manager, type(exc), exc, exc.__traceback__)
            raise
        else:
            self._exit(manager, None, None, None)

    def generation_start(
        self,
        alias: str,
        model: str,
        *,
        provider: str,
        attempt: int,
        prompt_name: str | None = None,
        prompt_version: str | None = None,
        messages: Any = None,
    ) -> Any:
        try:
            return self.client.start_observation(
                name=alias,
                as_type="generation",
                model=model,
                input=None if self.mask else messages,
                metadata={
                    "alias": alias,
                    "provider": provider,
                    "attempt": attempt,
                    "prompt_name": prompt_name,
                    "prompt_version": prompt_version,
                },
            )
        except Exception:
            log.warning("trace_generation_failed", alias=alias, exc_info=True)
            return None

    def generation_end(
        self,
        handle: Any,
        *,
        status: str,
        input_tokens: int = 0,
        output_tokens: int = 0,
        cost_usd: float = 0.0,
        output: str | None = None,
    ) -> None:
        if handle is None:
            return
        try:
            handle.update(
                output=None if self.mask else output,
                usage_details={"input": input_tokens, "output": output_tokens},
                cost_details={"total": cost_usd},
                level="DEFAULT" if status == "ok" else "WARNING",
                status_message=None if status == "ok" else status,
            )
            handle.end()
        except Exception:
            log.warning("trace_generation_end_failed", exc_info=True)

    def score(self, run_id: str, name: str, value: float, comment: str | None = None) -> None:
        self._safe(
            "create_score",
            name=name,
            value=float(value),
            trace_id=langfuse_trace_id(run_id),
            data_type="NUMERIC",
            comment=None if self.mask else comment,
        )

    def flush(self) -> None:
        self._safe("flush")

    def _safe(self, method: str, *args: Any, **kwargs: Any) -> None:
        """Call a client method; a failure (even looking the method up) is only logged."""
        try:
            getattr(self.client, method)(*args, **kwargs)
        except Exception:
            log.warning("trace_call_failed", call=method, exc_info=True)

    @staticmethod
    def _exit(manager: Any, *exc_info: Any) -> None:
        try:
            manager.__exit__(*exc_info)
        except Exception:
            log.warning("trace_span_end_failed", exc_info=True)


NOOP = Tracer()


def build_tracer(settings: Settings, **client_kwargs: Any) -> Tracer:
    """The Langfuse tracer when tracing is on and configured, else the no-op tracer.
    ``client_kwargs`` reach the Langfuse client (tests pass an in-memory span exporter)."""
    if not settings.TRACING_ENABLED:
        return NOOP
    public = settings.LANGFUSE_PUBLIC_KEY.get_secret_value()
    secret = settings.LANGFUSE_SECRET_KEY.get_secret_value()
    if not public or not secret or public.startswith("__") or secret.startswith("__"):
        log.warning("tracing_enabled_without_keys")
        return NOOP
    try:
        from langfuse import Langfuse

        client = Langfuse(
            public_key=public,
            secret_key=secret,
            host=settings.LANGFUSE_HOST,
            mask=mask_content if settings.LANGFUSE_MASK_CONTENT else None,
            environment=settings.APP_ENV,
            **client_kwargs,
        )
    except Exception:
        log.warning("tracing_unavailable", exc_info=True)
        return NOOP
    return LangfuseTracer(client, mask=settings.LANGFUSE_MASK_CONTENT)

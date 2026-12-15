"""Quota- and breaker-aware LLM client: alias -> profile chain -> gateway (spec §15.3).

For each profile in the alias chain: skip it if its breaker is open or its daily quota is gone;
wait for a per-minute limit only if the wait is <= MAX_WAIT_S (60 s); call the gateway's
OpenAI-compatible ``/chat/completions`` with a strict JSON schema; on a short 429 wait and retry
(at most twice), on a long 429 / 5xx / timeout record it on the breaker and
try the next profile; on an invalid reply make ONE repair call, then move on. Any other 4xx (bad
key, bad request) is a configuration error and is raised at once — falling back would hide it.
"""

import asyncio
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

import httpx
from pydantic import BaseModel

from app.llm.aliases import AliasOverride, LlmConfig, ModelProfile, resolve_alias
from app.llm.breaker import CircuitBreaker
from app.llm.quota import MAX_WAIT_S, QuotaManager, parse_duration_s
from app.llm.structured import (
    StructuredOutputError,
    parse_structured,
    schema_name,
    strict_json_schema,
)
from app.llm.usage import LlmCallRecord, current_execution_id, estimate_cost_usd, provider_of
from app.observability import metrics
from app.observability.tracing import NOOP, Tracer

Messages = list[dict[str, str]]
HOSTED_CONCURRENCY = 2
RATE_LIMIT_RETRIES = 2
"""Waits on a short 429 (reset within `MAX_WAIT_S`) before this call moves to the next model."""
MIN_RATE_LIMIT_WAIT_S = 1.0
LOCAL_CONCURRENCY = 1


class NodeError(Exception):
    """Every profile in the chain failed; the node fails (the run may retry it later)."""

    def __init__(self, alias: str, attempts: list[tuple[str, str]]) -> None:
        super().__init__(f"alias {alias!r}: all models failed: {attempts}")
        self.alias = alias
        self.attempts = attempts


GENERATION_FAILURE_CODES = frozenset({"json_validate_failed"})


def _is_generation_failure(response: httpx.Response) -> bool:
    try:
        error = response.json().get("error") or {}
    except ValueError:
        return False
    return isinstance(error, dict) and error.get("code") in GENERATION_FAILURE_CODES


class GatewayRequestError(Exception):
    """Non-retryable gateway answer (e.g. 401/400): a configuration or request bug."""


class RepackNeeded(Exception):
    """The prompt does not fit this profile's context; the caller must split the batch (P4)."""

    def __init__(self, profile: str, est_tokens: int, limit: int) -> None:
        super().__init__(f"{profile}: ~{est_tokens} tokens > {limit}")
        self.profile, self.est_tokens, self.limit = profile, est_tokens, limit


@dataclass(frozen=True)
class CallContext:
    node: str
    run_id: str | None = None
    trace_id: str | None = None
    prompt_name: str | None = None
    prompt_version: str | None = None


@dataclass(frozen=True)
class LlmResult[T: BaseModel]:
    output: T
    profile: str
    model: str
    fallback_used: bool
    input_tokens: int
    output_tokens: int
    latency_ms: int
    attempt: int
    skipped: list[tuple[str, str]] = field(default_factory=list)


@dataclass
class _CallInfo:
    alias: str
    ctx: CallContext
    fallback_used: bool
    generation: Any = None  # the open tracing generation of the current attempt, if any


FallbackHook = Callable[[CallContext, str, str], Awaitable[None]]
Recorder = Callable[[LlmCallRecord], Awaitable[None]]


def estimate_tokens(messages: Messages) -> int:
    """Conservative pre-call estimate (~4 chars per token + per-message overhead)."""
    return sum(len(m.get("content", "")) // 4 + 4 for m in messages)


class LlmClient:
    def __init__(
        self,
        config: LlmConfig,
        quota: QuotaManager,
        breaker: CircuitBreaker,
        http: httpx.AsyncClient,
        api_key: str,
        *,
        overrides: dict[str, AliasOverride] | None = None,
        on_fallback: FallbackHook | None = None,
        recorder: Recorder | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        override_source: Callable[[], Awaitable[dict[str, AliasOverride]]] | None = None,
        tracer: Tracer = NOOP,
    ) -> None:
        self.config, self.quota, self.breaker, self.http = config, quota, breaker, http
        self.api_key = api_key
        self.overrides = overrides or {}
        self.override_source = override_source  # admin overrides, read before each call
        self.tracer = tracer
        self.on_fallback = on_fallback
        self.recorder = recorder
        self.sleep = sleep
        self._slots: dict[str, asyncio.Semaphore] = {}

    def _slot(self, profile: ModelProfile) -> asyncio.Semaphore:
        """Per-process concurrency cap per model: 2 for hosted (free-tier RPM), 1 for local CPU."""
        if profile.name not in self._slots:
            self._slots[profile.name] = asyncio.Semaphore(
                LOCAL_CONCURRENCY if profile.local else HOSTED_CONCURRENCY
            )
        return self._slots[profile.name]

    async def complete[T: BaseModel](
        self, alias: str, messages: Messages, schema: type[T], *, ctx: CallContext
    ) -> LlmResult[T]:
        overrides = await self.override_source() if self.override_source else self.overrides
        resolved = resolve_alias(self.config, alias, overrides)
        skipped: list[tuple[str, str]] = []
        for index, profile in enumerate(resolved.chain):
            name = profile.name
            if not await self.breaker.allow(name):
                skipped.append((name, "breaker_open"))
                continue
            est = estimate_tokens(messages) + int(resolved.params.get("max_tokens", 0))
            if profile.max_context_tokens and est > profile.max_context_tokens:
                raise RepackNeeded(name, est, profile.max_context_tokens)
            decision = await self.quota.check(name, est)
            if decision.kind == "exhausted":
                await self.breaker.open_until(name, decision.reset_at or time.time() + 3600)
                skipped.append((name, f"quota_{decision.reason}"))
                continue
            if decision.kind == "wait":
                if not decision.should_wait:
                    skipped.append((name, f"quota_wait_{decision.reason}"))
                    continue
                await self.sleep(decision.wait_s)
            async with self._slot(profile):
                result = await self._try_profile(
                    profile,
                    resolved.params,
                    resolved.timeout_for(profile),
                    messages,
                    schema,
                    _CallInfo(alias, ctx, fallback_used=index > 0),
                )
            if isinstance(result, str):
                skipped.append((name, result))
                continue
            output, in_tok, out_tok, latency_ms, attempt = result
            await self.quota.record(name, in_tok, out_tok)
            await self.breaker.record_success(name)
            fallback_used = index > 0
            if fallback_used:
                metrics.LLM_FALLBACK_TOTAL.labels(alias).inc()
            if fallback_used and self.on_fallback is not None:
                await self.on_fallback(ctx, resolved.chain[0].name, name)
            return LlmResult(
                output,
                name,
                profile.id,
                fallback_used,
                in_tok,
                out_tok,
                latency_ms,
                attempt,
                skipped,
            )
        raise NodeError(alias, skipped)

    async def _try_profile[T: BaseModel](
        self,
        profile: ModelProfile,
        params: dict[str, Any],
        timeout_s: float,
        messages: Messages,
        schema: type[T],
        info: "_CallInfo",
    ) -> tuple[T, int, int, int, int] | str:
        """The parsed result, or a short reason string when this profile should be skipped."""
        convo = list(messages)
        in_total = out_total = 0
        started = time.monotonic()
        attempt = rate_waits = 0
        while attempt < 2:  # the second attempt is the single repair call
            attempt += 1
            call_started = time.monotonic()
            info.generation = self.tracer.generation_start(
                info.alias,
                profile.id,
                provider=provider_of(profile.id),
                attempt=attempt,
                prompt_name=info.ctx.prompt_name,
                prompt_version=info.ctx.prompt_version,
                messages=convo,
            )
            try:
                response = await self.http.post(
                    "/chat/completions",
                    json=self._body(profile, params, convo, schema),
                    headers={"Authorization": f"Bearer {self.api_key}"},
                    timeout=timeout_s,
                )
            except httpx.TimeoutException:
                await self.breaker.record_failure(profile.name)
                await self._record(profile, info, "timeout", attempt, call_started)
                return "timeout"
            except httpx.TransportError:
                await self.breaker.record_failure(profile.name)
                await self._record(profile, info, "transport_error", attempt, call_started)
                return "transport_error"
            status = response.status_code
            await self.quota.apply_headers(profile.name, response.headers)
            if status == 429:
                reset_s = _retry_after(response)
                await self._record(profile, info, "rate_limited", attempt, call_started, response)
                if rate_waits < RATE_LIMIT_RETRIES and reset_s <= MAX_WAIT_S:
                    # A per-minute token limit refills within seconds (parallel branches hit it
                    # together): waiting beats falling back to a model that may be worse or out
                    # of quota. The wait does not count as an attempt.
                    rate_waits += 1
                    attempt -= 1
                    await self.sleep(max(reset_s, MIN_RATE_LIMIT_WAIT_S))
                    continue
                await self.breaker.record_rate_limited(profile.name, reset_s)
                return "rate_limited"
            if status == 400 and _is_generation_failure(response):
                # The provider's own JSON check rejected what the model wrote (Groq:
                # json_validate_failed), e.g. output cut off at max_tokens: a bad *output*, not a
                # bad request. One repair call, then the next model, as for invalid JSON.
                await self._record(profile, info, "invalid_output", attempt, call_started, response)
                convo = [
                    *messages,
                    {
                        "role": "user",
                        "content": "Your previous reply was not valid JSON for the required "
                        "schema. Reply again with only valid JSON, keeping it concise.",
                    },
                ]
                continue
            if status >= 400:
                await self._record(profile, info, f"http_{status}", attempt, call_started, response)
                if status < 500:
                    raise GatewayRequestError(
                        f"gateway returned {status} for {profile.name}: {response.text[:300]}"
                    )
                await self.breaker.record_failure(profile.name)
                return f"http_{status}"
            data = response.json()
            usage = data.get("usage") or {}
            in_tok = int(usage.get("prompt_tokens", 0))
            out_tok = int(usage.get("completion_tokens", 0))
            in_total += in_tok
            out_total += out_tok
            content = data["choices"][0]["message"].get("content") or ""
            try:
                output = parse_structured(schema, content)
            except StructuredOutputError as exc:
                await self._record(
                    profile,
                    info,
                    "invalid_output",
                    attempt,
                    call_started,
                    response,
                    in_tok,
                    out_tok,
                )
                convo = [
                    *messages,
                    {"role": "assistant", "content": content},
                    {
                        "role": "user",
                        "content": "Your previous reply did not match the required JSON schema: "
                        + "; ".join(exc.errors[:10])
                        + ". Reply again with only valid JSON.",
                    },
                ]
                continue
            await self._record(
                profile, info, "ok", attempt, call_started, response, in_tok, out_tok
            )
            latency_ms = int((time.monotonic() - started) * 1000)
            return output, in_total, out_total, latency_ms, attempt
        return "invalid_output"

    async def _record(
        self,
        profile: ModelProfile,
        info: "_CallInfo",
        status: str,
        attempt: int,
        started: float,
        response: httpx.Response | None = None,
        input_tokens: int = 0,
        output_tokens: int = 0,
    ) -> None:
        provider, latency_s = provider_of(profile.id), time.monotonic() - started
        cost = estimate_cost_usd(profile, input_tokens, output_tokens)
        self.tracer.generation_end(
            info.generation,
            status=status,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cost_usd=float(cost),
        )
        info.generation = None
        metrics.LLM_CALLS_TOTAL.labels(info.alias, provider, status).inc()
        metrics.LLM_LATENCY_SECONDS.labels(info.alias, profile.id, provider).observe(latency_s)
        if input_tokens or output_tokens:
            metrics.LLM_TOKENS_TOTAL.labels(info.alias, profile.id, "input").inc(input_tokens)
            metrics.LLM_TOKENS_TOTAL.labels(info.alias, profile.id, "output").inc(output_tokens)
        if self.recorder is None:
            return
        await self.recorder(
            LlmCallRecord(
                node=info.ctx.node,
                alias=info.alias,
                provider=provider_of(profile.id),
                model=profile.id,
                status=status,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                latency_ms=int((time.monotonic() - started) * 1000),
                http_status=response.status_code if response is not None else None,
                fallback_used=info.fallback_used,
                attempt=attempt,
                est_cost_usd=cost,
                run_id=info.ctx.run_id,
                prompt_name=info.ctx.prompt_name,
                prompt_version=info.ctx.prompt_version,
                gateway_request_id=(
                    response.headers.get("x-bifrost-request-id") if response is not None else None
                ),
                agent_execution_id=current_execution_id.get(),
            )
        )

    @staticmethod
    def _body(
        profile: ModelProfile, params: dict[str, Any], messages: Messages, schema: type[BaseModel]
    ) -> dict[str, Any]:
        return {
            "model": profile.id,
            "messages": messages,
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": schema_name(schema).replace(".", "_"),
                    "schema": strict_json_schema(schema),
                    "strict": True,
                },
            },
            **profile.adapt_params(params),
        }


def _retry_after(response: httpx.Response) -> float:
    """Seconds until this provider will accept a request again.

    ``retry-after`` is authoritative when present (Groq sends it on 429). Otherwise the reset of
    the bucket that is actually empty is used: ``x-ratelimit-reset-requests`` is when the *daily*
    request budget fully refills, so it applies only when no requests remain; a per-minute token
    limit resets within seconds (``x-ratelimit-reset-tokens``).
    """
    headers = response.headers
    if "retry-after" in headers and (wait := parse_duration_s(headers["retry-after"])) is not None:
        return wait
    resets: list[float] = []
    for kind in ("requests", "tokens"):
        reset = headers.get(f"x-ratelimit-reset-{kind}")
        if reset is None or (seconds := parse_duration_s(reset)) is None:
            continue
        if headers.get(f"x-ratelimit-remaining-{kind}") == "0" or kind == "tokens":
            resets.append(seconds)
    return max(resets, default=0.0)

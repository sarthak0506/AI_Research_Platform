"""Quota- and breaker-aware LLM client: alias -> profile chain -> gateway (spec §15.3).

For each profile in the alias chain: skip it if its breaker is open or its daily quota is gone;
wait for a per-minute limit only if the wait is <= 20 s; call the gateway's OpenAI-compatible
``/chat/completions`` with a strict JSON schema; on 429 / 5xx / timeout record it on the breaker and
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
from app.llm.quota import QuotaManager
from app.llm.structured import (
    StructuredOutputError,
    parse_structured,
    schema_name,
    strict_json_schema,
)

Messages = list[dict[str, str]]


class NodeError(Exception):
    """Every profile in the chain failed; the node fails (the run may retry it later)."""

    def __init__(self, alias: str, attempts: list[tuple[str, str]]) -> None:
        super().__init__(f"alias {alias!r}: all models failed: {attempts}")
        self.alias = alias
        self.attempts = attempts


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


FallbackHook = Callable[[CallContext, str, str], Awaitable[None]]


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
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self.config, self.quota, self.breaker, self.http = config, quota, breaker, http
        self.api_key = api_key
        self.overrides = overrides or {}
        self.on_fallback = on_fallback
        self.sleep = sleep

    async def complete[T: BaseModel](
        self, alias: str, messages: Messages, schema: type[T], *, ctx: CallContext
    ) -> LlmResult[T]:
        resolved = resolve_alias(self.config, alias, self.overrides)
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
            result = await self._try_profile(
                profile, resolved.params, resolved.timeout_for(profile), messages, schema
            )
            if isinstance(result, str):
                skipped.append((name, result))
                continue
            output, in_tok, out_tok, latency_ms, attempt = result
            await self.quota.record(name, in_tok, out_tok)
            await self.breaker.record_success(name)
            fallback_used = index > 0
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
    ) -> tuple[T, int, int, int, int] | str:
        """The parsed result, or a short reason string when this profile should be skipped."""
        convo = list(messages)
        in_total = out_total = 0
        started = time.monotonic()
        for attempt in (1, 2):  # the second attempt is the single repair call
            try:
                response = await self.http.post(
                    "/chat/completions",
                    json=self._body(profile, params, convo, schema),
                    headers={"Authorization": f"Bearer {self.api_key}"},
                    timeout=timeout_s,
                )
            except httpx.TimeoutException:
                await self.breaker.record_failure(profile.name)
                return "timeout"
            except httpx.TransportError:
                await self.breaker.record_failure(profile.name)
                return "transport_error"
            if response.status_code == 429:
                await self.breaker.record_rate_limited(profile.name, _retry_after(response))
                return "rate_limited"
            if response.status_code >= 500:
                await self.breaker.record_failure(profile.name)
                return f"http_{response.status_code}"
            if response.status_code >= 400:
                raise GatewayRequestError(
                    f"gateway returned {response.status_code} for "
                    f"{profile.name}: {response.text[:300]}"
                )
            data = response.json()
            usage = data.get("usage") or {}
            in_total += int(usage.get("prompt_tokens", 0))
            out_total += int(usage.get("completion_tokens", 0))
            content = data["choices"][0]["message"].get("content") or ""
            try:
                output = parse_structured(schema, content)
            except StructuredOutputError as exc:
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
            latency_ms = int((time.monotonic() - started) * 1000)
            return output, in_total, out_total, latency_ms, attempt
        return "invalid_output"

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
            **params,
        }


def _retry_after(response: httpx.Response) -> float:
    for header in ("retry-after", "x-ratelimit-reset-requests", "x-ratelimit-reset-tokens"):
        value = response.headers.get(header)
        if value:
            try:
                return float(value.rstrip("s"))
            except ValueError:
                continue
    return 0.0

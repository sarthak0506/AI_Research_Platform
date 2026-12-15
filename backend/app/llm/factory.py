"""Builds the production LlmClient from settings; model IDs and quotas come from the environment."""

import os
from collections.abc import Awaitable, Callable, Mapping
from pathlib import Path
from typing import Any

import httpx

from app.core.settings import Settings
from app.llm.aliases import AliasOverride, load_llm_config
from app.llm.breaker import CircuitBreaker
from app.llm.client import FallbackHook, LlmClient, Recorder
from app.llm.quota import QuotaManager
from app.observability.tracing import NOOP, Tracer


def build_llm_client(
    settings: Settings,
    valkey: Any,
    http: httpx.AsyncClient,
    *,
    recorder: Recorder | None = None,
    on_fallback: FallbackHook | None = None,
    overrides: dict[str, AliasOverride] | None = None,
    env: Mapping[str, str] | None = None,
    override_source: Callable[[], Awaitable[dict[str, AliasOverride]]] | None = None,
    tracer: Tracer = NOOP,
) -> LlmClient:
    config = load_llm_config(Path(settings.LLM_CONFIG_PATH), os.environ if env is None else env)
    return LlmClient(
        config,
        QuotaManager(valkey, config),
        CircuitBreaker(valkey),
        http,
        settings.GATEWAY_API_KEY.get_secret_value(),
        recorder=recorder,
        on_fallback=on_fallback,
        overrides=overrides,
        override_source=override_source,
        tracer=tracer,
    )

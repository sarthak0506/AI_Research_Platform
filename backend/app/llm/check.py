"""Live end-to-end check of the LLM layer: one real planner call through the gateway.

Run inside the stack (spends a little free-tier quota, ~1-3k tokens):

    make llm-check                      # default topic
    make llm-check TOPIC="..."          # your own topic

Prints which model served the call, tokens, latency, estimated cost and the parsed plan as JSON.
Exit code 0 on success, 1 when every model in the chain failed.
"""

import asyncio
import json
import sys

import httpx
from valkey.asyncio import Valkey

from app.core.settings import get_settings
from app.db.session import make_engine, make_session_factory
from app.llm.client import CallContext, GatewayRequestError, NodeError
from app.llm.factory import build_llm_client
from app.llm.usage import UsageRecorder
from app.prompts.registry import PromptRegistry
from app.schemas.plan import ResearchPlan

DEFAULT_TOPIC = "How has electric two-wheeler adoption in India changed since 2020?"


async def run(topic: str) -> int:
    settings = get_settings()
    settings.require("GATEWAY_API_KEY", "VALKEY_PASSWORD", "POSTGRES_APP_PASSWORD")
    valkey = Valkey(
        host=settings.VALKEY_HOST,
        port=settings.VALKEY_PORT,
        db=settings.VALKEY_DB_APP,
        password=settings.VALKEY_PASSWORD.get_secret_value(),
        decode_responses=True,
    )
    engine = make_engine(settings)
    registry = PromptRegistry()
    prompt = registry.render(
        "planner.plan",
        {
            "topic": topic,
            "mode_limits": {"max_sub_questions": 3, "max_queries_per_sub_question": 2},
            "memory_hints": [],
            "gap_issues": [],
        },
    )
    try:
        async with httpx.AsyncClient(base_url=settings.GATEWAY_BASE_URL) as http:
            client = build_llm_client(
                settings, valkey, http, recorder=UsageRecorder(make_session_factory(engine))
            )
            ctx = CallContext(
                node="llm_check", prompt_name=prompt.name, prompt_version=prompt.version
            )
            try:
                result = await client.complete("planner", prompt.messages, ResearchPlan, ctx=ctx)
            except NodeError as exc:
                print(json.dumps({"ok": False, "attempts": exc.attempts}, indent=2))
                return 1
            except GatewayRequestError as exc:
                print(json.dumps({"ok": False, "gateway_error": str(exc)}, indent=2))
                return 1
        print(
            json.dumps(
                {
                    "ok": True,
                    "served_by": {
                        "profile": result.profile,
                        "model": result.model,
                        "fallback_used": result.fallback_used,
                        "skipped": result.skipped,
                    },
                    "tokens": {"input": result.input_tokens, "output": result.output_tokens},
                    "latency_ms": result.latency_ms,
                    "attempt": result.attempt,
                    "plan": result.output.model_dump(),
                },
                indent=2,
            )
        )
        return 0
    finally:
        await valkey.aclose()
        await engine.dispose()


if __name__ == "__main__":
    sys.exit(asyncio.run(run(" ".join(sys.argv[1:]) or DEFAULT_TOPIC)))

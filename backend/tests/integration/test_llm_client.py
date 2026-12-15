"""LlmClient routing against real Valkey (quota, breaker) and an in-process fake gateway."""

import asyncio
import json
from collections.abc import Callable

import httpx
import pytest
from app.llm.aliases import AliasConfig, LlmConfig, ModelProfile
from app.llm.breaker import CircuitBreaker
from app.llm.client import CallContext, GatewayRequestError, LlmClient, NodeError
from app.llm.quota import QuotaManager
from app.llm.usage import LlmCallRecord, current_execution_id
from app.schemas.plan import ResearchPlan
from valkey.asyncio import Valkey

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

PLAN = {
    "intent": "compare EV adoption",
    "scope": {"geography": "India", "timeframe": None, "audience": None},
    "sub_questions": [
        {"id": "sq1", "q": "What are EV sales trends?", "queries": ["India EV sales"]}
    ],
    "source_needs": [],
}
CTX = CallContext(node="plan", run_id="run-1")
MESSAGES = [{"role": "user", "content": "Plan research on EV adoption in India."}]
Reply = Callable[[dict[str, object]], httpx.Response]


def ok(content: str, prompt_tokens: int = 50, completion_tokens: int = 40) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "choices": [{"message": {"role": "assistant", "content": content}}],
            "usage": {"prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens},
        },
    )


class Gateway:
    """Fake OpenAI-compatible gateway: replies per model ID from a script of responses."""

    def __init__(self, script: dict[str, list[httpx.Response]]) -> None:
        self.script = script
        self.calls: list[dict[str, object]] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        body["_auth"] = request.headers.get("authorization")
        self.calls.append(body)
        replies = self.script[str(body["model"])]
        return replies.pop(0) if len(replies) > 1 else replies[0]


def _client(
    valkey: Valkey,
    prefix: str,
    gateway: Gateway,
    fallbacks: list[tuple[str, str, str]],
    records: list[LlmCallRecord] | None = None,
) -> LlmClient:
    config = LlmConfig(
        version=3,
        defaults={"temperature": 0.2, "timeout_s": 60},
        models={
            f"{prefix}large": ModelProfile(
                name=f"{prefix}large", id="groq/large", quota={"rpm": 10, "rpd": 100}
            ),
            f"{prefix}fb": ModelProfile(name=f"{prefix}fb", id="gemini/gemma", timeout_s=120),
        },
        aliases={
            "planner": AliasConfig(
                name="planner",
                primary=f"{prefix}large",
                fallbacks=[f"{prefix}fb"],
                params={"max_tokens": 500},
            )
        },
    )

    async def record(ctx: CallContext, primary: str, served: str) -> None:
        fallbacks.append((ctx.node, primary, served))

    async def add_record(call: LlmCallRecord) -> None:
        if records is not None:
            records.append(call)

    http = httpx.AsyncClient(transport=httpx.MockTransport(gateway), base_url="http://gateway/v1")
    return LlmClient(
        config,
        QuotaManager(valkey, config),
        CircuitBreaker(valkey),
        http,
        "sk-bf-test",
        on_fallback=record,
        recorder=add_record,
    )


async def test_primary_success_records_usage(valkey: Valkey, unique: str) -> None:
    gw = Gateway({"groq/large": [ok(json.dumps(PLAN))]})
    client = _client(valkey, unique, gw, fallbacks := [])
    result = await client.complete("planner", MESSAGES, ResearchPlan, ctx=CTX)
    assert (result.profile, result.model, result.fallback_used) == (
        f"{unique}large",
        "groq/large",
        False,
    )
    assert (result.input_tokens, result.output_tokens, result.attempt) == (50, 40, 1)
    assert result.output.sub_questions[0].queries == ["India EV sales"]
    assert fallbacks == []
    sent = gw.calls[0]
    assert sent["_auth"] == "Bearer sk-bf-test"
    assert (sent["temperature"], sent["max_tokens"]) == (0.2, 500)
    rf = sent["response_format"]
    assert isinstance(rf, dict)
    assert rf["json_schema"]["strict"] is True
    assert rf["json_schema"]["schema"]["additionalProperties"] is False
    day = await valkey.keys(f"quota:model:{unique}large:2*")
    assert [await valkey.hget(k, "tok") for k in day] == ["90"]


async def test_5xx_falls_back_and_emits_event(valkey: Valkey, unique: str) -> None:
    gw = Gateway({"groq/large": [httpx.Response(503)], "gemini/gemma": [ok(json.dumps(PLAN))]})
    client = _client(valkey, unique, gw, fallbacks := [])
    result = await client.complete("planner", MESSAGES, ResearchPlan, ctx=CTX)
    assert (result.profile, result.fallback_used) == (f"{unique}fb", True)
    assert result.skipped == [(f"{unique}large", "http_503")]
    assert fallbacks == [("plan", f"{unique}large", f"{unique}fb")]
    assert (await client.breaker.state(f"{unique}large")).failures == 1


async def test_long_429_opens_breaker_and_next_call_skips_primary(
    valkey: Valkey, unique: str
) -> None:
    gw = Gateway(
        {
            "groq/large": [httpx.Response(429, headers={"retry-after": "120"})],
            "gemini/gemma": [ok(json.dumps(PLAN))],
        }
    )
    client = _client(valkey, unique, gw, [])
    await client.complete("planner", MESSAGES, ResearchPlan, ctx=CTX)
    second = await client.complete("planner", MESSAGES, ResearchPlan, ctx=CTX)
    assert second.skipped == [(f"{unique}large", "breaker_open")]
    assert [c["model"] for c in gw.calls] == ["groq/large", "gemini/gemma", "gemini/gemma"]


async def test_invalid_output_gets_one_repair_call(valkey: Valkey, unique: str) -> None:
    gw = Gateway({"groq/large": [ok('{"intent": "x"}'), ok(json.dumps(PLAN))]})
    client = _client(valkey, unique, gw, [])
    result = await client.complete("planner", MESSAGES, ResearchPlan, ctx=CTX)
    assert (result.attempt, result.input_tokens) == (2, 100)
    repair = gw.calls[1]["messages"]
    assert isinstance(repair, list)
    assert "did not match the required JSON schema" in repair[-1]["content"]


async def test_twice_invalid_moves_on_then_node_error(valkey: Valkey, unique: str) -> None:
    gw = Gateway({"groq/large": [ok("nope")], "gemini/gemma": [ok("still nope")]})
    client = _client(valkey, unique, gw, [])
    with pytest.raises(NodeError) as err:
        await client.complete("planner", MESSAGES, ResearchPlan, ctx=CTX)
    assert err.value.attempts == [
        (f"{unique}large", "invalid_output"),
        (f"{unique}fb", "invalid_output"),
    ]
    assert len(gw.calls) == 4


async def test_auth_error_is_raised_not_hidden_by_fallback(valkey: Valkey, unique: str) -> None:
    gw = Gateway(
        {
            "groq/large": [httpx.Response(401, json={"error": "virtual_key_required"})],
            "gemini/gemma": [ok(json.dumps(PLAN))],
        }
    )
    client = _client(valkey, unique, gw, [])
    with pytest.raises(GatewayRequestError, match="401"):
        await client.complete("planner", MESSAGES, ResearchPlan, ctx=CTX)
    assert len(gw.calls) == 1


async def test_every_attempt_is_recorded_with_cost(valkey: Valkey, unique: str) -> None:
    gw = Gateway(
        {
            "groq/large": [httpx.Response(503)],
            "gemini/gemma": [ok("nope"), ok(json.dumps(PLAN), 1000, 200)],
        }
    )
    records: list[LlmCallRecord] = []
    client = _client(valkey, unique, gw, [], records)
    ctx = CallContext(node="plan", run_id="r1", prompt_name="planner.plan", prompt_version="v1")
    await client.complete("planner", MESSAGES, ResearchPlan, ctx=ctx)
    assert [(r.model, r.status, r.http_status, r.attempt, r.fallback_used) for r in records] == [
        ("groq/large", "http_503", 503, 1, False),
        ("gemini/gemma", "invalid_output", 200, 1, True),
        ("gemini/gemma", "ok", 200, 2, True),
    ]
    assert {(r.provider, r.prompt_version, r.run_id) for r in records[1:]} == {
        ("gemini", "v1", "r1")
    }
    assert records[-1].est_cost_usd == 0  # fallback 2 is priced at 0


async def test_concurrency_capped_per_model(valkey: Valkey, unique: str) -> None:
    import asyncio

    active = peak = 0

    async def slow_gateway(request: httpx.Request) -> httpx.Response:
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0.1)
        active -= 1
        return ok(json.dumps(PLAN))

    client = _client(valkey, unique, Gateway({}), [])
    client.http = httpx.AsyncClient(
        transport=httpx.MockTransport(slow_gateway), base_url="http://gateway/v1"
    )
    await asyncio.gather(
        *[client.complete("planner", MESSAGES, ResearchPlan, ctx=CTX) for _ in range(5)]
    )
    assert peak == 2  # hosted profile: at most 2 calls in flight per process


async def test_parallel_calls_never_exceed_slot_2(valkey: Valkey, unique: str) -> None:
    """The writer runs section calls concurrently; the client's per-model slot caps them at 2."""
    in_flight = peak = 0

    class SlowGateway(Gateway):
        async def __call__(self, request: httpx.Request) -> httpx.Response:  # type: ignore[override]
            nonlocal in_flight, peak
            in_flight += 1
            peak = max(peak, in_flight)
            await asyncio.sleep(0.05)
            in_flight -= 1
            return ok(json.dumps(PLAN))

    client = _client(valkey, unique, SlowGateway({}), [])
    results = await asyncio.gather(
        *(client.complete("planner", MESSAGES, ResearchPlan, ctx=CTX) for _ in range(5))
    )
    assert len(results) == 5
    assert peak == 2


async def test_calls_attributed_to_the_current_node_execution(valkey: Valkey, unique: str) -> None:
    records: list[LlmCallRecord] = []
    client = _client(valkey, unique, Gateway({"groq/large": [ok(json.dumps(PLAN))]}), [], records)

    async def branch(execution_id: str) -> None:
        current_execution_id.set(execution_id)
        await client.complete("planner", MESSAGES, ResearchPlan, ctx=CTX)

    await asyncio.gather(branch("exec-a"), branch("exec-b"))
    assert sorted(r.agent_execution_id or "" for r in records) == ["exec-a", "exec-b"]

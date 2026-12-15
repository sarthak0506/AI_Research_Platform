"""Langfuse tracing with the real SDK and an in-memory OpenTelemetry exporter (no server):
one trace per run, a span per node, generations with usage under their node, and no prompt text
when masking is on."""

import json
import uuid
from typing import Any

import pytest
from app.core.settings import Settings
from app.observability.tracing import (
    MASKED,
    NOOP,
    LangfuseTracer,
    Tracer,
    build_tracer,
    langfuse_trace_id,
    langfuse_trace_url,
    mask_content,
)
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from pydantic import SecretStr

PROMPT = "Summarise the confidential draft about Larkfield gardens"


def _tracer(mask: bool = True, enabled: bool = True) -> tuple[Tracer, InMemorySpanExporter]:
    exporter = InMemorySpanExporter()
    settings = Settings(
        TRACING_ENABLED=enabled,
        LANGFUSE_PUBLIC_KEY=SecretStr(f"pk-lf-unit-{uuid.uuid4().hex}"),
        LANGFUSE_SECRET_KEY=SecretStr("sk-lf-unit-test"),  # pragma: allowlist secret
        LANGFUSE_HOST="http://127.0.0.1:9",
        LANGFUSE_MASK_CONTENT=mask,
    )
    tracer = build_tracer(settings, span_exporter=exporter, tracer_provider=TracerProvider())
    return tracer, exporter


def _spans(tracer: Tracer, exporter: InMemorySpanExporter) -> list[ReadableSpan]:
    tracer.flush()
    return list(exporter.get_finished_spans())


def _attrs(span: ReadableSpan) -> dict[str, Any]:
    return dict(span.attributes or {})


def test_tracing_disabled_is_noop() -> None:
    tracer, exporter = _tracer(enabled=False)
    assert tracer is NOOP
    assert not tracer.enabled
    with tracer.node_span("run", "plan_research"):
        handle = tracer.generation_start("planner", "groq/x", provider="groq", attempt=1)
        tracer.generation_end(handle, status="ok", input_tokens=1, output_tokens=1)
    tracer.score("run", "overall", 80)
    assert _spans(tracer, exporter) == []


def test_enabled_without_keys_falls_back_to_noop() -> None:
    settings = Settings(TRACING_ENABLED=True, LANGFUSE_PUBLIC_KEY=SecretStr("__FROM_LANGFUSE_UI__"))
    assert build_tracer(settings) is NOOP


def test_one_trace_per_run_with_node_spans() -> None:
    tracer, exporter = _tracer()
    assert isinstance(tracer, LangfuseTracer)
    run_id = str(uuid.uuid4())
    for node in ("plan_research", "search_subquestion", "write_report"):
        with tracer.node_span(run_id, node, "sq1" if node == "search_subquestion" else None):
            handle = tracer.generation_start(
                "planner", "groq/model-a", provider="groq", attempt=1, messages=[]
            )
            tracer.generation_end(handle, status="ok", input_tokens=120, output_tokens=30)
    other = str(uuid.uuid4())
    with tracer.node_span(other, "plan_research"):
        pass
    spans = _spans(tracer, exporter)
    mine = [s for s in spans if s.context.trace_id == int(langfuse_trace_id(run_id), 16)]
    nodes = [s for s in mine if s.name != "planner"]
    assert [s.name for s in nodes] == ["plan_research", "search_subquestion", "write_report"]
    generations = [s for s in mine if s.name == "planner"]
    assert len(generations) == 3
    node_ids = {s.context.span_id for s in nodes}
    assert {g.parent.span_id for g in generations if g.parent} == node_ids
    assert len({s.context.trace_id for s in spans}) == 2  # the other run has its own trace


def test_generation_has_usage_and_no_prompt_text_when_masked() -> None:
    tracer, exporter = _tracer(mask=True)
    with tracer.node_span(str(uuid.uuid4()), "summarize"):
        handle = tracer.generation_start(
            "extractor",
            "groq/model-b",
            provider="groq",
            attempt=2,
            prompt_name="extractor",
            prompt_version="3",
            messages=[{"role": "user", "content": PROMPT}],
        )
        tracer.generation_end(
            handle, status="ok", input_tokens=500, output_tokens=80, output=PROMPT
        )
    spans = _spans(tracer, exporter)
    generation = next(s for s in spans if s.name == "extractor")
    attrs = _attrs(generation)
    assert all(PROMPT not in str(v) for s in spans for v in _attrs(s).values())
    usage = next(v for k, v in attrs.items() if k.endswith("usage_details"))
    assert json.loads(str(usage)) == {"input": 500, "output": 80}
    assert any(str(v) == "groq/model-b" for v in attrs.values())


def test_prompt_text_sent_only_when_masking_is_off() -> None:
    tracer, exporter = _tracer(mask=False)
    with tracer.node_span(str(uuid.uuid4()), "summarize"):
        handle = tracer.generation_start(
            "extractor",
            "groq/model-b",
            provider="groq",
            attempt=1,
            messages=[{"role": "user", "content": PROMPT}],
        )
        tracer.generation_end(handle, status="ok", input_tokens=1, output_tokens=1)
    spans = _spans(tracer, exporter)
    assert any(PROMPT in str(v) for s in spans for v in _attrs(s).values())


def test_failed_attempt_and_paused_node() -> None:
    tracer, exporter = _tracer()

    class Paused(Exception):
        pass

    run_id = str(uuid.uuid4())
    with pytest.raises(Paused), tracer.node_span(run_id, "approve_plan", expected=(Paused,)):
        raise Paused

    def failing_node() -> None:
        with tracer.node_span(run_id, "write_report"):
            handle = tracer.generation_start("writer", "groq/m", provider="groq", attempt=1)
            tracer.generation_end(handle, status="timeout")
            raise RuntimeError("boom")

    with pytest.raises(RuntimeError):
        failing_node()
    spans = {s.name: s for s in _spans(tracer, exporter)}
    assert spans["approve_plan"].status.is_ok  # a pause for the user is not an error
    assert not spans["write_report"].status.is_ok
    assert any("timeout" in str(v) for v in _attrs(spans["writer"]).values())


def test_scores_go_to_the_run_trace() -> None:
    calls: list[dict[str, Any]] = []

    class Client:
        def create_score(self, **kwargs: Any) -> None:
            calls.append(kwargs)

    tracer = LangfuseTracer(Client(), mask=True)
    tracer.score("run-1", "overall", 81.5, comment="Good")
    assert calls == [
        {
            "name": "overall",
            "value": 81.5,
            "trace_id": langfuse_trace_id("run-1"),
            "data_type": "NUMERIC",
            "comment": None,
        }
    ]


def test_tracing_errors_never_reach_the_run() -> None:
    class Broken:
        def __getattr__(self, name: str) -> Any:
            raise RuntimeError("langfuse down")

    tracer = LangfuseTracer(Broken())
    with tracer.node_span("run", "plan_research"):
        handle = tracer.generation_start("planner", "m", provider="p", attempt=1)
        tracer.generation_end(handle, status="ok")
    tracer.score("run", "overall", 1)
    tracer.flush()


def test_mask_blanks_strings_keeps_numbers() -> None:
    assert mask_content(data={"a": "text", "b": [1, "x"], "c": 2.5}) == {
        "a": MASKED,
        "b": [1, MASKED],
        "c": 2.5,
    }


def test_trace_id_is_w3c_and_stable() -> None:
    tid = langfuse_trace_id("abc")
    assert tid == langfuse_trace_id("abc")
    assert len(tid) == 32
    assert int(tid, 16) > 0


def test_trace_url_uses_the_sdk_format() -> None:
    url = langfuse_trace_url("http://localhost:13001/", "researchos", "run-1")
    assert url == f"http://localhost:13001/project/researchos/traces/{langfuse_trace_id('run-1')}"

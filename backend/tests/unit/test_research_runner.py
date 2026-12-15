import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from app.agents.summarize_agent import _check
from app.llm.client import NodeError
from app.observability.tracing import NOOP
from app.schemas.research import ExtractedFinding
from app.workers.queue import Job
from app.workers.research_worker import JobOutcome
from app.workflows.config import load_modes
from app.workflows.runner import ResearchJobHandler

RUN_ID = str(uuid.uuid4())


class _Events:
    def __init__(self) -> None:
        self.items: list[tuple[str, dict[str, Any]]] = []

    async def append(self, run_id: str, kind: str, data: dict[str, Any] | None = None) -> str:
        self.items.append((kind, data or {}))
        return "1-0"

    async def expire_after_end(self, run_id: str) -> None: ...


class _Session:
    def __init__(self, run: Any) -> None:
        self.run = run

    async def __aenter__(self) -> "_Session":
        return self

    async def __aexit__(self, *exc: object) -> None: ...

    async def scalar(self, *_: object) -> Any:
        return self.run

    async def execute(self, *_: object) -> None: ...

    async def commit(self) -> None: ...


class _Graph:
    async def aget_state(self, config: Any) -> Any:
        return SimpleNamespace(next=("write_report",), values={}, interrupts=())

    async def ainvoke(self, *args: Any, **kwargs: Any) -> None:
        raise NodeError(
            "writer",
            [("large", "quota_wait"), ("fallback_1", "breaker_open"), ("fallback_2", "http_503")],
        )


def _handler(failures: list[tuple[str, str]]) -> tuple[ResearchJobHandler, _Events]:
    run = SimpleNamespace(
        id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        status="running",
        started_at=1,
        topic_masked="t",
        mode="quick",
        paused_at=None,
    )
    events = _Events()
    deps: Any = SimpleNamespace(
        sessions=lambda: _Session(run),
        events=events,
        limits=load_modes("../config/research_modes.yaml").get,
        tracer=NOOP,
    )
    handler = ResearchJobHandler(deps, _Graph(), max_deliveries=3)

    async def fail(job: Job, code: str, message: str) -> None:
        failures.append((code, message))

    handler._fail = fail  # type: ignore[method-assign]
    return handler, events


@pytest.mark.asyncio
async def test_llm_unavailable_is_retried_until_the_last_delivery() -> None:
    failures: list[tuple[str, str]] = []
    handler, events = _handler(failures)
    with pytest.raises(NodeError):  # left pending: reclaimed later, resumes at the failed node
        await handler(Job(entry_id="1-0", run_id=RUN_ID, kind="start", deliveries=1))
    assert (
        "retry_scheduled",
        {"reason": "llm_unavailable", "alias": "writer", "attempt": 1},
    ) in events.items
    assert failures == []
    # delivery 2 is the last that runs: the queue dead-letters the 3rd claim without running it,
    # so this delivery must end the run (resumable: llm_unavailable), not leave it "running"
    outcome = await handler(Job(entry_id="1-0", run_id=RUN_ID, kind="start", deliveries=2))
    assert outcome == JobOutcome.FAILED
    assert failures[0][0] == "llm_unavailable"


class _BrokenGraph(_Graph):
    async def ainvoke(self, *args: Any, **kwargs: Any) -> None:
        raise RuntimeError("bug in a node")


@pytest.mark.asyncio
async def test_unexpected_error_ends_the_run_on_the_last_delivery() -> None:
    failures: list[tuple[str, str]] = []
    handler, _ = _handler(failures)
    handler.graph = _BrokenGraph()
    with pytest.raises(RuntimeError):  # left pending: the next claim resumes from the checkpoint
        await handler(Job(entry_id="1-0", run_id=RUN_ID, kind="start", deliveries=1))
    assert failures == []
    outcome = await handler(Job(entry_id="1-0", run_id=RUN_ID, kind="start", deliveries=2))
    assert outcome == JobOutcome.FAILED
    assert failures == [("internal_error", "RuntimeError")]


def _finding(quote: str, statement: str = "A statement about the chunk text.") -> ExtractedFinding:
    return ExtractedFinding(
        chunk_ref="C1",
        statement=statement,
        kind="fact",
        quote=quote,
        numbers=[],
        entities=[],
        time_context=None,
    )


def test_over_long_quote_drops_only_that_finding() -> None:
    chunk = "word " * 400
    assert _check(_finding(chunk[:350]), chunk)[1] == "quote_too_long"
    assert _check(_finding(chunk[:200]), chunk)[1] is None
    assert _check(_finding(chunk[:200], "x" * 500), chunk)[1] == "statement_too_long"


@pytest.mark.asyncio
@pytest.mark.parametrize(("status", "failed"), [("running", True), ("completed", False)])
async def test_dead_lettered_job_ends_a_running_run(status: str, failed: bool) -> None:
    failures: list[tuple[str, str]] = []
    handler, _ = _handler(failures)
    handler.deps.sessions = lambda: _Session(status)  # scalar(select(status)) -> status
    await handler.dead_lettered(Job(entry_id="1-0", run_id=RUN_ID, kind="start", deliveries=3))
    assert [code for code, _ in failures] == (["worker_crashed"] if failed else [])

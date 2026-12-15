import asyncio

import pytest
from app.core.valkey import SOCKET_TIMEOUT_S
from app.workers import research_worker
from app.workers.queue import Job
from app.workers.research_worker import JobOutcome, Worker
from app.workflows.graph import NODES
from valkey.exceptions import TimeoutError as ValkeyTimeoutError


class FlakyQueue:
    """First claim times out (as Valkey did with a 5 s socket timeout); the second returns a job."""

    def __init__(self, stop: asyncio.Event) -> None:
        self.stop = stop
        self.claims = 0
        self.acked: list[str] = []

    async def ensure_group(self) -> None: ...

    async def reclaim_stale(self, count: int = 1, on_dead: object = None) -> list[Job]:
        return []

    async def claim_next(self, block_ms: int = 5_000) -> Job | None:
        self.claims += 1
        if self.claims == 1:
            raise ValkeyTimeoutError("Timeout reading from valkey:6379")
        if self.claims == 2:
            return Job(entry_id="1-0", run_id="r1", kind="start")
        self.stop.set()
        return None

    async def heartbeat(self, job: Job) -> None: ...

    async def ack(self, job: Job) -> None:
        self.acked.append(job.entry_id)


@pytest.mark.asyncio
async def test_worker_survives_valkey_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(research_worker, "RECONNECT_DELAY_S", 0)
    stop = asyncio.Event()
    queue = FlakyQueue(stop)

    async def handler(job: Job) -> JobOutcome:
        return JobOutcome.COMPLETED

    await asyncio.wait_for(Worker(queue, handler).run_forever(stop, block_ms=1), timeout=5)  # type: ignore[arg-type]
    assert queue.acked == ["1-0"]


def test_valkey_socket_timeout_exceeds_blocking_reads() -> None:
    from app.api.v1.research import SSE_BLOCK_MS

    assert SOCKET_TIMEOUT_S * 1000 > SSE_BLOCK_MS
    assert SOCKET_TIMEOUT_S * 1000 > 5_000  # worker claim block


def test_graph_nodes_are_the_pipeline() -> None:
    assert [n for n, _, _ in NODES] == [
        "cache_lookup",
        "plan_research",
        "approve_plan",
        "search_subquestion",
        "rank_and_select",
        "summarize",
        "synthesize",
        "write_report",
        "verify",
        "targeted_search",
        "persist",
        "evaluate",
    ]

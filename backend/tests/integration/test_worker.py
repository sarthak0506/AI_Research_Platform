import asyncio
import os
import signal
import subprocess
import sys

import pytest
from app.workers.queue import Job, JobQueue
from app.workers.research_worker import JobOutcome, Worker
from valkey.asyncio import Valkey

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


def _queue(valkey: Valkey, stream: str, consumer: str, idle_ms: int) -> JobQueue:
    return JobQueue(valkey, stream, "workers", consumer, max_deliveries=3, claim_idle_ms=idle_ms)


async def _times_delivered(valkey: Valkey, stream: str) -> int:
    rows = await valkey.xpending_range(stream, "workers", min="-", max="+", count=1)
    return int(rows[0]["times_delivered"])


@pytest.mark.parametrize("outcome", list(JobOutcome))
async def test_every_outcome_is_acked(valkey: Valkey, unique: str, outcome: JobOutcome) -> None:
    q = _queue(valkey, unique, "w1", idle_ms=60_000)
    await q.ensure_group()
    await q.enqueue("run-1", "start")

    async def handler(job: Job) -> JobOutcome:
        return outcome

    processed = await Worker(q, handler).run_once(block_ms=100)
    assert processed is not None
    assert processed.outcome is outcome
    assert await q.pending_count() == 0  # incl. awaiting_input: the reaper has nothing to take


async def test_worker_crash_job_is_reclaimed(valkey: Valkey, unique: str) -> None:
    rescuer_q = _queue(valkey, unique, "w-rescuer", idle_ms=1_000)
    await rescuer_q.ensure_group()
    await rescuer_q.enqueue("run-crash", "start")
    proc = subprocess.Popen(
        [sys.executable, "-m", "tests.integration.crash_worker", unique], env=os.environ.copy()
    )
    try:
        for _ in range(100):
            if await valkey.get(f"{unique}:started"):
                break
            await asyncio.sleep(0.1)
        else:
            pytest.fail("crash worker never started the job")
        await asyncio.sleep(
            1.5
        )  # past the idle threshold: only the heartbeat keeps the job claimed
        assert await rescuer_q.reclaim_stale() == []
        assert await _times_delivered(valkey, unique) == 1  # heartbeats are not deliveries
    finally:
        proc.send_signal(signal.SIGKILL)
        proc.wait(timeout=10)

    seen: list[int] = []

    async def complete(job: Job) -> JobOutcome:
        seen.append(job.deliveries)
        return JobOutcome.COMPLETED

    await asyncio.sleep(1.2)  # the dead worker stops heartbeating; the entry goes idle
    processed = await Worker(rescuer_q, complete, heartbeat_s=0.2).run_once(block_ms=100)
    assert processed is not None
    assert processed.outcome is JobOutcome.COMPLETED
    assert seen == [2]
    assert await rescuer_q.pending_count() == 0


async def test_handler_crashing_three_times_goes_to_dlq(valkey: Valkey, unique: str) -> None:
    q = _queue(valkey, unique, "w1", idle_ms=100)
    await q.ensure_group()
    await q.enqueue("run-bad", "start")

    told: list[str] = []

    class Exploding:
        async def __call__(self, job: Job) -> JobOutcome:
            raise RuntimeError("boom")

        async def dead_lettered(self, job: Job) -> None:  # the runner ends the run here
            told.append(job.run_id)

    worker = Worker(q, Exploding())
    first = await worker.run_once(block_ms=100)
    assert first is not None
    assert (first.outcome, first.error, first.job.deliveries) == (None, "RuntimeError", 1)
    await asyncio.sleep(0.2)
    second = await worker.run_once(block_ms=100)
    assert second is not None
    assert second.job.deliveries == 2
    await asyncio.sleep(0.2)
    assert await worker.run_once(block_ms=100) is None  # third delivery: dead-lettered, not run
    dead = await valkey.xrange(f"{unique}:dlq")
    assert [d[1]["run_id"] for d in dead] == ["run-bad"]
    assert told == ["run-bad"]  # the handler hears of it, so the run is not left "running"
    assert await q.pending_count() == 0
    assert await valkey.ttl(unique) == -1  # job streams are never expired or evicted
    assert await valkey.ttl(f"{unique}:dlq") == -1

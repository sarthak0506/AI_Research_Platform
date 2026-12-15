import asyncio

import pytest
from app.workers.queue import JobQueue
from valkey.asyncio import Valkey

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


def _queue(valkey: Valkey, stream: str, consumer: str, idle_ms: int = 100) -> JobQueue:
    return JobQueue(valkey, stream, "workers", consumer, max_deliveries=3, claim_idle_ms=idle_ms)


async def test_enqueue_claim_ack(valkey: Valkey, unique: str) -> None:
    q = _queue(valkey, unique, "w1")
    await q.ensure_group()
    await q.ensure_group()  # idempotent
    await q.enqueue("run-1", "start", {"mode": "quick"})
    job = await q.claim_next(block_ms=100)
    assert job is not None
    assert (job.run_id, job.kind, job.payload, job.deliveries) == (
        "run-1",
        "start",
        {"mode": "quick"},
        1,
    )
    assert await q.pending_count() == 1
    await q.ack(job)
    assert await q.pending_count() == 0
    assert await q.claim_next(block_ms=50) is None


async def test_crashed_worker_job_is_reclaimed(valkey: Valkey, unique: str) -> None:
    crashed, rescuer = _queue(valkey, unique, "w-crashed"), _queue(valkey, unique, "w-rescuer")
    await crashed.ensure_group()
    await crashed.enqueue("run-2", "start")
    assert await crashed.claim_next(block_ms=100) is not None  # never acked: simulated crash
    assert await rescuer.reclaim_stale() == []  # not idle long enough yet
    await asyncio.sleep(0.25)
    reclaimed = await rescuer.reclaim_stale()
    assert [(j.run_id, j.deliveries) for j in reclaimed] == [("run-2", 2)]


async def test_heartbeat_prevents_reclaim(valkey: Valkey, unique: str) -> None:
    worker, reaper = _queue(valkey, unique, "w1"), _queue(valkey, unique, "reaper")
    await worker.ensure_group()
    await worker.enqueue("run-3", "start")
    job = await worker.claim_next(block_ms=100)
    assert job is not None
    for _ in range(3):
        await asyncio.sleep(0.07)
        await worker.heartbeat(job)
    assert await reaper.reclaim_stale() == []
    pending = await valkey.xpending_range(unique, "workers", min="-", max="+", count=1)
    assert pending[0]["times_delivered"] == 1  # heartbeats must not count as deliveries


async def test_job_moves_to_dlq_when_deliveries_reach_max(valkey: Valkey, unique: str) -> None:
    q = _queue(valkey, unique, "w1")
    await q.ensure_group()
    await q.enqueue("run-4", "start")
    assert await q.claim_next(block_ms=100) is not None  # delivery 1
    await asyncio.sleep(0.25)
    assert [j.deliveries for j in await q.reclaim_stale()] == [2]  # delivery 2: retried
    await asyncio.sleep(0.25)
    assert await q.reclaim_stale() == []  # delivery 3 = max: dead-lettered, not retried
    dead = await valkey.xrange(f"{unique}:dlq")
    assert len(dead) == 1
    assert dead[0][1]["run_id"] == "run-4"
    assert dead[0][1]["deliveries"] == "3"
    assert await q.pending_count() == 0

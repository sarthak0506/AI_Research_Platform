"""Worker runtime (spec §6): take a job, run its handler with a heartbeat, ACK the outcome.

Recovery model: a job whose handler raises, or whose worker process dies, is NOT acked. Its
entry stays pending and stops heartbeating; once idle longer than ``claim_idle_ms``, the next
worker's reclaim step takes it over (delivery count + 1). At ``max_deliveries`` the queue moves
it to the dead-letter stream instead. Reclaim runs before new reads, so stale jobs never starve.

The production handler (the research graph) arrives in Phase 3; this module is handler-agnostic.
"""

import asyncio
import contextlib
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

import structlog
from valkey.exceptions import ConnectionError as ValkeyConnectionError
from valkey.exceptions import TimeoutError as ValkeyTimeoutError

from app.workers.queue import Job, JobQueue

log = structlog.get_logger(__name__)
RECONNECT_DELAY_S = 1.0


class JobOutcome(StrEnum):
    COMPLETED = "completed"
    AWAITING_INPUT = "awaiting_input"
    FAILED = "failed"
    CANCELLED = "cancelled"


class JobHandler(Protocol):
    async def __call__(self, job: Job) -> JobOutcome: ...


@dataclass(frozen=True)
class Processed:
    job: Job
    outcome: JobOutcome | None  # None: the handler raised; the entry stays pending for a retry
    error: str | None = None


class Worker:
    def __init__(self, queue: JobQueue, handler: JobHandler, heartbeat_s: float = 30.0) -> None:
        self.queue = queue
        self.handler = handler
        self.heartbeat_s = heartbeat_s

    async def next_job(self, block_ms: int) -> Job | None:
        on_dead = getattr(self.handler, "dead_lettered", None)
        reclaimed = await self.queue.reclaim_stale(count=1, on_dead=on_dead)
        if reclaimed:
            return reclaimed[0]
        return await self.queue.claim_next(block_ms=block_ms)

    async def run_once(self, block_ms: int = 5_000) -> Processed | None:
        job = await self.next_job(block_ms)
        if job is None:
            return None
        beat = asyncio.create_task(self._heartbeat(job))
        try:
            outcome = await self.handler(job)
        except Exception as exc:
            log.warning(
                "job_handler_failed",
                run_id=job.run_id,
                entry_id=job.entry_id,
                deliveries=job.deliveries,
                error=type(exc).__name__,
            )
            return Processed(job, None, type(exc).__name__)
        finally:
            beat.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await beat
        # ACK every terminal outcome AND awaiting_input: no worker waits on a human decision (§6.4).
        await self.queue.ack(job)
        log.info(
            "job_processed", run_id=job.run_id, outcome=str(outcome), deliveries=job.deliveries
        )
        return Processed(job, outcome)

    async def run_forever(self, stop: asyncio.Event, block_ms: int = 5_000) -> None:
        await self.queue.ensure_group()
        while not stop.is_set():
            try:
                await self.run_once(block_ms)
            except (ValkeyConnectionError, ValkeyTimeoutError) as exc:
                # a Valkey restart or network blip must not kill the worker; jobs stay pending
                log.warning("worker_valkey_unavailable", error=type(exc).__name__)
                await asyncio.sleep(RECONNECT_DELAY_S)

    async def _heartbeat(self, job: Job) -> None:
        while True:
            await asyncio.sleep(self.heartbeat_s)
            await self.queue.heartbeat(job)

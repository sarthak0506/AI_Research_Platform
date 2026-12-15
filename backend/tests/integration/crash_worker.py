"""Subprocess for test_worker_crash: claims one job, marks it started, blocks until SIGKILLed."""

import asyncio
import os
import sys

from app.workers.queue import Job, JobQueue
from app.workers.research_worker import JobOutcome, Worker
from valkey.asyncio import Valkey


async def main(stream: str) -> None:
    client = Valkey(
        host=os.environ.get("VALKEY_HOST", "valkey"),
        port=6379,
        password=os.environ["VALKEY_PASSWORD"],
        decode_responses=True,
    )
    queue = JobQueue(client, stream, "workers", "w-doomed", claim_idle_ms=60_000)

    async def block_forever(job: Job) -> JobOutcome:
        await client.set(f"{stream}:started", job.entry_id)
        await asyncio.Event().wait()
        return JobOutcome.COMPLETED

    await Worker(queue, block_forever, heartbeat_s=0.2).run_once(block_ms=5_000)


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1]))

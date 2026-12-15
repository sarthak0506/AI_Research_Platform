"""Durable job queue on Valkey Streams (spec §6): consumer group, heartbeat, reclaim, dead-letter.

- ``claim_next`` reads new entries for this consumer (``XREADGROUP >``).
- A running worker calls ``heartbeat`` (re-``XCLAIM`` of its own entry) so it never looks idle.
- ``reclaim_stale`` (the reaper) ``XAUTOCLAIM``s entries idle longer than ``claim_idle_ms`` from
  crashed workers. When an entry's delivery count reaches ``max_deliveries`` it is moved to
  ``<stream>:dlq`` instead of being retried.
- ``ack`` removes a finished entry from the pending list.
"""

import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.core.settings import Settings


@dataclass(frozen=True)
class Job:
    entry_id: str
    run_id: str
    kind: str
    payload: dict[str, Any] = field(default_factory=dict)
    deliveries: int = 1


class JobQueue:
    def __init__(
        self,
        client: Any,
        stream: str,
        group: str,
        consumer: str,
        max_deliveries: int = 3,
        claim_idle_ms: int = 120_000,
    ) -> None:
        self.client = client
        self.stream = stream
        self.group = group
        self.consumer = consumer
        self.dlq = f"{stream}:dlq"
        self.max_deliveries = max_deliveries
        self.claim_idle_ms = claim_idle_ms

    @classmethod
    def from_settings(cls, client: Any, settings: "Settings", consumer: str) -> "JobQueue":
        return cls(
            client,
            settings.JOB_STREAM,
            settings.JOB_CONSUMER_GROUP,
            consumer,
            max_deliveries=settings.JOB_MAX_DELIVERIES,
            claim_idle_ms=settings.JOB_CLAIM_IDLE_SECONDS * 1000,
        )

    async def ensure_group(self) -> None:
        try:
            await self.client.xgroup_create(self.stream, self.group, id="0", mkstream=True)
        except Exception as exc:
            if "BUSYGROUP" not in str(exc):
                raise

    async def enqueue(self, run_id: str, kind: str, payload: dict[str, Any] | None = None) -> str:
        fields = {"run_id": run_id, "kind": kind, "payload": json.dumps(payload or {})}
        return str(await self.client.xadd(self.stream, fields))

    async def claim_next(self, block_ms: int = 5_000) -> Job | None:
        reply = await self.client.xreadgroup(
            self.group, self.consumer, {self.stream: ">"}, count=1, block=block_ms
        )
        if not reply:
            return None
        _stream, entries = reply[0]
        entry_id, fields = entries[0]
        return self._job(entry_id, fields, deliveries=1)

    async def heartbeat(self, job: Job) -> None:
        # JUSTID: reset the idle time WITHOUT incrementing the delivery count (a plain XCLAIM would
        # count every heartbeat as a delivery and dead-letter long jobs after one crash).
        await self.client.xclaim(
            self.stream, self.group, self.consumer, 0, [job.entry_id], justid=True
        )

    async def ack(self, job: Job) -> None:
        await self.client.xack(self.stream, self.group, job.entry_id)

    async def pending_count(self) -> int:
        summary = await self.client.xpending(self.stream, self.group)
        return int(summary["pending"])

    async def reclaim_stale(
        self,
        count: int = 10,
        on_dead: Callable[[Job], Awaitable[None]] | None = None,
    ) -> list[Job]:
        """Take over entries idle > claim_idle_ms; dead-letter those at max_deliveries and tell
        ``on_dead`` (the run must not stay "running" with no job behind it)."""
        reply = await self.client.xautoclaim(
            self.stream, self.group, self.consumer, self.claim_idle_ms, "0-0", count=count
        )
        claimed = reply[1]
        jobs: list[Job] = []
        for entry_id, fields in claimed:
            if fields is None:
                continue
            deliveries = await self._deliveries(entry_id)
            job = self._job(entry_id, fields, deliveries)
            if deliveries >= self.max_deliveries:
                await self.dead_letter(job, "max deliveries reached")
                if on_dead is not None:
                    await on_dead(job)
            else:
                jobs.append(job)
        return jobs

    async def dead_letter(self, job: Job, reason: str) -> None:
        await self.client.xadd(
            self.dlq,
            {
                "run_id": job.run_id,
                "kind": job.kind,
                "payload": json.dumps(job.payload),
                "original_id": job.entry_id,
                "deliveries": str(job.deliveries),
                "reason": reason,
            },
        )
        await self.client.xack(self.stream, self.group, job.entry_id)

    async def _deliveries(self, entry_id: str) -> int:
        rows = await self.client.xpending_range(
            self.stream, self.group, min=entry_id, max=entry_id, count=1
        )
        return int(rows[0]["times_delivered"]) if rows else 1

    @staticmethod
    def _job(entry_id: Any, fields: dict[str, Any], deliveries: int) -> Job:
        return Job(
            entry_id=str(entry_id),
            run_id=str(fields["run_id"]),
            kind=str(fields["kind"]),
            payload=json.loads(fields.get("payload") or "{}"),
            deliveries=deliveries,
        )

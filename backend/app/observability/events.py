"""Per-run progress events on Valkey streams ``run:{run_id}:events`` with SSE replay (spec §4.4)."""

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

EVENTS_MAXLEN = 2000
EVENTS_TTL_AFTER_END_S = 24 * 3600


@dataclass(frozen=True)
class RunEvent:
    id: str
    type: str
    run_id: str
    ts: str
    data: dict[str, Any]


def events_key(run_id: str) -> str:
    return f"run:{run_id}:events"


def format_sse(event: RunEvent) -> str:
    """Server-Sent Events wire format; ``id`` lets the browser resume with Last-Event-ID."""
    body = json.dumps(
        {
            "id": event.id,
            "type": event.type,
            "run_id": event.run_id,
            "ts": event.ts,
            "data": event.data,
        },
        separators=(",", ":"),
    )
    return f"id: {event.id}\nevent: {event.type}\ndata: {body}\n\n"


class RunEventStream:
    def __init__(self, client: Any) -> None:
        self.client = client

    async def append(self, run_id: str, event_type: str, data: dict[str, Any] | None = None) -> str:
        fields = {
            "type": event_type,
            "ts": datetime.now(UTC).isoformat(),
            "data": json.dumps(data or {}),
        }
        entry_id = await self.client.xadd(
            events_key(run_id), fields, maxlen=EVENTS_MAXLEN, approximate=True
        )
        return str(entry_id)

    async def read_after(
        self,
        run_id: str,
        last_event_id: str | None = None,
        block_ms: int | None = None,
        count: int = 100,
    ) -> list[RunEvent]:
        """Events strictly after ``last_event_id`` (all events when None)."""
        reply = await self.client.xread(
            {events_key(run_id): last_event_id or "0-0"}, count=count, block=block_ms
        )
        if not reply:
            return []
        _key, entries = reply[0]
        return [
            RunEvent(
                id=str(entry_id),
                type=str(f["type"]),
                run_id=run_id,
                ts=str(f["ts"]),
                data=json.loads(f.get("data") or "{}"),
            )
            for entry_id, f in entries
        ]

    async def expire_after_end(self, run_id: str) -> None:
        await self.client.expire(events_key(run_id), EVENTS_TTL_AFTER_END_S)

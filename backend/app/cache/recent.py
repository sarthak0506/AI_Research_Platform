"""Short-term memory (spec §14.1): a user's last 20 research queries, kept 7 days in Valkey.
Used to show "recent research"; never sent to a model."""

import json
import uuid
from datetime import UTC, datetime
from typing import Any

MAX_RECENT = 20


def recent_key(user_id: uuid.UUID | str) -> str:
    return f"stm:{user_id}:recent"


class RecentQueries:
    def __init__(self, valkey: Any, ttl_days: int) -> None:
        self.valkey = valkey
        self.ttl_s = ttl_days * 86_400

    async def push(self, user_id: uuid.UUID, run_id: uuid.UUID, topic: str, mode: str) -> None:
        item = {
            "run_id": str(run_id),
            "topic": topic,
            "mode": mode,
            "at": datetime.now(UTC).isoformat(),
        }
        key = recent_key(user_id)
        async with self.valkey.pipeline(transaction=True) as pipe:
            pipe.lpush(key, json.dumps(item))
            pipe.ltrim(key, 0, MAX_RECENT - 1)
            pipe.expire(key, self.ttl_s)
            await pipe.execute()

    async def list(self, user_id: uuid.UUID) -> list[dict[str, Any]]:
        raw = await self.valkey.lrange(recent_key(user_id), 0, MAX_RECENT - 1)
        return [json.loads(r) for r in raw]

    async def clear(self, user_id: uuid.UUID) -> int:
        return int(await self.valkey.delete(recent_key(user_id)))

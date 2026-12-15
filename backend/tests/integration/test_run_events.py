import pytest
from app.observability.events import RunEventStream, events_key
from valkey.asyncio import Valkey

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


async def test_replay_after_last_event_id(valkey: Valkey, unique: str) -> None:
    events = RunEventStream(valkey)
    ids = [await events.append(unique, "node_completed", {"n": i}) for i in range(5)]
    everything = await events.read_after(unique)
    assert [e.data["n"] for e in everything] == [0, 1, 2, 3, 4]
    resumed = await events.read_after(unique, last_event_id=ids[1])
    assert [e.id for e in resumed] == ids[2:]
    assert [e.data["n"] for e in resumed] == [2, 3, 4]
    assert await events.read_after(unique, last_event_id=ids[-1]) == []
    await events.expire_after_end(unique)
    assert 0 < await valkey.ttl(events_key(unique)) <= 24 * 3600

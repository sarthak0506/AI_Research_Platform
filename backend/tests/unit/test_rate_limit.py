from typing import Any

import pytest
from app.core.rate_limit import SlidingWindowLimiter


class FakePipeline:
    def __init__(self, store: dict[str, dict[str, float]]) -> None:
        self.store = store
        self.ops: list[tuple[str, tuple[Any, ...]]] = []

    def zremrangebyscore(self, name: str, lo: float, hi: float) -> None:
        self.ops.append(("zrem", (name, lo, hi)))

    def zadd(self, name: str, mapping: dict[str, float]) -> None:
        self.ops.append(("zadd", (name, mapping)))

    def zcard(self, name: str) -> None:
        self.ops.append(("zcard", (name,)))

    def zrange(self, name: str, start: int, end: int, withscores: bool = False) -> None:
        self.ops.append(("zrange", (name,)))

    def expire(self, name: str, seconds: int) -> None:
        self.ops.append(("expire", (name,)))

    async def execute(self) -> list[Any]:
        results: list[Any] = []
        for op, args in self.ops:
            zset = self.store.setdefault(args[0], {})
            if op == "zrem":
                for member in [m for m, s in zset.items() if args[1] <= s <= args[2]]:
                    del zset[member]
                results.append(None)
            elif op == "zadd":
                zset.update(args[1])
                results.append(1)
            elif op == "zcard":
                results.append(len(zset))
            elif op == "zrange":
                results.append(sorted(((m, s) for m, s in zset.items()), key=lambda x: x[1])[:1])
            else:
                results.append(True)
        return results


class FakeClient:
    def __init__(self) -> None:
        self.store: dict[str, dict[str, float]] = {}

    def pipeline(self, transaction: bool = True) -> FakePipeline:
        return FakePipeline(self.store)


@pytest.mark.asyncio
async def test_allows_up_to_limit_then_blocks_with_retry_after() -> None:
    limiter = SlidingWindowLimiter(FakeClient())
    results = [await limiter.hit("k", 3, 60, now=1000.0 + i) for i in range(4)]
    assert [r.allowed for r in results] == [True, True, True, False]
    assert results[2].remaining == 0
    assert 1 <= results[3].retry_after_s <= 60


@pytest.mark.asyncio
async def test_window_slides() -> None:
    limiter = SlidingWindowLimiter(FakeClient())
    for i in range(3):
        await limiter.hit("k", 3, 60, now=1000.0 + i)
    assert (await limiter.hit("k", 3, 60, now=1061.5)).allowed


@pytest.mark.asyncio
async def test_keys_are_independent() -> None:
    limiter = SlidingWindowLimiter(FakeClient())
    await limiter.hit("a", 1, 60, now=1000.0)
    assert (await limiter.hit("b", 1, 60, now=1000.0)).allowed

"""Small asyncio helpers."""

import asyncio
from collections.abc import Awaitable, Iterable


async def gather_or_cancel[T](aws: Iterable[Awaitable[T]]) -> list[T]:
    """Run concurrently, results in order. On the first failure the others are cancelled and that
    error is raised as itself (not an ``ExceptionGroup``), so callers keep catching specific types.
    """
    try:
        async with asyncio.TaskGroup() as group:
            tasks = [group.create_task(_wrap(a)) for a in aws]
    except ExceptionGroup as eg:
        raise eg.exceptions[0] from None
    return [t.result() for t in tasks]


async def _wrap[T](aw: Awaitable[T]) -> T:
    return await aw

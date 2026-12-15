"""Cancel, resume and human-input deadlines (spec §6.4, plan T4.8).

Cancelling sets ``run:{id}:cancel`` in Valkey. The worker checks it at the start of every node,
before every LLM call and before every page fetch, so a run stops within one node and keeps its
checkpoint: a later resume continues from the last completed node.
"""

from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models import ResearchRun
from app.observability import metrics
from app.observability.events import RunEventStream

AWAITING_INPUT_MAX = timedelta(days=7)
CANCEL_GRACE_S = 3600
PlanApproval = Literal["disabled", "optional", "enabled_by_default"]


class RunCancelled(Exception):
    """The user cancelled the run (or rejected its plan)."""


def cancel_key(run_id: str) -> str:
    return f"run:{run_id}:cancel"


async def request_cancel(valkey: Any, run_id: str, ttl_s: int) -> None:
    await valkey.set(cancel_key(run_id), "1", ex=ttl_s)


async def clear_cancel(valkey: Any, run_id: str) -> None:
    await valkey.delete(cancel_key(run_id))


async def ensure_not_cancelled(valkey: Any, run_id: str) -> None:
    if await valkey.exists(cancel_key(run_id)):
        raise RunCancelled(f"run {run_id} was cancelled")


def needs_plan_approval(policy: str, requested: bool | None) -> bool:
    """Deep asks by default (the user may opt out), standard only on request, quick never."""
    if policy == "enabled_by_default":
        return requested is not False
    if policy == "optional":
        return requested is True
    return False


async def expire_awaiting_runs(
    sessions: async_sessionmaker[AsyncSession],
    events: RunEventStream,
    now: datetime | None = None,
) -> list[str]:
    """Runs waiting for input longer than 7 days become ``cancelled`` (spec §6.4)."""
    now = now or datetime.now(UTC)
    async with sessions() as session:
        rows = list(
            await session.execute(
                update(ResearchRun)
                .where(
                    ResearchRun.status == "awaiting_input",
                    ResearchRun.paused_at < now - AWAITING_INPUT_MAX,
                )
                .values(
                    status="cancelled",
                    error_code="input_expired",
                    error_message="No answer to the plan approval within 7 days.",
                    finished_at=now,
                    paused_at=None,
                )
                .returning(ResearchRun.id, ResearchRun.mode)
            )
        )
        await session.commit()
    for _, mode in rows:
        metrics.RESEARCH_RUNS_TOTAL.labels(mode, "cancelled").inc()
    expired = [run_id for run_id, _ in rows]
    for run_id in expired:
        await events.append(
            str(run_id), "status", {"status": "cancelled", "error_code": "input_expired"}
        )
    return [str(r) for r in expired]

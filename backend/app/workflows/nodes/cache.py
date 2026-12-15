"""cache_lookup (spec §6.2, §14.4): the first node. On a hit the run is linked to the earlier
report and ends here, in about a second, without any LLM call; on anything else the graph goes
on to ``plan_research``. A failed lookup is a miss: the cache must never block a run."""

import uuid
from datetime import UTC, datetime
from typing import Any

import httpx
import structlog
from sqlalchemy import select, update

from app.cache.semantic_cache import run_versions
from app.db.models import Report, ResearchRun
from app.guardrails import GuardContext
from app.tools.ml_client import MlServiceError
from app.workflows.deps import GraphDeps
from app.workflows.state import ResearchState

log = structlog.get_logger(__name__)


async def cache_lookup(state: ResearchState, deps: GraphDeps) -> dict[str, Any]:
    if deps.cache is None:
        return {"cache_hit": False}
    run_id = uuid.UUID(state["run_id"])
    async with deps.sessions() as session:
        run = await session.get(ResearchRun, run_id)
    if run is None or run.parent_run_id is not None:  # follow-ups build on their parent
        return {"cache_hit": False}
    try:
        decision = await deps.cache.lookup(
            user_id=run.user_id,
            run_id=run_id,
            query=state["topic"],
            mode=state["mode"],
            versions=run_versions(run, deps.settings),
        )
    except (MlServiceError, httpx.HTTPError) as exc:
        log.warning("cache_lookup_failed", run_id=state["run_id"], error=type(exc).__name__)
        return {"cache_hit": False, "_details": {"decision": "error"}}
    details = {
        "decision": decision.decision,
        "reason": decision.reason,
        "similarity": decision.similarity,
    }
    if decision.decision != "hit" or decision.report_id is None:
        return {"cache_hit": False, "_details": details}
    async with deps.sessions() as session:
        markdown = await session.scalar(
            select(Report.markdown).where(Report.id == decision.report_id)
        )
    # the output rails run again on what is served (spec §14.4)
    guard = await deps.guardrails.check(
        "output",
        [markdown or ""],
        GuardContext(run_id=state["run_id"], user_id=state["user_id"]),
    )
    if guard.action in ("block", "mask"):
        return {
            "cache_hit": False,
            "_details": details | {"decision": "miss", "reason": "output_rails"},
        }
    now = datetime.now(UTC)
    async with deps.sessions() as session:
        await session.execute(
            update(ResearchRun)
            .where(ResearchRun.id == run_id)
            .values(
                status="completed",
                cache_hit=True,
                served_from_report_id=decision.report_id,
                finished_at=now,
            )
        )
        await session.commit()
    await deps.events.append(
        state["run_id"],
        "cache_hit",
        {"report_id": str(decision.report_id), "similarity": decision.similarity},
    )
    await deps.events.append(
        state["run_id"], "report_ready", {"report_id": str(decision.report_id)}
    )
    await deps.events.append(state["run_id"], "status", {"status": "completed"})
    return {"cache_hit": True, "report_id": str(decision.report_id), "_details": details}

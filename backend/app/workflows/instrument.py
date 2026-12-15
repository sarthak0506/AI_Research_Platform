"""Node wrapper: SSE events, one ``agent_executions`` row per attempt, run budgets (spec §4.5)."""

import time
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import structlog
from langgraph.errors import GraphBubbleUp
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import AgentExecution, LlmCall, ResearchRun
from app.llm.usage import current_execution_id
from app.workflows.budget import ABORT_WHEN_EXHAUSTED, load_budget
from app.workflows.control import RunCancelled, ensure_not_cancelled
from app.workflows.deps import GraphDeps
from app.workflows.state import ResearchState

log = structlog.get_logger(__name__)

NodeFn = Callable[[ResearchState, GraphDeps], Awaitable[dict[str, Any]]]


class RunAborted(Exception):
    """A hard limit was hit; ``code`` goes to ``research_runs.error_code``."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


async def run_usage(
    deps: GraphDeps, run_id: str, execution_id: uuid.UUID | None = None
) -> tuple[int, int]:
    """(llm calls, tokens) recorded for a run, optionally for one node execution (one branch)."""
    query = select(
        func.count(), func.coalesce(func.sum(LlmCall.input_tokens + LlmCall.output_tokens), 0)
    ).where(LlmCall.run_id == uuid.UUID(run_id))
    if execution_id is not None:
        query = query.where(LlmCall.agent_execution_id == execution_id)
    async with deps.sessions() as session:
        calls, tokens = (await session.execute(query)).one()
    return int(calls), int(tokens)


async def check_budget(deps: GraphDeps, state: ResearchState, node: str) -> None:
    """Evidence-gathering nodes abort when a limit is reached; later nodes degrade instead."""
    if node not in ABORT_WHEN_EXHAUSTED:
        return
    budget = await load_budget(deps, state["run_id"], state["mode"])
    if reason := budget.exhausted():
        raise RunAborted(reason, f"{reason} reached before any evidence was gathered")


def instrument(
    name: str, agent: str, fn: NodeFn, deps: GraphDeps
) -> Callable[[ResearchState], Awaitable[dict[str, Any]]]:
    async def node(state: ResearchState) -> dict[str, Any]:
        run_id = state["run_id"]
        await ensure_not_cancelled(deps.events.client, run_id)
        await check_budget(deps, state, name)
        label = {"node": name} | ({"sub_question_id": state["sq_id"]} if "sq_id" in state else {})
        await deps.events.append(run_id, "node_started", label)
        async with deps.sessions() as session:
            execution = AgentExecution(
                run_id=uuid.UUID(run_id),
                node=name,
                agent=agent,
                status="running",
                details={k: v for k, v in label.items() if k != "node"},
            )
            session.add(execution)
            await session.commit()
        started = time.monotonic()
        token = current_execution_id.set(str(execution.id))
        try:
            with deps.tracer.node_span(
                run_id, name, state.get("sq_id"), expected=(GraphBubbleUp, RunCancelled)
            ):
                result = await fn(state, deps)
        except GraphBubbleUp:  # an interrupt: the node runs again when the user answers
            await _finish(deps, execution.id, started, "awaiting_input", {})
            raise
        except RunCancelled:
            await _finish(deps, execution.id, started, "cancelled", {})
            raise
        except Exception as exc:
            await _finish(
                deps,
                execution.id,
                started,
                "failed",
                {},
                error=f"{type(exc).__name__}: {exc}"[:500],
            )
            await deps.events.append(run_id, "node_failed", label | {"error": type(exc).__name__})
            raise
        finally:
            current_execution_id.reset(token)
        for warning in result.get("warnings", []):
            if warning.get("code") == "budget_warning":
                await deps.events.append(run_id, "budget_warning", label | warning)
        details = result.pop("_details", {})
        calls, tokens = await run_usage(deps, run_id, execution.id)
        details = {k: v for k, v in label.items() if k != "node"} | details
        details |= {"llm_calls": calls, "tokens": tokens}
        duration_ms = await _finish(deps, execution.id, started, "completed", details)
        await deps.events.append(
            run_id, "node_completed", label | {"duration_ms": duration_ms} | details
        )
        return result

    return node


async def _finish(
    deps: GraphDeps,
    execution_id: uuid.UUID,
    started: float,
    status: str,
    details: dict[str, Any],
    error: str | None = None,
) -> int:
    duration_ms = int((time.monotonic() - started) * 1000)
    async with deps.sessions() as session:
        await session.execute(
            update(AgentExecution)
            .where(AgentExecution.id == execution_id)
            .values(
                status=status,
                ended_at=datetime.now(UTC),
                duration_ms=duration_ms,
                llm_calls=details.get("llm_calls", 0),
                details=details,
                error=error,
            )
        )
        await session.commit()
    return duration_ms


async def run_totals(session: AsyncSession, run_id: uuid.UUID) -> dict[str, Any]:
    """The run's LLM usage, written to ``research_runs`` when the run ends (any end)."""
    calls, tin, tout, cost, fallback = (
        await session.execute(
            select(
                func.count(),
                func.coalesce(func.sum(LlmCall.input_tokens), 0),
                func.coalesce(func.sum(LlmCall.output_tokens), 0),
                func.coalesce(func.sum(LlmCall.est_cost_usd), 0),
                func.coalesce(func.bool_or(LlmCall.fallback_used), False),
            ).where(LlmCall.run_id == run_id)
        )
    ).one()
    return {
        "llm_calls": int(calls),
        "input_tokens": int(tin),
        "output_tokens": int(tout),
        "est_cost_usd": Decimal(cost),
        "fallback_used": bool(fallback),
    }


async def close_run(
    deps: GraphDeps,
    run_id: str,
    status: str,
    warnings: list[dict[str, Any]] | None,
    **values: Any,
) -> None:
    """End a run that did not reach ``persist`` (failed, cancelled): its totals and the warnings
    gathered so far are kept, so a failed run still shows what it spent and why."""
    async with deps.sessions() as session:
        totals = await run_totals(session, uuid.UUID(run_id))
    extra = {"warnings": warnings} if warnings is not None else {}
    await set_run_status(deps, run_id, status, **totals, **extra, **values)


async def set_run_status(deps: GraphDeps, run_id: str, status: str, **values: Any) -> None:
    async with deps.sessions() as session:
        await session.execute(
            update(ResearchRun)
            .where(ResearchRun.id == uuid.UUID(run_id))
            .values(status=status, **values)
        )
        await session.commit()
    await deps.events.append(
        run_id,
        "status",
        {"status": status, **{k: v for k, v in values.items() if k in ("error_code",)}},
    )

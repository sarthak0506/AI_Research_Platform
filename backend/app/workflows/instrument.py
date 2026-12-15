"""Node wrapper: SSE events, one ``agent_executions`` row per attempt, run budgets (spec §4.5)."""

import time
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

import structlog
from sqlalchemy import func, select, update

from app.db.models import AgentExecution, LlmCall, ResearchRun
from app.workflows.deps import GraphDeps
from app.workflows.state import ResearchState

log = structlog.get_logger(__name__)

NodeFn = Callable[[ResearchState, GraphDeps], Awaitable[dict[str, Any]]]


class RunAborted(Exception):
    """A hard limit was hit; ``code`` goes to ``research_runs.error_code``."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


async def run_usage(deps: GraphDeps, run_id: str, node: str | None = None) -> tuple[int, int]:
    """(llm calls, tokens) recorded for a run, optionally for one node."""
    query = select(
        func.count(), func.coalesce(func.sum(LlmCall.input_tokens + LlmCall.output_tokens), 0)
    ).where(LlmCall.run_id == uuid.UUID(run_id))
    if node is not None:
        query = query.where(LlmCall.node == node)
    async with deps.sessions() as session:
        calls, tokens = (await session.execute(query)).one()
    return int(calls), int(tokens)


async def check_budget(deps: GraphDeps, state: ResearchState) -> None:
    limits = deps.limits(state["mode"])
    calls, tokens = await run_usage(deps, state["run_id"])
    if calls >= limits.llm_calls.hard_cap:
        raise RunAborted("llm_call_cap", f"{calls} LLM calls reached the {state['mode']} cap")
    if tokens >= limits.tokens.hard_cap:
        raise RunAborted("token_cap", f"{tokens} tokens reached the {state['mode']} cap")


def instrument(
    name: str, agent: str, fn: NodeFn, deps: GraphDeps
) -> Callable[[ResearchState], Awaitable[dict[str, Any]]]:
    async def node(state: ResearchState) -> dict[str, Any]:
        run_id = state["run_id"]
        await check_budget(deps, state)
        await deps.events.append(run_id, "node_started", {"node": name})
        async with deps.sessions() as session:
            execution = AgentExecution(
                run_id=uuid.UUID(run_id), node=name, agent=agent, status="running"
            )
            session.add(execution)
            await session.commit()
        started = time.monotonic()
        calls_before, tokens_before = await run_usage(deps, run_id, name)
        try:
            result = await fn(state, deps)
        except Exception as exc:
            await _finish(
                deps,
                execution.id,
                started,
                "failed",
                {},
                error=f"{type(exc).__name__}: {exc}"[:500],
            )
            await deps.events.append(
                run_id, "node_failed", {"node": name, "error": type(exc).__name__}
            )
            raise
        details = result.pop("_details", {})
        calls, tokens = await run_usage(deps, run_id, name)
        details |= {"llm_calls": calls - calls_before, "tokens": tokens - tokens_before}
        duration_ms = await _finish(deps, execution.id, started, "completed", details)
        await deps.events.append(
            run_id, "node_completed", {"node": name, "duration_ms": duration_ms, **details}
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

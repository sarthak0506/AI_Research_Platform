"""/api/v1/research (spec §18.2/18.3): start runs, follow them over SSE, inspect sources/agents."""

import uuid
from collections.abc import AsyncIterator
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Body, Header, Query, Request, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import delete, select, text, update

from app.api.deps import (
    CurrentUser,
    GuardrailsDep,
    SessionDep,
    SettingsDep,
    ValkeyDep,
    client_ip,
)
from app.core.errors import ApiError
from app.db.models import AgentExecution, Report, ResearchRun, RunSource, Source, User
from app.observability.events import RunEventStream, format_sse
from app.schemas.plan import PlanEdits
from app.services.admin import audit
from app.services.exports import ExportService
from app.services.research import ResearchService
from app.workflows.runner import TERMINAL

router = APIRouter(prefix="/research", tags=["research"])
SSE_BLOCK_MS = 15_000


class ResearchIn(BaseModel):
    topic: str = Field(min_length=3, max_length=500)
    mode: Literal["quick", "standard", "deep"] = "quick"
    # None: the mode decides (deep asks, standard does not, quick never can)
    require_plan_approval: bool | None = None

    @field_validator("topic")
    @classmethod
    def _clean(cls, value: str) -> str:
        value = " ".join(value.split())  # also removes control characters such as newlines
        if len(value) < 3:
            raise ValueError("topic must have at least 3 characters")
        return value


class ResumeIn(BaseModel):
    """For a run awaiting input: the answer to its plan approval. Empty for other runs."""

    decision: Literal["approve", "edit", "reject"] | None = None
    edits: PlanEdits | None = None


class ResearchCreated(BaseModel):
    run_id: uuid.UUID
    status: str
    events_url: str


class RunOut(BaseModel):
    id: uuid.UUID
    topic: str
    mode: str
    status: str
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    plan: dict[str, Any] | None
    warnings: list[dict[str, Any]]
    error_code: str | None
    fallback_used: bool
    llm_calls: int
    input_tokens: int
    output_tokens: int
    est_cost_usd: Decimal
    report_id: uuid.UUID | None = None
    require_plan_approval: bool | None = None
    paused_at: datetime | None = None
    cache_hit: bool = False  # the report was served from an earlier run of the same user


class SourceOut(BaseModel):
    source_id: uuid.UUID
    title: str | None
    url: str
    domain: str
    source_type: str
    published_at: str | None
    selected: bool
    rank: int | None
    relevance_score: float | None
    citation_number: int | None


class AgentOut(BaseModel):
    node: str
    agent: str
    status: str
    started_at: datetime
    duration_ms: int | None
    llm_calls: int
    error: str | None
    details: dict[str, Any]


async def owned_run(session: SessionDep, user: User, run_id: uuid.UUID) -> ResearchRun:
    run = await session.get(ResearchRun, run_id)
    if run is None or (run.user_id != user.id and user.role != "admin"):
        raise ApiError(404, "Research run not found")
    return run


def _run_out(run: ResearchRun, report_id: uuid.UUID | None) -> RunOut:
    return RunOut(
        id=run.id,
        topic=run.topic_masked,
        mode=run.mode,
        status=run.status,
        created_at=run.created_at,
        started_at=run.started_at,
        finished_at=run.finished_at,
        plan=run.plan,
        warnings=run.warnings,
        error_code=run.error_code,
        fallback_used=run.fallback_used,
        llm_calls=run.llm_calls,
        input_tokens=run.input_tokens,
        output_tokens=run.output_tokens,
        est_cost_usd=run.est_cost_usd,
        report_id=report_id or run.served_from_report_id,
        require_plan_approval=run.require_plan_approval,
        paused_at=run.paused_at,
        cache_hit=run.cache_hit,
    )


@router.post("", status_code=202, response_model=ResearchCreated)
async def start_research(
    body: ResearchIn,
    request: Request,
    user: CurrentUser,
    session: SessionDep,
    valkey: ValkeyDep,
    settings: SettingsDep,
    guardrails: GuardrailsDep,
    idempotency_key: Annotated[str | None, Header(max_length=128)] = None,
) -> ResearchCreated:
    """Start a run. The topic passes the input rails first: a blocked topic is a 422 and creates
    no run; personal identifiers in it are stored masked (e.g. `<IN_PAN>`)."""
    trace_id = getattr(request.state, "trace_id", None)
    run, _created = await ResearchService(session, valkey, settings).create_run(
        user,
        body.topic,
        body.mode,
        idempotency_key,
        trace_id,
        body.require_plan_approval,
        guardrails=guardrails,
    )
    return ResearchCreated(
        run_id=run.id, status=run.status, events_url=f"/api/v1/research/{run.id}/events"
    )


@router.get("", response_model=list[RunOut])
async def list_runs(
    user: CurrentUser,
    session: SessionDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[RunOut]:
    runs = (
        await session.scalars(
            select(ResearchRun)
            .where(ResearchRun.user_id == user.id)
            .order_by(ResearchRun.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
    ).all()
    reports = (
        dict(
            (
                await session.execute(
                    select(Report.run_id, Report.id).where(Report.run_id.in_([r.id for r in runs]))
                )
            )
            .tuples()
            .all()
        )
        if runs
        else {}
    )
    return [_run_out(r, reports.get(r.id)) for r in runs]


@router.get("/{run_id}", response_model=RunOut)
async def get_run(run_id: uuid.UUID, user: CurrentUser, session: SessionDep) -> RunOut:
    run = await owned_run(session, user, run_id)
    report_id = await session.scalar(
        select(Report.id).where(Report.run_id == run.id).order_by(Report.version.desc())
    )
    return _run_out(run, report_id)


ACTIVE = frozenset({"queued", "running", "cancelling"})
DELETE_CHECKPOINTS = [  # LangGraph's tables; thread_id is the run id
    text("DELETE FROM langgraph.checkpoint_writes WHERE thread_id = :t"),
    text("DELETE FROM langgraph.checkpoint_blobs WHERE thread_id = :t"),
    text("DELETE FROM langgraph.checkpoints WHERE thread_id = :t"),
]


@router.delete("/{run_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_run(
    run_id: uuid.UUID,
    user: CurrentUser,
    session: SessionDep,
    valkey: ValkeyDep,
    settings: SettingsDep,
    request: Request,
) -> None:
    """Delete a run and everything it produced: report, claims, sources it linked, evaluation,
    cache entries, checkpoints, events and generated files. LLM usage records are kept (quotas
    and cost need them; they hold no topic text). A run still working must be cancelled first."""
    run = await owned_run(session, user, run_id)
    if run.status in ACTIVE:
        raise ApiError(409, "Run is still working", detail="Cancel the run, then delete it.")
    report_ids = list(await session.scalars(select(Report.id).where(Report.run_id == run.id)))
    if report_ids:  # runs served from this run's report keep their own row, without the link
        await session.execute(
            update(ResearchRun)
            .where(ResearchRun.served_from_report_id.in_(report_ids))
            .values(served_from_report_id=None)
        )
    await session.execute(
        update(ResearchRun).where(ResearchRun.parent_run_id == run.id).values(parent_run_id=None)
    )
    for statement in DELETE_CHECKPOINTS:
        await session.execute(statement, {"t": str(run.id)})
    await session.execute(delete(ResearchRun).where(ResearchRun.id == run.id))
    await audit(session, user, "run_deleted", "research_run", str(run.id), client_ip(request))
    await session.commit()
    await valkey.delete(f"run:{run.id}:events")
    exports = ExportService(session, settings.EXPORT_DIR)
    for report_id in report_ids:
        exports.remove_files(report_id)


@router.post("/{run_id}/cancel", response_model=RunOut)
async def cancel_run(
    run_id: uuid.UUID,
    user: CurrentUser,
    session: SessionDep,
    valkey: ValkeyDep,
    settings: SettingsDep,
) -> RunOut:
    run = await owned_run(session, user, run_id)
    run = await ResearchService(session, valkey, settings).cancel_run(run)
    return _run_out(run, None)


@router.post("/{run_id}/resume", status_code=202, response_model=RunOut)
async def resume_run(
    run_id: uuid.UUID,
    user: CurrentUser,
    session: SessionDep,
    valkey: ValkeyDep,
    settings: SettingsDep,
    body: Annotated[ResumeIn | None, Body()] = None,
) -> RunOut:
    run = await owned_run(session, user, run_id)
    body = body or ResumeIn()
    run = await ResearchService(session, valkey, settings).resume_run(
        run, body.decision, body.edits
    )
    return _run_out(run, None)


@router.get("/{run_id}/sources", response_model=list[SourceOut])
async def run_sources(run_id: uuid.UUID, user: CurrentUser, session: SessionDep) -> list[SourceOut]:
    await owned_run(session, user, run_id)
    rows = (
        await session.execute(
            select(RunSource, Source)
            .join(Source, Source.id == RunSource.source_id)
            .where(RunSource.run_id == run_id)
            .order_by(
                RunSource.citation_number.asc().nulls_last(), RunSource.rank.asc().nulls_last()
            )
        )
    ).all()
    return [
        SourceOut(
            source_id=s.id,
            title=s.title,
            url=s.url,
            domain=s.domain,
            source_type=s.source_type,
            published_at=s.published_at,
            selected=rs.selected,
            rank=rs.rank,
            relevance_score=rs.relevance_score,
            citation_number=rs.citation_number,
        )
        for rs, s in rows
    ]


@router.get("/{run_id}/agents", response_model=list[AgentOut])
async def run_agents(run_id: uuid.UUID, user: CurrentUser, session: SessionDep) -> list[AgentOut]:
    await owned_run(session, user, run_id)
    rows = (
        await session.scalars(
            select(AgentExecution)
            .where(AgentExecution.run_id == run_id)
            .order_by(AgentExecution.started_at)
        )
    ).all()
    return [
        AgentOut(
            node=a.node,
            agent=a.agent,
            status=a.status,
            started_at=a.started_at,
            duration_ms=a.duration_ms,
            llm_calls=a.llm_calls,
            error=a.error,
            details=a.details,
        )
        for a in rows
    ]


@router.get("/{run_id}/events")
async def run_events(
    run_id: uuid.UUID,
    user: CurrentUser,
    session: SessionDep,
    valkey: ValkeyDep,
    last_event_id: Annotated[str | None, Header()] = None,
) -> StreamingResponse:
    """Server-sent events; reconnect with ``Last-Event-ID`` to continue where you left off."""
    run = await owned_run(session, user, run_id)
    stream = RunEventStream(valkey)
    already_done = run.status in TERMINAL

    async def generate() -> AsyncIterator[str]:
        cursor = last_event_id
        while True:
            events = await stream.read_after(
                str(run_id), cursor, block_ms=None if already_done else SSE_BLOCK_MS
            )
            if not events:
                if already_done:
                    return
                yield ": keep-alive\n\n"
                continue
            for event in events:
                cursor = event.id
                yield format_sse(event)
                if event.type == "status" and event.data.get("status") in TERMINAL:
                    return

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )

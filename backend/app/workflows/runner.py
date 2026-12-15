"""Worker job handler: start or resume a run's graph from its last checkpoint (spec §6.5)."""

import asyncio
import hashlib
import uuid
from datetime import UTC, datetime
from typing import Any

import structlog
from langgraph.types import Command
from sqlalchemy import select, update

from app.db.models import ResearchRun
from app.llm.client import GatewayRequestError, NodeError
from app.observability import metrics
from app.workers.queue import Job
from app.workers.research_worker import JobOutcome
from app.workflows.control import RunCancelled, clear_cancel
from app.workflows.deps import GraphDeps
from app.workflows.instrument import RunAborted, close_run, set_run_status
from app.workflows.routing import recursion_limit

log = structlog.get_logger(__name__)

TERMINAL = {"completed", "completed_with_warnings", "failed", "cancelled", "blocked"}


def _outcome(status: str) -> JobOutcome:
    if status.startswith("completed") or status == "blocked":  # the job's work is done
        return JobOutcome.COMPLETED
    return JobOutcome.CANCELLED if status == "cancelled" else JobOutcome.FAILED


def topic_hash(topic: str) -> str:
    return hashlib.sha256(" ".join(topic.lower().split()).encode()).hexdigest()


class ResearchJobHandler:
    def __init__(self, deps: GraphDeps, graph: Any, max_deliveries: int) -> None:
        self.deps = deps
        self.graph = graph
        self.max_deliveries = max_deliveries

    async def __call__(self, job: Job) -> JobOutcome:
        before = await self._status(job.run_id)
        outcome = await self._handle(job)
        if before is not None and before not in TERMINAL and outcome != JobOutcome.AWAITING_INPUT:
            await self._count_end(job.run_id)  # this job ended the run: count it once
        if self.deps.tracer.enabled:
            await asyncio.to_thread(self.deps.tracer.flush)  # the run's trace is visible now
        return outcome

    async def _status(self, run_id: str) -> str | None:
        async with self.deps.sessions() as session:
            run = await session.scalar(
                select(ResearchRun).where(ResearchRun.id == uuid.UUID(run_id))
            )
        return run.status if run is not None else None

    async def _count_end(self, run_id: str) -> None:
        async with self.deps.sessions() as session:
            run = await session.scalar(
                select(ResearchRun).where(ResearchRun.id == uuid.UUID(run_id))
            )
        if run is None or run.status not in TERMINAL:
            return
        metrics.RESEARCH_RUNS_TOTAL.labels(run.mode, run.status).inc()
        if run.started_at and run.finished_at:
            seconds = (run.finished_at - run.started_at).total_seconds()
            metrics.RUN_DURATION_SECONDS.labels(run.mode).observe(max(seconds, 0.0))

    async def _handle(self, job: Job) -> JobOutcome:
        async with self.deps.sessions() as session:
            run = await session.scalar(
                select(ResearchRun).where(ResearchRun.id == uuid.UUID(job.run_id))
            )
            if run is None:
                log.warning("job_for_unknown_run", run_id=job.run_id)
                return JobOutcome.FAILED
            if run.status in TERMINAL:
                return _outcome(run.status)
            if run.status == "awaiting_input" and job.kind != "resume":
                return JobOutcome.AWAITING_INPUT  # a redelivered job: still waiting for the user
            now = datetime.now(UTC)
            values: dict[str, Any] = {"status": "running"}
            if run.started_at is None:
                values["started_at"] = now
            elif run.paused_at is not None:
                # a pause (waiting for the user, cancelled, failed) does not count against the
                # wall-clock limit
                values["started_at"] = run.started_at + (now - run.paused_at)
            values["paused_at"] = None
            await session.execute(
                update(ResearchRun).where(ResearchRun.id == run.id).values(**values)
            )
            await session.commit()
        await self.deps.events.append(
            job.run_id, "status", {"status": "running", "attempt": job.deliveries}
        )

        config = {
            "configurable": {"thread_id": job.run_id},
            "recursion_limit": recursion_limit(self.deps, run.mode),
        }
        snapshot = await self.graph.aget_state(config)
        graph_input: Any
        if snapshot.interrupts:
            if job.kind != "resume" or "decision" not in job.payload:
                return await self._await_input(job, snapshot.interrupts)
            graph_input = Command(resume=job.payload)  # the user's answer to the interrupt
            await self.deps.events.append(
                job.run_id, "resumed", {"decision": job.payload["decision"]}
            )
        elif snapshot.next:
            graph_input = None  # resume after the last completed node
            await self.deps.events.append(job.run_id, "resumed", {"next": list(snapshot.next)})
        else:
            graph_input = {
                "run_id": job.run_id,
                "user_id": str(run.user_id),
                "topic": run.topic_masked,
                "mode": run.mode,
                "warnings": [],
            }
        try:
            await self.graph.ainvoke(graph_input, config, durability="sync")
        except RunCancelled as exc:
            await clear_cancel(self.deps.events.client, job.run_id)
            await close_run(
                self.deps,
                job.run_id,
                "cancelled",
                await self._warnings(job.run_id),
                error_code="cancelled",
                error_message=str(exc)[:300],
                finished_at=datetime.now(UTC),
                paused_at=datetime.now(UTC),
            )
            await self.deps.events.expire_after_end(job.run_id)
            return JobOutcome.CANCELLED
        except RunAborted as exc:
            await self._fail(job, exc.code, str(exc))
            return JobOutcome.FAILED
        except NodeError as exc:
            # the queue dead-letters a job when it is claimed for the max_deliveries-th time,
            # without running it: so the last delivery that runs must end the run itself
            if job.deliveries + 1 < self.max_deliveries:
                # Every model is unavailable right now (quota windows, open breakers, overload).
                # Leave the job pending: it is reclaimed after JOB_CLAIM_IDLE_SECONDS and resumes
                # at this node from the checkpoint, so finished work is not repeated.
                await self.deps.events.append(
                    job.run_id,
                    "retry_scheduled",
                    {"reason": "llm_unavailable", "alias": exc.alias, "attempt": job.deliveries},
                )
                log.warning(
                    "run_retry_scheduled",
                    run_id=job.run_id,
                    alias=exc.alias,
                    attempt=job.deliveries,
                    attempts=exc.attempts,
                )
                raise
            await self._fail(job, "llm_unavailable", f"all models failed for {exc.alias}")
            return JobOutcome.FAILED
        except GatewayRequestError as exc:
            await self._fail(job, "llm_request_rejected", str(exc)[:300])
            return JobOutcome.FAILED
        except Exception as exc:
            if job.deliveries + 1 >= self.max_deliveries:  # the next claim is dead-lettered
                await self._fail(job, "internal_error", type(exc).__name__)
                return JobOutcome.FAILED
            log.exception("run_attempt_failed", run_id=job.run_id, attempt=job.deliveries)
            raise  # stays pending; reclaimed and resumed from the last checkpoint
        snapshot = await self.graph.aget_state(config)
        if snapshot.interrupts:
            return await self._await_input(job, snapshot.interrupts)
        await self.deps.events.expire_after_end(job.run_id)
        return JobOutcome.COMPLETED

    async def _await_input(self, job: Job, interrupts: Any) -> JobOutcome:
        """The graph stopped for the user. No worker waits: the job is acked and the run
        continues when ``POST /research/{id}/resume`` enqueues the answer (spec §6.4)."""
        await set_run_status(self.deps, job.run_id, "awaiting_input", paused_at=datetime.now(UTC))
        await self.deps.events.append(
            job.run_id, "awaiting_input", {"interrupt": interrupts[0].value}
        )
        return JobOutcome.AWAITING_INPUT

    async def _warnings(self, run_id: str) -> list[dict[str, Any]] | None:
        """Warnings gathered in the graph state so far (the checkpoint keeps them)."""
        snapshot = await self.graph.aget_state({"configurable": {"thread_id": run_id}})
        warnings = snapshot.values.get("warnings") if snapshot.values else None
        return list(warnings) if warnings is not None else None

    async def dead_lettered(self, job: Job) -> None:
        """The queue gave up on this job (its worker crashed on every delivery): end the run
        as failed, unless it already ended, so it never shows "running" forever."""
        async with self.deps.sessions() as session:
            status = await session.scalar(
                select(ResearchRun.status).where(ResearchRun.id == uuid.UUID(job.run_id))
            )
        if status is not None and status not in TERMINAL:
            await self._fail(
                job,
                "worker_crashed",
                f"stopped after {job.deliveries} deliveries; see the worker log",
            )

    async def _fail(self, job: Job, code: str, message: str) -> None:
        log.warning("run_failed", run_id=job.run_id, code=code)
        now = datetime.now(UTC)
        await close_run(
            self.deps,
            job.run_id,
            "failed",
            await self._warnings(job.run_id),
            error_code=code,
            error_message=message[:1000],
            finished_at=now,
            paused_at=now,
        )
        await self.deps.events.expire_after_end(job.run_id)

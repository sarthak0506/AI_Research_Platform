"""Worker job handler: start or resume a run's graph from its last checkpoint (spec §6.5)."""

import hashlib
import uuid
from datetime import UTC, datetime
from typing import Any

import structlog
from sqlalchemy import select, update

from app.db.models import ResearchRun
from app.llm.client import GatewayRequestError, NodeError
from app.workers.queue import Job
from app.workers.research_worker import JobOutcome
from app.workflows.deps import GraphDeps
from app.workflows.instrument import RunAborted, set_run_status
from app.workflows.routing import recursion_limit

log = structlog.get_logger(__name__)

TERMINAL = {"completed", "completed_with_warnings", "failed", "cancelled"}


def topic_hash(topic: str) -> str:
    return hashlib.sha256(" ".join(topic.lower().split()).encode()).hexdigest()


class ResearchJobHandler:
    def __init__(self, deps: GraphDeps, graph: Any, max_deliveries: int) -> None:
        self.deps = deps
        self.graph = graph
        self.max_deliveries = max_deliveries

    async def __call__(self, job: Job) -> JobOutcome:
        async with self.deps.sessions() as session:
            run = await session.scalar(
                select(ResearchRun).where(ResearchRun.id == uuid.UUID(job.run_id))
            )
            if run is None:
                log.warning("job_for_unknown_run", run_id=job.run_id)
                return JobOutcome.FAILED
            if run.status in TERMINAL:
                return (
                    JobOutcome.COMPLETED
                    if run.status.startswith("completed")
                    else JobOutcome.FAILED
                )
            values: dict[str, Any] = {"status": "running"}
            if run.started_at is None:
                values["started_at"] = datetime.now(UTC)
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
        if snapshot.next:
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
        except RunAborted as exc:
            await self._fail(job, exc.code, str(exc))
            return JobOutcome.FAILED
        except NodeError as exc:
            if job.deliveries < self.max_deliveries:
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
            if job.deliveries >= self.max_deliveries:
                await self._fail(job, "internal_error", type(exc).__name__)
                return JobOutcome.FAILED
            log.exception("run_attempt_failed", run_id=job.run_id, attempt=job.deliveries)
            raise  # stays pending; reclaimed and resumed from the last checkpoint
        await self.deps.events.expire_after_end(job.run_id)
        return JobOutcome.COMPLETED

    async def _fail(self, job: Job, code: str, message: str) -> None:
        log.warning("run_failed", run_id=job.run_id, code=code)
        await set_run_status(
            self.deps,
            job.run_id,
            "failed",
            error_code=code,
            error_message=message[:1000],
            finished_at=datetime.now(UTC),
        )
        await self.deps.events.expire_after_end(job.run_id)

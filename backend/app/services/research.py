"""Creating research runs: idempotency, per-user limits (spec §16.2, §18.2) and enqueueing."""

import os
import uuid
from datetime import UTC, datetime, time
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.cache.recent import RecentQueries
from app.core.errors import ApiError
from app.core.rate_limit import SlidingWindowLimiter
from app.core.settings import Settings
from app.db.models import LlmCall, ResearchRun, User
from app.guardrails import GuardContext, GuardDecision, GuardrailProvider
from app.guardrails.events import event_rows
from app.llm.aliases import load_llm_config, model_config_hash
from app.observability.events import RunEventStream
from app.prompts.registry import prompt_bundle_version
from app.schemas.plan import PlanEdits
from app.tools.ml_client import MlServiceError
from app.workers.queue import JobQueue
from app.workflows.config import load_modes
from app.workflows.control import (
    AWAITING_INPUT_MAX,
    CANCEL_GRACE_S,
    clear_cancel,
    request_cancel,
)
from app.workflows.runner import TERMINAL, topic_hash

BLOCK_REASONS = {
    "secret": (  # pragma: allowlist secret - a reason text, not a credential
        "The topic contains what looks like a credential or key. Remove it and try again."
    ),
    "policy": "The topic asks for content this service does not produce.",
    "injection_classifier": (
        "The topic reads as instructions to the system rather than a research question."
    ),
    "pii": "The topic contains personal identifiers. Remove them and try again.",
}


def block_reason(decision: GuardDecision) -> str:
    """A user-safe reason: which kind of check blocked, never the matched text or score."""
    for finding in decision.findings:
        if finding.action == "block":
            return BLOCK_REASONS.get(finding.detector, "The topic was not accepted.")
    return "The topic was not accepted."


class ResearchService:
    def __init__(self, session: AsyncSession, valkey: Any, settings: Settings) -> None:
        self.session = session
        self.valkey = valkey
        self.settings = settings

    async def _by_key(self, user: User, key: str) -> ResearchRun | None:
        return await self.session.scalar(
            select(ResearchRun).where(
                ResearchRun.user_id == user.id, ResearchRun.idempotency_key == key
            )
        )

    async def _check_limits(self, user: User) -> None:
        hourly = await SlidingWindowLimiter(self.valkey).hit(
            f"research:user:{user.id}", self.settings.RATE_LIMIT_RESEARCH_PER_HOUR, 3600
        )
        if not hourly.allowed:
            raise ApiError(
                429,
                "Research rate limit reached",
                detail=f"At most {self.settings.RATE_LIMIT_RESEARCH_PER_HOUR} runs per hour.",
                headers={"Retry-After": str(hourly.retry_after_s)},
            )
        day_start = datetime.combine(datetime.now(UTC).date(), time.min, tzinfo=UTC)
        runs_today = await self.session.scalar(
            select(func.count())
            .select_from(ResearchRun)
            .where(ResearchRun.user_id == user.id, ResearchRun.created_at >= day_start)
        )
        if (runs_today or 0) >= self.settings.USER_DAILY_RESEARCH_QUOTA:
            raise ApiError(
                429,
                "Daily research quota reached",
                detail=f"At most {self.settings.USER_DAILY_RESEARCH_QUOTA} runs per day (UTC).",
            )
        tokens_today = await self.session.scalar(
            select(func.coalesce(func.sum(LlmCall.input_tokens + LlmCall.output_tokens), 0))
            .join(ResearchRun, ResearchRun.id == LlmCall.run_id)
            .where(ResearchRun.user_id == user.id, LlmCall.created_at >= day_start)
        )
        if (tokens_today or 0) >= self.settings.USER_DAILY_TOKEN_QUOTA:
            raise ApiError(
                429,
                "Daily token quota reached",
                detail=f"At most {self.settings.USER_DAILY_TOKEN_QUOTA} tokens per day (UTC).",
            )

    async def _guard_topic(
        self, user: User, topic: str, guardrails: GuardrailProvider
    ) -> tuple[str, GuardDecision]:
        """The topic to store (identifiers masked) and the decision; 422 when a rail blocks."""
        ctx = GuardContext(user_id=str(user.id))
        try:
            decision = await guardrails.check("input", [topic], ctx)
        except MlServiceError as exc:
            raise ApiError(
                503,
                "Safety checks unavailable",
                detail="The topic could not be checked right now; try again shortly.",
                headers={"Retry-After": "30"},
            ) from exc
        masked = decision.masked_texts[0] if decision.masked_texts else topic
        if decision.action == "block":
            self.session.add_all(event_rows("input", decision, ctx, excerpts=[masked]))
            await self.session.commit()
            raise ApiError(422, "Topic not accepted", detail=block_reason(decision))
        return masked, decision

    async def create_run(
        self,
        user: User,
        topic: str,
        mode: str,
        idempotency_key: str | None,
        trace_id: str | None = None,
        require_plan_approval: bool | None = None,
        *,
        guardrails: GuardrailProvider,
    ) -> tuple[ResearchRun, bool]:
        if idempotency_key and (existing := await self._by_key(user, idempotency_key)):
            return existing, False
        await self._check_limits(user)
        topic, decision = await self._guard_topic(user, topic, guardrails)
        limits = load_modes(self.settings.RESEARCH_MODES_PATH)[mode]
        llm_config = load_llm_config(Path(self.settings.LLM_CONFIG_PATH), os.environ)
        run = ResearchRun(
            id=uuid.uuid4(),
            user_id=user.id,
            topic_masked=topic,
            topic_hash=topic_hash(topic),
            mode=mode,
            status="queued",
            idempotency_key=idempotency_key,
            trace_id=trace_id,
            require_plan_approval=require_plan_approval,
            config_snapshot=limits.model_dump(),
            pipeline_version=self.settings.PIPELINE_VERSION,
            prompt_bundle_version=prompt_bundle_version(),
            model_config_hash=model_config_hash(llm_config),
        )
        self.session.add(run)
        try:
            await self.session.flush()
            ctx = GuardContext(run_id=str(run.id), user_id=str(user.id))
            self.session.add_all(event_rows("input", decision, ctx, excerpts=[topic]))
            await self.session.commit()
        except IntegrityError:  # a concurrent request with the same Idempotency-Key won
            await self.session.rollback()
            if idempotency_key and (existing := await self._by_key(user, idempotency_key)):
                return existing, False
            raise
        queue = JobQueue.from_settings(self.valkey, self.settings, consumer="api")
        await queue.enqueue(str(run.id), "start")
        await RunEventStream(self.valkey).append(str(run.id), "status", {"status": "queued"})
        await RecentQueries(self.valkey, self.settings.STM_RECENT_QUERIES_TTL_DAYS).push(
            user.id, run.id, run.topic_masked, run.mode
        )
        return run, True

    async def cancel_run(self, run: ResearchRun) -> ResearchRun:
        """Stop a run (spec §6.4). A run a worker holds becomes ``cancelling`` and stops at its
        next check; a queued run or one waiting for input has no worker and is cancelled now."""
        if run.status in TERMINAL:
            raise ApiError(409, "Run already finished", detail=f"Its status is {run.status}.")
        if run.status == "cancelling":
            return run
        limits = load_modes(self.settings.RESEARCH_MODES_PATH)[run.mode]
        await request_cancel(self.valkey, str(run.id), limits.wall_clock_limit_s + CANCEL_GRACE_S)
        if run.status in ("queued", "awaiting_input"):
            now = datetime.now(UTC)
            run.status, run.error_code, run.finished_at = "cancelled", "cancelled", now
            run.paused_at = run.paused_at or now
        else:
            run.status = "cancelling"
        await self.session.commit()
        await RunEventStream(self.valkey).append(str(run.id), "status", {"status": run.status})
        return run

    async def resume_run(
        self, run: ResearchRun, decision: str | None, edits: PlanEdits | None
    ) -> ResearchRun:
        """Continue a failed, cancelled or waiting run from its checkpoint (spec §6.4)."""
        if run.status.startswith("completed"):
            raise ApiError(409, "Run already completed")
        if run.status not in ("failed", "cancelled", "awaiting_input"):
            raise ApiError(409, "Run is still in progress", detail=f"Its status is {run.status}.")
        now = datetime.now(UTC)
        payload: dict[str, Any] = {}
        if run.status == "awaiting_input":
            if run.paused_at is not None and now - run.paused_at > AWAITING_INPUT_MAX:
                run.status, run.error_code, run.finished_at = "cancelled", "input_expired", now
                await self.session.commit()
                raise ApiError(409, "The plan approval expired after 7 days")
            if decision is None:
                raise ApiError(422, "A decision is required: approve, edit or reject")
            if decision == "edit":
                limits = load_modes(self.settings.RESEARCH_MODES_PATH)[run.mode]
                if edits is None:
                    raise ApiError(422, "An edit needs the edited sub-questions")
                if len(edits.sub_questions) > limits.sub_questions:
                    raise ApiError(
                        422, f"At most {limits.sub_questions} sub-questions in {run.mode} mode"
                    )
            if decision == "reject":
                run.status, run.error_code, run.finished_at = "cancelled", "plan_rejected", now
                await self.session.commit()
                await RunEventStream(self.valkey).append(
                    str(run.id), "status", {"status": "cancelled", "error_code": "plan_rejected"}
                )
                return run
            payload = {
                "decision": decision,
                "edits": edits.model_dump() if edits is not None else None,
            }
        elif decision is not None:
            raise ApiError(422, "A decision applies only to a run awaiting input")
        await clear_cancel(self.valkey, str(run.id))
        run.paused_at = run.paused_at or run.finished_at or now
        run.status, run.finished_at, run.error_code, run.error_message = "queued", None, None, None
        await self.session.commit()
        queue = JobQueue.from_settings(self.valkey, self.settings, consumer="api")
        await queue.enqueue(str(run.id), "resume", payload)
        await RunEventStream(self.valkey).append(str(run.id), "status", {"status": "queued"})
        return run

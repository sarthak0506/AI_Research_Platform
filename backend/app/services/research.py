"""Creating research runs: idempotency, per-user limits (spec §16.2, §18.2) and enqueueing."""

import os
import uuid
from datetime import UTC, datetime, time
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ApiError
from app.core.rate_limit import SlidingWindowLimiter
from app.core.settings import Settings
from app.db.models import LlmCall, ResearchRun, User
from app.llm.aliases import load_llm_config, model_config_hash
from app.observability.events import RunEventStream
from app.prompts.registry import prompt_bundle_version
from app.workers.queue import JobQueue
from app.workflows.config import load_modes
from app.workflows.runner import topic_hash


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

    async def create_run(
        self,
        user: User,
        topic: str,
        mode: str,
        idempotency_key: str | None,
        trace_id: str | None = None,
    ) -> tuple[ResearchRun, bool]:
        if idempotency_key and (existing := await self._by_key(user, idempotency_key)):
            return existing, False
        await self._check_limits(user)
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
            config_snapshot=limits.model_dump(),
            pipeline_version=self.settings.PIPELINE_VERSION,
            prompt_bundle_version=prompt_bundle_version(),
            model_config_hash=model_config_hash(llm_config),
        )
        self.session.add(run)
        try:
            await self.session.commit()
        except IntegrityError:  # a concurrent request with the same Idempotency-Key won
            await self.session.rollback()
            if idempotency_key and (existing := await self._by_key(user, idempotency_key)):
                return existing, False
            raise
        queue = JobQueue.from_settings(self.valkey, self.settings, consumer="api")
        await queue.enqueue(str(run.id), "start")
        await RunEventStream(self.valkey).append(str(run.id), "status", {"status": "queued"})
        return run, True

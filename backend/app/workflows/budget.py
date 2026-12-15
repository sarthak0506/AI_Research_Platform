"""Run budgets (spec §4.5, plan T4.7): LLM calls, tokens and wall clock per mode.

Hard caps are never exceeded on purpose: before spending, a node asks whether it can afford the
work *and* what must still follow (the writer's calls), and takes a degraded path when it cannot
(fewer extractions, an evidence-list report). Degradation is disclosed as a ``budget_warning``.
Only steps that gather evidence (plan, search, rank) abort the run: without evidence there is
nothing honest to publish.

Counted calls are attempts that reached a model (``ok``/``invalid_output``): a 429 or a 502 from
an account without credit costs nothing and must not eat the run's call budget.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import func, select

from app.db.models import LlmCall, ResearchRun
from app.workflows.config import RunLimits
from app.workflows.control import ensure_not_cancelled
from app.workflows.deps import GraphDeps

BILLABLE_STATUSES = ("ok", "invalid_output")
# What the writer needs after extraction: 5 calls (+1 repair) and their tokens (builder's call:
# measured 2026-12-15 at ~1.4k input + ~0.9k output tokens per writer call on Quick).
WRITER_RESERVE_CALLS = 6
WRITER_RESERVE_TOKENS = 15_000
WRITER_RESERVE_S = 60.0  # extraction stops when less than this is left for writing
# Nodes that abort when the budget is gone: nothing has been found yet to report on.
ABORT_WHEN_EXHAUSTED = frozenset({"plan_research", "search_subquestion", "rank_and_select"})


@dataclass(frozen=True)
class RunBudget:
    limits: RunLimits
    calls: int
    tokens: int
    elapsed_s: float

    @property
    def remaining_calls(self) -> int:
        return self.limits.llm_calls.hard_cap - self.calls

    @property
    def remaining_tokens(self) -> int:
        return self.limits.tokens.hard_cap - self.tokens

    @property
    def remaining_s(self) -> float:
        return self.limits.wall_clock_limit_s - self.elapsed_s

    def exhausted(self) -> str | None:
        """The first limit reached, as an error/warning code, or None."""
        if self.remaining_calls <= 0:
            return "llm_call_cap"
        if self.remaining_tokens <= 0:
            return "token_cap"
        if self.remaining_s <= 0:
            return "wall_clock_limit"
        return None

    def can_afford(self, calls: int, tokens: int, seconds: float = 0.0) -> bool:
        """Limits are checked before a step; a step that has started is allowed to finish."""
        return (
            self.exhausted() is None
            and calls <= self.remaining_calls
            and tokens <= self.remaining_tokens
            and seconds < self.remaining_s
        )

    def as_warning(self, reason: str, action: str) -> dict[str, object]:
        return {
            "code": "budget_warning",
            "reason": reason,
            "action": action,
            "llm_calls": self.calls,
            "tokens": self.tokens,
            "elapsed_s": round(self.elapsed_s, 1),
        }


async def load_budget(deps: GraphDeps, run_id: str, mode: str) -> RunBudget:
    """The run's spend so far. Nodes call it before every LLM call, so it is also where a
    cancelled run stops (raises ``RunCancelled``)."""
    await ensure_not_cancelled(deps.events.client, run_id)
    rid = uuid.UUID(run_id)
    async with deps.sessions() as session:
        calls, tokens = (
            await session.execute(
                select(
                    func.count().filter(LlmCall.status.in_(BILLABLE_STATUSES)),
                    func.coalesce(func.sum(LlmCall.input_tokens + LlmCall.output_tokens), 0),
                ).where(LlmCall.run_id == rid)
            )
        ).one()
        started = await session.scalar(select(ResearchRun.started_at).where(ResearchRun.id == rid))
    elapsed = (datetime.now(UTC) - started).total_seconds() if started else 0.0
    return RunBudget(deps.limits(mode), int(calls), int(tokens), elapsed)

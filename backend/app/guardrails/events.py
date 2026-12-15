"""Write guardrail findings to ``guardrail_events``, one row per finding that is not ``allow``.

Excerpts are redacted here, whatever the caller passes: secrets are masked first, then the text
is cut to ``EXCERPT_CHARS``. Callers pass the PII-masked text when they have it (input, output);
for retrieved chunks the excerpt is the secret-masked chunk start, which is public web text.
"""

import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models.guardrail import EXCERPT_CHARS, GuardrailEvent
from app.guardrails import GuardContext, GuardDecision, Stage
from app.guardrails.secrets import mask_secrets


def redact(text: str) -> str:
    return mask_secrets(text)[0][:EXCERPT_CHARS]


def event_rows(
    stage: Stage,
    decision: GuardDecision,
    ctx: GuardContext,
    excerpts: list[str] | None = None,
    details: list[dict[str, Any] | None] | None = None,
) -> list[GuardrailEvent]:
    rows = []
    for f in decision.findings:
        if f.action == "allow":
            continue
        excerpt = excerpts[f.text_index] if excerpts and f.text_index < len(excerpts) else None
        extra = details[f.text_index] if details and f.text_index < len(details) else None
        rows.append(
            GuardrailEvent(
                run_id=uuid.UUID(ctx.run_id) if ctx.run_id else None,
                user_id=uuid.UUID(ctx.user_id) if ctx.user_id else None,
                stage=stage,
                action=f.action,
                detector=f.detector,
                rule=f.rule,
                score=f.score,
                environment=ctx.environment,
                excerpt=redact(excerpt) if excerpt is not None else None,
                details=extra,
            )
        )
    return rows


async def record_events(session: AsyncSession, rows: list[GuardrailEvent]) -> None:
    session.add_all(rows)
    await session.flush()

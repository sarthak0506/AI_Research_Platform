"""Planner output (spec §5.1, worked example §12). Registered as ``planner.plan``.

Queries live on each sub-question (not a free-form map) because strict JSON schema mode forbids
open-ended objects.
"""

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.llm.structured import register_schema


class PlanScope(BaseModel):
    model_config = ConfigDict(extra="forbid")

    geography: str | None
    timeframe: str | None
    audience: str | None


class SubQuestion(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=16)
    q: str = Field(min_length=5, max_length=400)
    queries: list[str] = Field(min_length=1, max_length=4)


@register_schema("planner.plan")
class ResearchPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")

    intent: str = Field(min_length=3, max_length=400)
    scope: PlanScope
    sub_questions: list[SubQuestion] = Field(min_length=1, max_length=10)
    source_needs: list[str] = Field(max_length=10)


class EditedSubQuestion(BaseModel):
    """A sub-question in the user's edited plan. ``id`` names a planned one ("sq2"); leave it
    out to add a new one."""

    model_config = ConfigDict(extra="forbid")

    id: str | None = Field(default=None, pattern=r"^sq\d{1,2}$")
    question: str = Field(min_length=5, max_length=400)
    queries: list[str] = Field(min_length=1, max_length=4)

    @field_validator("queries")
    @classmethod
    def _clean(cls, queries: list[str]) -> list[str]:
        cleaned = [" ".join(q.split())[:200] for q in queries if q.strip()]
        if not cleaned:
            raise ValueError("at least one non-empty query")
        return cleaned


class PlanEdits(BaseModel):
    """Replaces the planned sub-questions: those not listed are dropped."""

    model_config = ConfigDict(extra="forbid")

    sub_questions: list[EditedSubQuestion] = Field(min_length=1, max_length=8)

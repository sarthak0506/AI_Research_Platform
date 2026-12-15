"""Planner output (spec §5.1, worked example §12). Registered as ``planner.plan``.

Queries live on each sub-question (not a free-form map) because strict JSON schema mode forbids
open-ended objects.
"""

from pydantic import BaseModel, ConfigDict, Field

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

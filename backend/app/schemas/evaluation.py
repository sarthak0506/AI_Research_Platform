"""LLM-judge schemas (spec §17.2 R, H, K). Scores are 1-5 and normalised to 0-1 by code."""

from pydantic import BaseModel, ConfigDict, Field

from app.llm.structured import register_schema


class JudgeScore(BaseModel):
    model_config = ConfigDict(extra="forbid")

    score: int = Field(ge=1, le=5)
    reason: str = Field(max_length=400)


@register_schema("judge.rubric")
class JudgeRubric(BaseModel):
    """One call, three criteria (Quick; Standard's first call)."""

    model_config = ConfigDict(extra="forbid")

    relevance: JudgeScore
    coherence: JudgeScore
    completeness: JudgeScore


@register_schema("judge.criterion")
class JudgeCriterion(BaseModel):
    """One criterion with its own steps (Standard's completeness call; Deep's three calls)."""

    model_config = ConfigDict(extra="forbid")

    result: JudgeScore

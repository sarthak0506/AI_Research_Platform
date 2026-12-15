"""Per-mode run limits (config/research_modes.yaml, spec §4.5), snapshotted into each run."""

from functools import cache
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field

Mode = Literal["quick", "standard", "deep"]


class _Frozen(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)


class SourceLimits(_Frozen):
    initial_cap: int
    extra_for_gaps: int


class Caps(_Frozen):
    typical: int
    hard_cap: int


class LoopLimits(_Frozen):
    verify_to_search: int
    verify_to_writer: int


class RunLimits(_Frozen):
    sub_questions: int
    chunks_per_sub_question: int = 5
    sources: SourceLimits
    max_pages_fetched: int
    loops: LoopLimits = LoopLimits(verify_to_search=0, verify_to_writer=0)
    tokens: Caps
    llm_calls: Caps
    wall_clock_limit_s: int
    plan_approval: Literal["disabled", "optional", "enabled_by_default"] = "disabled"
    judge_calls: int = Field(default=1, ge=0, le=3)  # evaluation: 1 quick, 2 standard, 3 deep


@cache
def load_modes(path: str) -> dict[str, RunLimits]:
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    return {name: RunLimits.model_validate(spec) for name, spec in raw["modes"].items()}

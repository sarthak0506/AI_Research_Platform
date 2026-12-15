"""`config/evaluation.yaml`: weights, caps, bands and thresholds of the report score (spec §17)."""

from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

METRICS = ("G", "C", "F", "K", "Q", "R", "H", "D")


class Caps(BaseModel):
    model_config = ConfigDict(extra="forbid")
    low_grounding_below: float
    low_grounding_cap: float
    fabricated_citation_cap: float


class Bands(BaseModel):
    model_config = ConfigDict(extra="forbid")
    excellent: float
    good: float
    fair: float


class Thresholds(BaseModel):
    model_config = ConfigDict(extra="forbid")
    entail_tau: float = Field(ge=0, le=1)
    key_section_weight: float = Field(gt=0)
    coverage_min_supported: int = Field(ge=1)
    coverage_min_domains: int = Field(ge=1)
    coverage_weight: float = Field(ge=0, le=1)
    recency_years: int = Field(ge=1)
    flesch_low: float
    flesch_high: float
    hallucination_medium: float
    hallucination_high: float


class Eligibility(BaseModel):
    model_config = ConfigDict(extra="forbid")
    min_grounding: float
    max_unresolved: int


class JudgeConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    alias: str
    max_report_chars: int = Field(ge=2000)


class EvaluationConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int
    weights: dict[str, float]
    pass_at: dict[str, float]
    caps: Caps
    bands: Bands
    thresholds: Thresholds
    eligibility: Eligibility
    judge: JudgeConfig

    @model_validator(mode="after")
    def _check(self) -> "EvaluationConfig":
        for name, table in (("weights", self.weights), ("pass_at", self.pass_at)):
            if set(table) != set(METRICS):
                raise ValueError(f"{name} must name exactly {', '.join(METRICS)}")
        if abs(sum(self.weights.values()) - 1.0) > 1e-9:
            raise ValueError("weights must sum to 1")
        if not self.bands.excellent > self.bands.good > self.bands.fair:
            raise ValueError("bands must be excellent > good > fair")
        return self


def load_evaluation_config(path: str | Path) -> EvaluationConfig:
    return EvaluationConfig.model_validate(yaml.safe_load(Path(path).read_text()))

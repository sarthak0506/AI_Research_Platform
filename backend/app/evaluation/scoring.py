"""The overall score, its gates and bands (spec §17.3).

Overall = 100 x (0.25 G + 0.15 C + 0.10 F + 0.12 K + 0.10 Q + 0.10 R + 0.10 H + 0.08 D),
renormalised over the metrics that could be computed. Gates, in order of severity: a failed
safety gate scores 0; a citation that resolves to no reference caps at 40; G below 0.6 caps at
59. The band is taken from the score rounded to one decimal, the value that is shown.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

from app.evaluation.config import EvaluationConfig

Band = Literal["Excellent", "Good", "Fair", "Low"]
MetricKind = Literal["evidence", "deterministic", "hybrid", "judge"]

LOW_CONFIDENCE = "Low confidence"
JUDGE_SKIPPED = "Judge skipped"
BLOCKED = "Blocked by safety gate"
FABRICATED = "Fabricated citation (bug)"


@dataclass(frozen=True)
class MetricResult:
    name: str  # G, C, F, K, Q, R, H, D
    label: str
    kind: MetricKind
    score: float | None  # None: not computed, see explanation
    explanation: str
    details: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ScoreResult:
    overall: float
    band: Band
    labels: list[str]
    gates: dict[str, Any]


def overall_score(metrics: Mapping[str, float | None], cfg: EvaluationConfig) -> float:
    """100 x the weighted mean of the metrics that have a score (weights renormalised)."""
    available = {k: v for k, v in metrics.items() if v is not None and k in cfg.weights}
    total = sum(cfg.weights[k] for k in available)
    if total == 0:
        return 0.0
    return 100 * sum(cfg.weights[k] * v for k, v in available.items()) / total


def score_band(score: float, cfg: EvaluationConfig) -> Band:
    shown = round(score, 1)
    if shown >= cfg.bands.excellent:
        return "Excellent"
    if shown >= cfg.bands.good:
        return "Good"
    if shown >= cfg.bands.fair:
        return "Fair"
    return "Low"


def apply_gates(
    score: float,
    metrics: Mapping[str, float | None],
    cfg: EvaluationConfig,
    *,
    safety_passed: bool,
    fabricated_citation: bool,
    judge_skipped: bool,
    fallback_models: list[str] | None = None,
) -> ScoreResult:
    labels: list[str] = []
    gates: dict[str, Any] = {"safety_passed": safety_passed}
    if judge_skipped:
        labels.append(JUDGE_SKIPPED)
    if fallback_models:  # spec: no cap, shown in the evaluation notes
        gates["fallback_models"] = fallback_models
    if not safety_passed:
        return ScoreResult(0.0, "Low", [BLOCKED, *labels], gates)
    if fabricated_citation:
        gates["fabricated_citation"] = True
        labels.append(FABRICATED)
        score = min(score, cfg.caps.fabricated_citation_cap)
    grounding = metrics.get("G")
    if grounding is not None and grounding < cfg.caps.low_grounding_below:
        gates["low_grounding_cap"] = cfg.caps.low_grounding_cap
        labels.append(LOW_CONFIDENCE)
        score = min(score, cfg.caps.low_grounding_cap)
    overall = round(score, 1)
    return ScoreResult(overall, score_band(overall, cfg), labels, gates)

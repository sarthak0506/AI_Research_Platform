"""The reuse rule (spec §17.5): which reports the semantic cache and long-term memory may store.
Phase 7 reads ``reports.cache_eligible``; this module decides it."""

from dataclasses import dataclass

from app.evaluation.config import EvaluationConfig


@dataclass(frozen=True)
class EligibilityResult:
    eligible: bool
    reasons: list[str]  # why not; empty when eligible


def cache_eligible(
    *,
    overall: float,
    grounding: float | None,
    safety_passed: bool,
    contradicted: int,
    unresolved: int,
    unresolved_disclosed: bool,
    budget_truncated: bool,
    min_overall: float,
    cfg: EvaluationConfig,
) -> EligibilityResult:
    """Overall >= 75, G >= 0.8, safety passed, no claim contradicted by its own cited evidence,
    at most 2 unresolved claims (all disclosed), not budget-truncated. A fallback model or the
    ``completed_with_warnings`` status does not matter."""
    reasons = []
    if overall < min_overall:
        reasons.append(f"overall {overall} < {min_overall}")
    if grounding is None or grounding < cfg.eligibility.min_grounding:
        reasons.append(f"grounding {grounding} < {cfg.eligibility.min_grounding}")
    if not safety_passed:
        reasons.append("safety gate failed")
    if contradicted:
        reasons.append(f"{contradicted} claim(s) contradicted by their own evidence")
    if unresolved > cfg.eligibility.max_unresolved:
        reasons.append(f"{unresolved} unresolved claims > {cfg.eligibility.max_unresolved}")
    elif unresolved and not unresolved_disclosed:
        reasons.append("unresolved claims not disclosed")
    if budget_truncated:
        reasons.append("budget-truncated")
    return EligibilityResult(not reasons, reasons)

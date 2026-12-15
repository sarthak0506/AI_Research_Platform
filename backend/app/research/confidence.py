"""Claim-level confidence and the LLM check's ambiguous zone (spec §17.4, §5.4 check 5).

``conf = 0.5*p_entail_best + 0.2*min(1, independent_sources/2) + 0.2*mean_credibility
+ 0.1*llm_agreement``; a contradicted claim scores 0. Probability-like inputs are clamped to
[0, 1] and a negative source count to 0 (builder's call: model outputs can stray by float
error and should not crash verification), and the result is rounded to 4 decimal places so
that label boundaries are not missed by float noise (0.7499999 versus 0.75).

Labels: High >= 0.75 with >= 2 independent sources or a tier-1 source (otherwise Medium);
Medium 0.5 to < 0.75; Low 0.3 to < 0.5; Unverified < 0.3.

Claims with ``0.35 <= p_entail < 0.75`` go to the LLM ``verifier`` check, at most
``per_call`` (default 10) claims per call.
"""

import math
from typing import Literal

ConfidenceLabel = Literal["High", "Medium", "Low", "Unverified"]

HIGH = 0.75
MEDIUM = 0.5
LOW = 0.3
HIGH_MIN_SOURCES = 2
AMBIGUOUS_ZONE = (0.35, 0.75)
LLM_CLAIMS_PER_CALL = 10


def _unit(value: float) -> float:
    return min(1.0, max(0.0, float(value)))


def claim_confidence(
    p_entail_best: float,
    independent_sources: int,
    mean_credibility: float,
    llm_agreement: float,
    contradicted: bool,
) -> float:
    """Confidence of one claim in [0, 1] (see the module docstring)."""
    if contradicted:
        return 0.0
    sources = min(1.0, max(0, independent_sources) / HIGH_MIN_SOURCES)
    conf = (
        0.5 * _unit(p_entail_best)
        + 0.2 * sources
        + 0.2 * _unit(mean_credibility)
        + 0.1 * _unit(llm_agreement)
    )
    return round(conf, 4)


def confidence_label(conf: float, independent_sources: int, has_tier1: bool) -> ConfidenceLabel:
    """High / Medium / Low / Unverified; High also needs 2 independent sources or a tier-1 one."""
    if conf >= HIGH and (independent_sources >= HIGH_MIN_SOURCES or has_tier1):
        return "High"
    if conf >= MEDIUM:
        return "Medium"
    if conf >= LOW:
        return "Low"
    return "Unverified"


def needs_llm_check(p_entail: float) -> bool:
    """True inside the ambiguous zone, ``0.35 <= p_entail < 0.75``."""
    low, high = AMBIGUOUS_ZONE
    return low <= p_entail < high


def llm_check_batches(n_claims: int, per_call: int = LLM_CLAIMS_PER_CALL) -> int:
    """Number of batched LLM calls needed to check ``n_claims`` ambiguous claims."""
    if per_call < 1:
        raise ValueError(f"per_call must be >= 1 (got {per_call})")
    if n_claims < 0:
        raise ValueError(f"n_claims must be >= 0 (got {n_claims})")
    return math.ceil(n_claims / per_call)

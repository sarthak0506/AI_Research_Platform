"""Claim verdicts and confidence from verification signals (spec §5.4, §17.4; plan T4.5).

Pure functions: the verifier node gathers the signals (NLI over cited quotes, number checks,
the model's label for ambiguous claims) and this module turns them into a verdict, a confidence
and an issue type. Builder's calls (docs/plan/open-questions.md):

- ``P_CONTRADICT_MIN`` 0.5: a cited quote contradicts the claim when NLI gives at least this and
  entailment stays below the ambiguous zone.
- Without a model check (budget), an ambiguous claim is ``partially_supported`` and its
  ``llm_agreement`` is 0.
- ``llm_agreement`` is 1.0 when NLI alone is confident (>= 0.75), 1.0/0.5/0 for the model's
  supported/partially_supported/other labels.
- ``support_rate`` counts ``supported`` only, over all factual claims.
"""

from dataclasses import dataclass

from app.research.confidence import (
    AMBIGUOUS_ZONE,
    ConfidenceLabel,
    claim_confidence,
    confidence_label,
)

P_CONTRADICT_MIN = 0.5
Verdict = str  # supported | partially_supported | unsupported | contradicted | citation_invalid

LLM_AGREEMENT = {"supported": 1.0, "partially_supported": 0.5}


@dataclass(frozen=True)
class ClaimSignals:
    p_entail: float  # best over the cited premises
    p_contradict: float  # highest over the cited premises
    numbers_ok: bool
    llm_verdict: str | None  # the model's label, when it was asked
    independent_sources: int  # distinct domains among cited findings and their duplicates
    mean_credibility: float
    has_tier1: bool


@dataclass(frozen=True)
class ClaimResult:
    verdict: Verdict
    confidence: float
    label: ConfidenceLabel
    reason: str


def decide(s: ClaimSignals) -> ClaimResult:
    low, high = AMBIGUOUS_ZONE
    if s.llm_verdict == "contradicted" or (s.p_contradict >= P_CONTRADICT_MIN and s.p_entail < low):
        verdict, reason = "contradicted", "the cited evidence says otherwise"
    elif not s.numbers_ok:
        verdict, reason = "unsupported", "numbers differ from the cited quotes"
    elif s.p_entail >= high:
        verdict, reason = "supported", "entailed by a cited quote"
    elif s.llm_verdict is not None:
        verdict, reason = s.llm_verdict, "model check of an ambiguous claim"
    elif s.p_entail >= low:
        verdict, reason = "partially_supported", "ambiguous entailment, not checked further"
    else:
        verdict, reason = "unsupported", "not entailed by the cited quotes"
    if s.p_entail >= high and s.llm_verdict is None:
        agreement = 1.0
    else:
        agreement = LLM_AGREEMENT.get(s.llm_verdict or "", 0.0)
    confidence = claim_confidence(
        s.p_entail,
        s.independent_sources,
        s.mean_credibility,
        agreement,
        contradicted=verdict == "contradicted",
    )
    if verdict == "unsupported":
        confidence = min(confidence, 0.29)  # never labelled above Unverified
    label = confidence_label(confidence, s.independent_sources, s.has_tier1)
    return ClaimResult(verdict, confidence, label, reason)


def issue_type(verdict: Verdict) -> str | None:
    """A sentence its evidence does not support is the writer's to fix (reword, re-cite or drop).
    Missing evidence is a ``research_gap``, raised per sub-question by the coverage check."""
    if verdict in ("supported", "partially_supported", "connective"):
        return None
    return "citation_invalid" if verdict == "citation_invalid" else "writing_issue"

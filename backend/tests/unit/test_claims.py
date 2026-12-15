import pytest
from app.research.claims import ClaimSignals, decide, issue_type


def signals(**kw: object) -> ClaimSignals:
    base: dict[str, object] = {
        "p_entail": 0.9,
        "p_contradict": 0.02,
        "numbers_ok": True,
        "llm_verdict": None,
        "independent_sources": 2,
        "mean_credibility": 0.8,
        "has_tier1": False,
    }
    return ClaimSignals(**(base | kw))  # type: ignore[arg-type]


def test_entailed_claim_is_supported_with_confidence_example() -> None:
    result = decide(signals())
    assert result.verdict == "supported"
    assert result.confidence == pytest.approx(0.91)  # spec §17.4 example
    assert result.label == "High"


def test_contradiction_scores_zero() -> None:
    result = decide(signals(p_entail=0.1, p_contradict=0.8))
    assert (result.verdict, result.confidence, result.label) == ("contradicted", 0.0, "Unverified")


def test_number_mismatch_is_unsupported_even_when_entailed() -> None:
    result = decide(signals(numbers_ok=False))
    assert result.verdict == "unsupported"
    assert result.label == "Unverified"


def test_ambiguous_claim_takes_the_model_label() -> None:
    result = decide(signals(p_entail=0.5, llm_verdict="partially_supported"))
    assert result.verdict == "partially_supported"


def test_ambiguous_claim_without_model_check_is_partial() -> None:
    result = decide(signals(p_entail=0.5))
    assert result.verdict == "partially_supported"
    assert result.confidence == pytest.approx(0.5 * 0.5 + 0.2 + 0.2 * 0.8)


def test_low_entailment_is_unsupported() -> None:
    assert decide(signals(p_entail=0.2)).verdict == "unsupported"


def test_issue_types() -> None:
    assert issue_type("supported") is None
    assert issue_type("partially_supported") is None
    assert issue_type("unsupported") == "writing_issue"
    assert issue_type("contradicted") == "writing_issue"
    assert issue_type("citation_invalid") == "citation_invalid"

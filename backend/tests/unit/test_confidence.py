import pytest
from app.research.confidence import (
    AMBIGUOUS_ZONE,
    claim_confidence,
    confidence_label,
    llm_check_batches,
    needs_llm_check,
)


def test_confidence_example() -> None:
    conf = claim_confidence(
        p_entail_best=0.9,
        independent_sources=2,
        mean_credibility=0.8,
        llm_agreement=1,
        contradicted=False,
    )
    assert conf == pytest.approx(0.91)
    assert confidence_label(conf, independent_sources=2, has_tier1=False) == "High"


def test_source_term_saturates_at_two() -> None:
    one = claim_confidence(0.9, 1, 0.8, 1, contradicted=False)
    assert one == pytest.approx(0.81)
    assert claim_confidence(0.9, 5, 0.8, 1, contradicted=False) == pytest.approx(0.91)
    assert claim_confidence(0.0, 0, 0.0, 0.0, contradicted=False) == 0.0
    assert claim_confidence(1.0, 2, 1.0, 1.0, contradicted=False) == 1.0


def test_inputs_are_clamped() -> None:
    assert claim_confidence(1.0000001, 3, 1.2, 1.0, contradicted=False) == 1.0
    assert claim_confidence(-0.1, -1, -0.5, -1.0, contradicted=False) == 0.0


def test_high_requires_two_sources_or_tier1() -> None:
    assert confidence_label(0.8, independent_sources=1, has_tier1=False) == "Medium"
    assert confidence_label(0.8, independent_sources=1, has_tier1=True) == "High"
    assert confidence_label(0.8, independent_sources=2, has_tier1=False) == "High"
    assert confidence_label(0.75, independent_sources=2, has_tier1=False) == "High"


def test_contradicted_confidence_0() -> None:
    conf = claim_confidence(0.95, 3, 1.0, 1.0, contradicted=True)
    assert conf == 0.0
    assert confidence_label(conf, independent_sources=3, has_tier1=True) == "Unverified"


def test_label_boundaries() -> None:
    def label(conf: float) -> str:
        return confidence_label(conf, independent_sources=2, has_tier1=True)

    assert label(1.0) == "High"
    assert label(0.75) == "High"
    assert label(0.7499) == "Medium"
    assert label(0.5) == "Medium"
    assert label(0.4999) == "Low"
    assert label(0.3) == "Low"
    assert label(0.29) == "Unverified"
    assert label(0.0) == "Unverified"


def test_ambiguous_zone_bounds() -> None:
    assert AMBIGUOUS_ZONE == (0.35, 0.75)
    assert needs_llm_check(0.35)
    assert needs_llm_check(0.5)
    assert needs_llm_check(0.7499)
    assert not needs_llm_check(0.75)
    assert not needs_llm_check(0.34)
    assert not needs_llm_check(0.0)
    assert not needs_llm_check(1.0)


def test_23_ambiguous_claims_use_3_llm_calls() -> None:
    assert llm_check_batches(23) == 3
    assert llm_check_batches(20) == 2
    assert llm_check_batches(1) == 1
    assert llm_check_batches(0) == 0
    assert llm_check_batches(23, per_call=5) == 5
    with pytest.raises(ValueError, match="per_call"):
        llm_check_batches(3, per_call=0)
    with pytest.raises(ValueError, match="n_claims"):
        llm_check_batches(-1)

"""Evaluation: the overall formula, gates, bands, metrics and the reuse rule (spec §17)."""

from pathlib import Path

import pytest
from app.evaluation.config import EvaluationConfig, load_evaluation_config
from app.evaluation.eligibility import cache_eligible
from app.evaluation.metrics import (
    ClaimView,
    SourceView,
    citation_correctness,
    citation_markers,
    completeness,
    coverage,
    factual_consistency,
    grounding_score,
    hallucination_risk,
    readability_structure,
    source_quality,
)
from app.evaluation.readability import flesch_band, flesch_reading_ease, syllables
from app.evaluation.scoring import (
    BLOCKED,
    FABRICATED,
    JUDGE_SKIPPED,
    LOW_CONFIDENCE,
    apply_gates,
    overall_score,
    score_band,
)
from app.reports.sections import SECTIONS

CONFIG = next(
    p / "evaluation.yaml"
    for p in (Path("/app/config"), Path(__file__).resolve().parents[3] / "config")
    if (p / "evaluation.yaml").exists()
)
WORKED = {"G": 0.84, "C": 0.93, "F": 0.90, "K": 0.72, "Q": 0.76, "R": 0.82, "H": 0.80, "D": 0.85}


@pytest.fixture(scope="module")
def cfg() -> EvaluationConfig:
    return load_evaluation_config(CONFIG)


def _gates(cfg: EvaluationConfig, metrics: dict[str, float | None], **kw: bool):  # type: ignore[no-untyped-def]
    args = {"safety_passed": True, "fabricated_citation": False, "judge_skipped": False} | kw
    return apply_gates(overall_score(metrics, cfg), metrics, cfg, **args)


def test_weights_sum_to_1(cfg: EvaluationConfig) -> None:
    assert sum(cfg.weights.values()) == pytest.approx(1.0)
    bad = cfg.model_dump() | {"weights": {**cfg.weights, "G": 0.3}}
    with pytest.raises(ValueError, match="sum to 1"):
        EvaluationConfig.model_validate(bad)


def test_worked_example_scores_83_good(cfg: EvaluationConfig) -> None:
    # the plan's 83.29 was an arithmetic slip: the weighted sum is 0.8319
    result = _gates(cfg, WORKED)
    assert result.overall == 83.2
    assert result.band == "Good"
    assert result.labels == []


def test_judge_skipped_renormalises(cfg: EvaluationConfig) -> None:
    metrics = WORKED | {"R": None, "H": None, "K": 0.8}
    assert overall_score(metrics, cfg) == pytest.approx(84.94, abs=0.01)
    result = _gates(cfg, metrics, judge_skipped=True)
    assert result.overall == 84.9
    assert result.labels == [JUDGE_SKIPPED]


def test_g_below_0_6_caps_at_59(cfg: EvaluationConfig) -> None:
    result = _gates(cfg, WORKED | {"G": 0.59})
    assert result.overall == 59
    assert result.band == "Low"
    assert LOW_CONFIDENCE in result.labels


def test_fabricated_citation_caps_at_40(cfg: EvaluationConfig) -> None:
    result = _gates(cfg, WORKED, fabricated_citation=True)
    assert result.overall == 40
    assert FABRICATED in result.labels
    assert result.gates["fabricated_citation"] is True


def test_safety_failure_scores_0(cfg: EvaluationConfig) -> None:
    result = _gates(cfg, WORKED, safety_passed=False)
    assert (result.overall, result.band) == (0.0, "Low")
    assert result.labels[0] == BLOCKED


@pytest.mark.parametrize(
    ("score", "band"),
    [
        (85, "Excellent"),
        (84, "Good"),
        (84.96, "Excellent"),
        (84.94, "Good"),
        (84.94 - 0.1, "Good"),
        (70, "Good"),
        (69, "Fair"),
        (60, "Fair"),
        (59, "Low"),
        (59.96, "Fair"),
    ],
)
def test_band_boundaries(cfg: EvaluationConfig, score: float, band: str) -> None:
    assert score_band(score, cfg) == band  # banded on the shown value (one decimal)


def test_fallback_model_adds_note_without_cap(cfg: EvaluationConfig) -> None:
    result = apply_gates(
        83.19,
        WORKED,
        cfg,
        safety_passed=True,
        fabricated_citation=False,
        judge_skipped=False,
        fallback_models=["gemini/gemma-4-31b-it"],
    )
    assert result.overall == 83.2
    assert result.gates["fallback_models"] == ["gemini/gemma-4-31b-it"]


# --- metrics -------------------------------------------------------------------------------


def _claim(verdict: str, section: str = "detailed_analysis", **kw: object) -> ClaimView:
    return ClaimView(claim_id=f"c-{verdict}-{section}", section=section, verdict=verdict, **kw)  # type: ignore[arg-type]


def test_grounding_example(cfg: EvaluationConfig) -> None:
    claims = [
        _claim("supported"),
        _claim("partially_supported"),
        _claim("contradicted"),
        _claim("supported", "key_findings"),
    ]
    result = grounding_score(claims, cfg)
    assert result.score == pytest.approx(2.5 / 4.5, abs=1e-4)  # 0.556


def test_grounding_all_contradicted_floors_at_0(cfg: EvaluationConfig) -> None:
    assert grounding_score([_claim("contradicted")] * 3, cfg).score == 0.0
    assert grounding_score([], cfg).score is None


def test_citation_correctness_example(cfg: EvaluationConfig) -> None:
    markers = list(range(1, 11))  # 10 markers, [10] resolves to nothing
    claims = [_claim("supported", quotes=("q",), p_entail=0.9 if i < 8 else 0.2) for i in range(10)]
    result, fabricated = citation_correctness(markers, set(range(1, 10)), claims, cfg)
    assert result.score == pytest.approx(0.85)
    assert fabricated is True
    assert result.details["unresolved"] == [10]


def test_citation_markers_ignore_reference_list() -> None:
    md = "# T\n\nA [1]. B [2][3].\n\n## References\n\n1. [x](https://a.example) [4]\n"
    assert citation_markers(md) == [1, 2, 3]


def test_report_without_citations_scores_0(cfg: EvaluationConfig) -> None:
    result, fabricated = citation_correctness([], set(), [], cfg)
    assert (result.score, fabricated) == (0.0, False)


def test_factual_consistency_lakh_matches_100000() -> None:
    claims = [
        _claim(
            "supported",
            text="About 1 lakh jobs were added in 2024.",
            quotes=("100,000 jobs in 2024",),
        ),
        _claim("supported", text="Wages rose 12%.", quotes=("wages rose 15%",)),
    ]
    result = factual_consistency(claims)
    assert result.score == pytest.approx(2 / 3, abs=1e-4)  # 1 lakh and 2024 match; 12% does not
    assert result.details == {"matched": 2, "total": 3}
    assert factual_consistency([_claim("supported", text="No numbers here.")]).score is None


def test_completeness_hybrid(cfg: EvaluationConfig) -> None:
    result = completeness(0.8, {"covered": 4, "sub_questions": 5}, 0.6, cfg)
    assert result.score == pytest.approx(0.72)
    assert completeness(0.8, {"covered": 4, "sub_questions": 5}, None, cfg).score == 0.8


def test_coverage_needs_two_claims_from_two_domains(cfg: EvaluationConfig) -> None:
    claims = [
        _claim("supported", sub_questions=frozenset({"s1"}), domains=frozenset({"a.in"})),
        _claim(
            "supported",
            "key_findings",
            sub_questions=frozenset({"s1"}),
            domains=frozenset({"b.org"}),
        ),
        _claim("supported", sub_questions=frozenset({"s2"}), domains=frozenset({"a.in"})),
        _claim("unsupported", sub_questions=frozenset({"s2"}), domains=frozenset({"c.com"})),
    ]
    score, details = coverage(["s1", "s2"], claims, cfg)
    assert score == 0.5
    assert details == {"covered": 1, "sub_questions": 2}


def test_source_quality_example(cfg: EvaluationConfig) -> None:
    sources = [
        SourceView("a.gov.in", 1.0, 2025),
        SourceView("b.org", 0.8, 2024),
        SourceView("c.com", 0.6, 2023),
        SourceView("d.in", 0.8, 2015),
        SourceView("d.in", 0.8, 2012),
    ]
    result = source_quality(sources, 2026, cfg)  # credibility 0.8, diversity 0.8, recency 0.6
    assert result.score == pytest.approx(0.75)
    undated = source_quality([SourceView("a.in", 0.6, None)], 2026, cfg)
    assert undated.score == pytest.approx((0.5 * 0.6 + 0.25) / 0.75, abs=1e-4)


@pytest.mark.parametrize(
    ("supported", "total", "value", "band"),
    [(42, 46, 0.087, "Low"), (90, 100, 0.10, "Medium"), (74, 100, 0.26, "High")],
)
def test_hallucination_risk_bands(
    cfg: EvaluationConfig, supported: int, total: int, value: float, band: str
) -> None:
    claims = [_claim("supported")] * supported + [_claim("unsupported")] * (total - supported)
    risk = hallucination_risk(claims, cfg)
    assert risk.value == pytest.approx(value, abs=1e-3)
    assert risk.band == band


def test_number_mismatch_is_not_strictly_supported(cfg: EvaluationConfig) -> None:
    risk = hallucination_risk([_claim("supported", numbers_ok=False), _claim("supported")], cfg)
    assert risk.value == 0.5


def _sections(skip: str | None = None) -> list[dict[str, object]]:
    text = "Rooftop solar capacity in India grew quickly in 2024. Households cite lower prices."
    out: list[dict[str, object]] = []
    for key, heading in SECTIONS:
        claim = {
            "text": "Not written: the writer did not produce this section." if key == skip else text
        }
        blocks = [] if key == "references" else [{"type": "paragraph", "claims": [claim]}]
        out.append({"key": key, "heading": heading, "blocks": blocks})
    return out


def test_missing_section_lowers_structure(cfg: EvaluationConfig) -> None:
    full = readability_structure(_sections(), "# T\n", 3, cfg)
    missing = readability_structure(_sections("challenges"), "# T\n", 3, cfg)
    assert full.details["sections_written"] == 13
    assert missing.details["missing"] == ["challenges"]
    assert missing.score is not None
    assert full.score is not None
    assert missing.score < full.score
    no_refs = readability_structure(_sections(), "# T\n", 0, cfg)
    assert "references" in no_refs.details["missing"]


def test_malformed_table_lowers_structure(cfg: EvaluationConfig) -> None:
    good = "| a | b |\n|---|---|\n| 1 | 2 |\n"
    bad = "| a | b |\n| 1 | 2 | 3 |\n"
    assert readability_structure(_sections(), good, 3, cfg).details["bad_tables"] == 0
    assert readability_structure(_sections(), bad, 3, cfg).details["bad_tables"] == 1


def test_flesch() -> None:
    assert syllables("the") == 1
    assert syllables("research") == 2
    assert syllables("generative") == 4
    simple = flesch_reading_ease("The cat sat on the mat. The dog ran.")
    dense = flesch_reading_ease(
        "Institutional heterogeneity substantially complicates comparative macroeconomic "
        "evaluation of employment elasticities."
    )
    assert simple is not None
    assert dense is not None
    assert simple > 80 > 30 > dense
    assert flesch_reading_ease("") is None
    assert flesch_band(45, 30, 60) == 1.0
    assert flesch_band(15, 30, 60) == 0.5
    assert flesch_band(80, 30, 60) == 0.5


# --- reuse rule ----------------------------------------------------------------------------


def _eligible(cfg: EvaluationConfig, **kw: object):  # type: ignore[no-untyped-def]
    args: dict[str, object] = {
        "overall": 75.0,
        "grounding": 0.8,
        "safety_passed": True,
        "contradicted": 0,
        "unresolved": 0,
        "unresolved_disclosed": True,
        "budget_truncated": False,
        "min_overall": 75.0,
    } | kw
    return cache_eligible(cfg=cfg, **args)  # type: ignore[arg-type]


def test_eligible_at_75_and_g_0_8(cfg: EvaluationConfig) -> None:
    assert _eligible(cfg).eligible


def test_not_eligible_at_74_9(cfg: EvaluationConfig) -> None:
    assert not _eligible(cfg, overall=74.9).eligible


def test_not_eligible_g_0_79(cfg: EvaluationConfig) -> None:
    result = _eligible(cfg, grounding=0.79)
    assert not result.eligible
    assert result.reasons == ["grounding 0.79 < 0.8"]


def test_three_unresolved_not_eligible(cfg: EvaluationConfig) -> None:
    assert _eligible(cfg, unresolved=2).eligible
    assert not _eligible(cfg, unresolved=3).eligible
    assert not _eligible(cfg, unresolved=1, unresolved_disclosed=False).eligible


def test_budget_truncated_not_eligible(cfg: EvaluationConfig) -> None:
    assert not _eligible(cfg, budget_truncated=True).eligible
    assert not _eligible(cfg, contradicted=1).eligible
    assert not _eligible(cfg, safety_passed=False).eligible

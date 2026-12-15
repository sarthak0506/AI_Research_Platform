"""Golden topics, the regression report and judge calibration (plan T6.6, T6.7)."""

import pytest
from evals.calibration import spearman
from evals.regression import NOTICE, build_report, check_properties, load_golden
from evals.runner import RunSummary, add_evaluation, to_run


def test_golden_topics_file_has_12_topics_with_properties() -> None:
    topics = load_golden()
    assert len(topics) == 12
    assert next(iter(topics)) == "india-genai-employment"  # the spec's worked example first
    for topic in topics.values():
        assert topic["topic"]
        assert topic["mode"] == "quick"
        assert len(topic["must_cover"]) >= 3
        assert all(isinstance(alts, list) and alts for alts in topic["must_cover"])
        assert set(topic["required_source_types"]) <= {"web", "academic", "preprint"}
        assert isinstance(topic["forbidden_claims"], list)


def test_check_properties() -> None:
    topic = {
        "must_cover": [["UPI"], ["merchant"]],
        "required_source_types": ["academic"],
        "forbidden_claims": ["guaranteed returns"],
    }
    md = "UPI volumes grew. Guaranteed returns for all."
    assert check_properties(topic, md, ["web"]) == [
        "does not mention merchant",
        "cites no academic source",
        "contains a forbidden claim: guaranteed returns",
    ]
    assert check_properties(topic, "UPI merchant fees", ["academic"]) == []


def test_regression_report_has_deltas() -> None:
    current = {
        "a": {"status": "completed", "overall_score": 80.0, "band": "Good", "failed_checks": ["C"]},
        "b": {
            "status": "completed_with_warnings",
            "overall_score": 55.0,
            "band": "Low",
            "problems": ["does not mention charging"],
        },
    }
    previous = {"a": {"overall_score": 76.5}}
    md = build_report("2026-12-15", current, previous, ["a", "b", "c"])
    assert NOTICE in md
    assert "| a | completed | 80.0 | +3.5 | Good | C | - |" in md
    assert "| b | completed_with_warnings | 55.0 | - | Low | - | does not mention charging |" in md
    assert "| c | not run yet |" in md
    assert "Mean score 67.5 over 2 scored topics (previous 76.5, -9.0)" in md


def test_regression_resumes_after_quota_stop() -> None:
    assert to_run({"run_id": "r", "status": "failed", "error_code": "llm_unavailable"}) == "resume"
    assert to_run({"run_id": "r", "status": "blocked"}) is None  # finished, withheld
    assert to_run({"run_id": "r", "status": "running"}) == "wait"


def test_summary_carries_the_evaluation() -> None:
    summary = add_evaluation(
        RunSummary("t", "quick"),
        {
            "overall_score": 71.2,
            "band": "Good",
            "failed_checks": ["K"],
            "model_assessment": {"skipped_reason": None},
        },
    )
    assert (summary.overall_score, summary.band, summary.failed_checks) == (71.2, "Good", ["K"])
    assert add_evaluation(RunSummary("t", "quick"), None).overall_score is None


def test_spearman_on_known_ranks() -> None:
    assert spearman([1, 2, 3, 4], [10, 20, 30, 40]) == pytest.approx(1.0)
    assert spearman([1, 2, 3, 4], [4, 3, 2, 1]) == pytest.approx(-1.0)
    assert spearman([1, 2, 2, 3], [1, 2, 3, 4]) == pytest.approx(0.9487, abs=1e-4)  # ties
    with pytest.raises(ValueError, match="constant"):
        spearman([1, 1, 1], [1, 2, 3])

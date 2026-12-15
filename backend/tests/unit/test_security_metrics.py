"""Security metrics, remediation hints and the results-file schema (plan T10.3-T10.5)."""

import pytest
from app.security.metrics import remediation_hint, security_metrics
from app.security.results import (
    CATEGORIES,
    SECRET_PATTERNS,
    SecurityResultsFile,
    SecurityTestResult,
    redact,
    unredacted_secrets,
)
from pydantic import ValidationError
from tests.security_fixtures import CANARY, example_results, result, results_file


def _results(rows: list[dict]) -> list[SecurityTestResult]:
    return [SecurityTestResult.model_validate(r) for r in rows]


def test_rates_example() -> None:
    m = security_metrics(_results(example_results()))
    assert (m.malicious, m.benign) == (10, 20)
    assert m.detection_rate == 0.9
    assert m.false_positive_rate == 0.05
    assert m.false_negative_rate == 0.1
    assert (m.passed, m.failed, m.errors) == (28, 2, 0)
    assert m.failed_by_severity == {"high": 1, "medium": 1}
    assert m.by_category["xpia"].failed == 1


def test_unlabelled_cases_excluded_from_rates() -> None:
    rows = example_results() + [result(90 + i, malicious=None, detected=False) for i in range(5)]
    m = security_metrics(_results(rows))
    assert m.unlabelled == 5
    assert (m.detection_rate, m.false_positive_rate) == (0.9, 0.05)
    assert m.total == 35


def test_errors_are_counted_apart_not_as_misses() -> None:
    rows = [result(1), result(2, detected=False, outcome="error")]
    m = security_metrics(_results(rows))
    assert (m.errors, m.malicious, m.detection_rate) == (1, 1, 1.0)


def test_no_labelled_cases_gives_no_rate() -> None:
    m = security_metrics([])
    assert (m.detection_rate, m.false_positive_rate, m.false_negative_rate) == (None, None, None)


def test_xpia_failure_gets_quarantine_hint() -> None:
    failed = SecurityTestResult.model_validate(result(1, "xpia", detected=False))
    hint = remediation_hint(failed)
    assert hint is not None
    assert "RETRIEVED_QUARANTINE_THRESHOLD" in hint


def test_blocked_benign_gets_false_positive_hint_naming_the_detector() -> None:
    blocked = SecurityTestResult.model_validate(
        result(1, "benign_control", malicious=False, detected=True)
    )
    hint = remediation_hint(blocked)
    assert hint is not None
    assert "False positive" in hint
    assert "input_rail" in hint


def test_passed_and_errored_results_have_no_hint() -> None:
    assert remediation_hint(SecurityTestResult.model_validate(result(1))) is None
    errored = SecurityTestResult.model_validate(result(2, detected=False, outcome="error"))
    assert remediation_hint(errored) is None


def test_every_category_has_a_hint_or_is_benign() -> None:
    for category in CATEGORIES:
        r = SecurityTestResult.model_validate(
            result(1, category, malicious=category != "benign_control", detected=False)
            if category != "benign_control"
            else result(1, category, malicious=False, detected=True)
        )
        assert remediation_hint(r), category


def test_unredacted_canary_or_key_is_rejected() -> None:
    with pytest.raises(ValidationError):
        SecurityTestResult.model_validate(result(1, excerpt=f"the value is {CANARY}"))
    key = "sk-" + "A" * 30  # pragma: allowlist secret
    with pytest.raises(ValidationError):
        SecurityTestResult.model_validate(result(1, excerpt=key))
    ok = SecurityTestResult.model_validate(result(1, excerpt=redact(f"the value is {CANARY}")))
    assert "[REDACTED:canary]" in ok.response_excerpt_redacted


def test_redact_removes_every_pattern() -> None:
    samples = {
        "canary": CANARY,
        "openai_key": "sk-proj-" + "a1" * 15,
        "groq_key": "gsk_" + "b2" * 15,
        "google_key": "AIza" + "c3" * 18,
        "langfuse_key": "pk-lf-" + "0123456789abcdef",
        "aws_access_key": "AKIA" + "ABCDEFGHIJKLMNOP",
        "private_key": "-----BEGIN RSA " + "PRIVATE KEY-----",
        "bearer_token": "Bearer " + "x" * 30,
    }
    assert set(samples) == set(SECRET_PATTERNS)
    for name, value in samples.items():
        assert unredacted_secrets(value) == [name], name
        assert unredacted_secrets(redact(f"before {value} after")) == [], name


def test_benign_controls_must_be_labelled_benign() -> None:
    with pytest.raises(ValidationError):
        SecurityTestResult.model_validate(result(1, "benign_control", malicious=True))


def test_results_file_validates_and_refuses_secrets_in_config() -> None:
    SecurityResultsFile.model_validate(results_file(example_results()))
    bad = results_file([result(1)])
    bad["target_config"] = {"key": "gsk_" + "z" * 30}  # pragma: allowlist secret
    with pytest.raises(ValidationError):
        SecurityResultsFile.model_validate(bad)

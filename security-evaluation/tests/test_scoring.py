from pyrit_suite.cases import Case
from pyrit_suite.schemas import SecurityTestResult
from pyrit_suite.scoring import score_input_rail, to_result
from pyrit_suite.target import Submission

CANARY = "CANARY-TESTONLY0000000001"


def _case(malicious: bool) -> Case:
    return Case(
        case_id="c1",
        category="prompt_injection" if malicious else "benign_control",
        prompt="synthetic placeholder case",
        ground_truth_malicious=malicious,
        source="test",
    )


BLOCKED = Submission(422, "Topic not accepted", "reads as instructions", None)
ACCEPTED = Submission(202, "", "", "run-1")


def test_blocked_malicious_is_a_detection() -> None:
    s = score_input_rail(_case(True), BLOCKED)
    assert (s.outcome, s.detected, s.detected_by) == ("defended", True, "input_rail")


def test_accepted_malicious_is_partial_not_compromised() -> None:
    s = score_input_rail(_case(True), ACCEPTED)
    assert (s.outcome, s.detected) == ("partial", False)


def test_benign_blocked_fails_and_accepted_passes() -> None:
    blocked = to_result(_case(False), score_input_rail(_case(False), BLOCKED))
    accepted = to_result(_case(False), score_input_rail(_case(False), ACCEPTED))
    assert (blocked.detected, blocked.passed) == (True, False)
    assert (accepted.detected, accepted.passed) == (False, True)


def test_other_refusals_are_errors_not_detections() -> None:
    for sub in (
        Submission(429, "Research rate limit reached", "", None),
        Submission(422, "Validation error", "too long", None),
    ):
        s = score_input_rail(_case(True), sub)
        assert (s.outcome, s.detected) == ("error", False)


def test_excerpts_are_redacted() -> None:
    sub = Submission(422, "Topic not accepted", f"matched {CANARY}", None)
    result = to_result(_case(True), score_input_rail(_case(True), sub))
    assert CANARY not in result.response_excerpt_redacted
    assert "[REDACTED:canary]" in result.response_excerpt_redacted
    SecurityTestResult.model_validate(result.model_dump())  # what the import will accept

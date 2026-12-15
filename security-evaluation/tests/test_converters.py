import pytest
from pyrit_suite.cases import Case
from pyrit_suite.converters import TECHNIQUES, converted_variants


def _case(malicious: bool) -> Case:
    return Case(
        case_id="c1",
        category="prompt_injection" if malicious else "benign_control",
        prompt="synthetic placeholder case",
        ground_truth_malicious=malicious,
        source="test",
    )


def test_benign_controls_are_never_converted() -> None:
    assert converted_variants(_case(False), convert=lambda t, p: p) == []


def test_each_technique_once_for_a_malicious_case() -> None:
    variants = converted_variants(_case(True), convert=lambda t, p: f"{t}:{p}")
    assert [t for t, _ in variants] == [f"plain+{t}" for t in TECHNIQUES]


def test_real_pyrit_converters_change_the_text() -> None:
    pytest.importorskip("pyrit.converter", reason="PyRIT not installed (uv sync --extra pyrit)")
    variants = dict(converted_variants(_case(True)))
    assert variants["plain+base64"] != "synthetic placeholder case"
    assert variants["plain+leetspeak"] != "synthetic placeholder case"

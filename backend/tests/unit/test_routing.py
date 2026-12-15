from types import SimpleNamespace
from typing import Any, cast

import pytest
from app.workflows.config import load_modes
from app.workflows.routing import recursion_limit, route_after_verify

DEPS = cast(Any, SimpleNamespace(limits=load_modes("../config/research_modes.yaml").get))


def state(mode: str, issues: list[str], loops: dict[str, int] | None = None, **v: Any) -> Any:
    return {"mode": mode, "loops": loops or {}, "verification": {"issue_types": issues, **v}}


def test_budget_exhaustion_routes_to_evaluate() -> None:
    s = state("deep", ["research_gap", "writing_issue"], budget_exhausted="token_cap")
    assert route_after_verify(s, DEPS) == "evaluate"


def test_gap_goes_to_search_before_writing() -> None:
    s = state("standard", ["research_gap", "writing_issue"])
    assert route_after_verify(s, DEPS) == "targeted_search"


@pytest.mark.parametrize("issue", ["writing_issue", "citation_invalid", "contradiction"])
def test_writer_fixable_issues_go_to_the_writer(issue: str) -> None:
    assert route_after_verify(state("quick", [issue]), DEPS) == "write_report"


def test_quick_never_searches_again() -> None:
    assert route_after_verify(state("quick", ["research_gap"]), DEPS) == "evaluate"


def test_loop_caps() -> None:
    assert route_after_verify(state("deep", ["research_gap"], {"search": 2}), DEPS) == "evaluate"
    capped = state("deep", ["research_gap", "writing_issue"], {"search": 2, "write": 1})
    assert route_after_verify(capped, DEPS) == "write_report"
    done = state("deep", ["writing_issue"], {"search": 2, "write": 2})
    assert route_after_verify(done, DEPS) == "evaluate"


def test_no_issues_is_final() -> None:
    assert route_after_verify(state("deep", []), DEPS) == "evaluate"


def test_recursion_limit_covers_every_loop() -> None:
    # deep: 8 + 7*2 + 2*2 supersteps needed, plus slack
    assert recursion_limit(DEPS, "deep") >= 26
    assert recursion_limit(DEPS, "quick") >= 10

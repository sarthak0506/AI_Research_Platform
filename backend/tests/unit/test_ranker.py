from types import SimpleNamespace
from typing import Any, cast

from app.agents.ranker import select_round_robin, source_cap
from app.research.mmr import Candidate
from app.workflows.config import load_modes


def cand(source_id: str, domain: str) -> Candidate:
    return Candidate(source_id, domain, relevance=0.8, credibility=0.5, vector=[1.0, 0.0])


def test_round_robin_respects_run_wide_domain_cap() -> None:
    ordered = {
        "sq1": [cand("a1", "a.org"), cand("a2", "www.a.org"), cand("a3", "a.org")],
        "sq2": [cand("a4", "a.org"), cand("b1", "b.org")],
    }
    picked = select_round_robin(ordered, cap=10, max_per_domain=2)
    assert list(picked) == ["a1", "a4", "b1"]  # a2 and a3 would be a third a.org source


def test_round_robin_gives_each_sub_question_a_turn() -> None:
    ordered = {"sq1": [cand("x1", "x.org"), cand("x2", "y.org")], "sq2": [cand("z1", "z.org")]}
    assert list(select_round_robin(ordered, cap=2, max_per_domain=2)) == ["x1", "z1"]


def test_gap_loop_allows_extra_sources() -> None:
    deps = cast(Any, SimpleNamespace(limits=load_modes("../config/research_modes.yaml").get))
    assert source_cap(deps, cast(Any, {"mode": "standard"})) == 12
    assert source_cap(deps, cast(Any, {"mode": "standard", "loops": {"search": 1}})) == 14
    assert source_cap(deps, cast(Any, {"mode": "quick", "loops": {"search": 1}})) == 6

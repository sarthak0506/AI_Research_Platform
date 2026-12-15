from collections import Counter
from pathlib import Path

import pytest
from app.research.mmr import Candidate, cosine, mmr_select
from app.workflows.config import load_modes


def _cand(
    source_id: str,
    domain: str,
    relevance: float,
    vector: list[float],
    credibility: float = 0.8,
) -> Candidate:
    return Candidate(source_id, domain, relevance, credibility, vector)


def _spread(n: int, domains: int) -> list[Candidate]:
    """``n`` mutually orthogonal candidates over ``domains`` domains (round-robin)."""
    return [
        _cand(f"s{i:02d}", f"d{i % domains}.org", 1.0 - i / 100, [float(i == j) for j in range(n)])
        for i in range(n)
    ]


def test_mmr_respects_max_per_domain() -> None:
    candidates = [
        *[_cand(f"a{i}", "a.com", 0.95 - i / 100, [1.0, i / 10, 0.0]) for i in range(6)],
        *[_cand(f"b{i}", "b.com", 0.6 - i / 100, [0.0, 1.0, i / 10]) for i in range(3)],
        *[_cand(f"c{i}", "www.C.com", 0.5 - i / 100, [i / 10, 0.0, 1.0]) for i in range(3)],
    ]
    picked = mmr_select(candidates, k=6)
    assert len(picked) == 6
    assert max(Counter(c.domain.lower().removeprefix("www.") for c in picked).values()) == 2

    # asking for more than the domains allow returns fewer, never a third from one domain
    assert len(mmr_select(candidates, k=10)) == 6
    assert len(mmr_select(candidates, k=10, max_per_domain=3)) == 9


def test_mmr_prefers_diverse_over_near_duplicate() -> None:
    top = _cand("top", "a.org", 0.90, [1.0, 0.0])
    near_duplicate = _cand("dup", "b.org", 0.88, [0.999, 0.01])
    different = _cand("other", "c.org", 0.80, [0.0, 1.0])
    picked = mmr_select([near_duplicate, different, top], k=2)
    assert [c.source_id for c in picked] == ["top", "other"]
    # with lambda_ = 1 MMR is pure relevance ranking
    picked = mmr_select([near_duplicate, different, top], k=2, lambda_=1.0)
    assert [c.source_id for c in picked] == ["top", "dup"]


def test_gap_loop_allows_extra_sources(repo_root: Path) -> None:
    standard = load_modes(str(repo_root / "config/research_modes.yaml"))["standard"].sources
    assert (standard.initial_cap, standard.extra_for_gaps) == (12, 2)
    candidates = _spread(30, domains=15)

    initial = mmr_select(candidates, k=standard.initial_cap)
    assert len(initial) == 12
    with_gaps = mmr_select(candidates, k=standard.initial_cap + standard.extra_for_gaps)
    assert len(with_gaps) == 14  # 12 + 2, although 30 candidates are available
    assert with_gaps[:12] == initial  # the gap loop only adds; the first 12 are unchanged


def test_quality_weight_mixes_in_credibility() -> None:
    relevant = _cand("relevant", "a.org", 0.9, [1.0, 0.0], credibility=0.1)
    credible = _cand("credible", "b.org", 0.7, [0.0, 1.0], credibility=1.0)
    # query term: 0.7*0.9 + 0.3*0.1 = 0.66 versus 0.7*0.7 + 0.3*1.0 = 0.79
    assert mmr_select([relevant, credible], k=1)[0].source_id == "credible"
    assert mmr_select([relevant, credible], k=1, quality_weight=0.0)[0].source_id == "relevant"


def test_tie_break_by_source_id() -> None:
    twins = [_cand(sid, f"{sid}.org", 0.5, [1.0, 1.0]) for sid in ("s3", "s1", "s2")]
    assert [c.source_id for c in mmr_select(twins, k=3)] == ["s1", "s2", "s3"]
    assert mmr_select(list(reversed(twins)), k=3) == mmr_select(twins, k=3)


def test_edge_cases_and_validation() -> None:
    assert mmr_select([], k=5) == []
    assert mmr_select(_spread(3, 3), k=0) == []
    with pytest.raises(ValueError, match="k"):
        mmr_select(_spread(3, 3), k=-1)
    with pytest.raises(ValueError, match="lambda_"):
        mmr_select(_spread(3, 3), k=1, lambda_=1.5)
    with pytest.raises(ValueError, match="max_per_domain"):
        mmr_select(_spread(3, 3), k=1, max_per_domain=0)
    with pytest.raises(ValueError, match="quality_weight"):
        mmr_select(_spread(3, 3), k=1, quality_weight=-0.1)


def test_cosine() -> None:
    assert cosine([1.0, 0.0], [1.0, 0.0]) == pytest.approx(1.0)
    assert cosine([1.0, 0.0], [0.0, 2.0]) == 0.0
    assert cosine([1.0, 1.0], [-1.0, -1.0]) == pytest.approx(-1.0)
    assert cosine([0.0, 0.0], [1.0, 0.0]) == 0.0  # a zero vector is similar to nothing
    with pytest.raises(ValueError, match="length"):
        cosine([1.0], [1.0, 0.0])

import math

import pytest
from app.research.conflicts import (
    FindingLite,
    ambiguous_pairs,
    cluster_near_duplicates,
    coverage,
    numeric_conflicts,
)


def _f(
    finding_id: str,
    statement: str,
    vector: list[float],
    *,
    domain: str = "a.org",
    credibility: float = 0.5,
    sq_id: str = "sq-1",
) -> FindingLite:
    return FindingLite(
        finding_id=finding_id,
        sq_id=sq_id,
        source_id=f"S-{finding_id}",
        domain=domain,
        statement=statement,
        quote=statement,
        kind="statistic",
        vector=vector,
        credibility=credibility,
    )


def _angle(degrees: float) -> list[float]:
    """A unit vector; the cosine between two of them is cos(difference of angles)."""
    rad = math.radians(degrees)
    return [math.cos(rad), math.sin(rad), 0.0]


def test_duplicates_clustered_best_sourced_kept() -> None:
    findings = [
        _f("f1", "Unemployment was 7.2% in 2023", _angle(0), credibility=0.6),
        _f("f2", "Unemployment stood at 7.2% in 2023", _angle(5), credibility=0.9),
        _f("f3", "The unemployment rate was 7.2% in 2023", _angle(10), credibility=0.9),
        _f("f4", "Female labour force participation rose", [0.0, 0.0, 1.0], credibility=1.0),
    ]
    expected = {"f1": "f2", "f2": "f2", "f3": "f2", "f4": "f4"}  # f2 vs f3: tie broken by id
    assert cluster_near_duplicates(findings) == expected
    for order in ([3, 2, 1, 0], [2, 0, 3, 1]):
        assert cluster_near_duplicates([findings[i] for i in order]) == expected


def test_clusters_are_single_link() -> None:
    # a~b and b~c are near-duplicates (cos 20 deg = 0.94); a~c (cos 40 deg = 0.77) is not
    findings = [
        _f("a", "x", _angle(0)),
        _f("b", "x", _angle(20)),
        _f("c", "x", _angle(40), credibility=0.7),
    ]
    assert cluster_near_duplicates(findings) == {"a": "c", "b": "c", "c": "c"}
    assert cluster_near_duplicates(findings, threshold=0.99) == {"a": "a", "b": "b", "c": "c"}
    assert cluster_near_duplicates([]) == {}
    with pytest.raises(ValueError, match="duplicate finding_id"):
        cluster_near_duplicates([_f("a", "x", _angle(0)), _f("a", "y", _angle(90))])


def test_numeric_conflict_detected_without_llm() -> None:
    findings = [
        _f("a", "India's unemployment rate was 7.2% in 2023", _angle(0)),
        _f("b", "The unemployment rate in India was 4.1% in 2023", _angle(8), domain="b.org"),
        _f("c", "Unemployment in India stood at 7.0% in 2023", _angle(12), domain="c.org"),
        # another year: a trend, not a conflict
        _f("d", "India's unemployment rate was 4.1% in 2019", _angle(6)),
        # another place: a different metric, not a conflict
        _f("e", "Kerala's unemployment rate was 4.1% in 2023", _angle(4)),
        # not similar enough to compare
        _f("f", "India's unemployment rate was 9.9% in 2023", _angle(60)),
    ]
    conflicts = numeric_conflicts(findings)
    assert [(a, b) for a, b, _ in conflicts] == [("a", "b"), ("b", "c")]
    assert conflicts[0][2] == "different values: 7.2% vs 4.1%"
    assert "4.1% vs 7%" in conflicts[1][2]
    # decided by numbers alone, so never sent to the LLM
    assert not {("a", "b"), ("b", "c")} & set(ambiguous_pairs(findings))
    # typographic apostrophes still mark a possessive entity
    places = [
        _f("g", "India\u2019s jobless rate was 7.2% in 2023", _angle(0)),
        _f("h", "Kerala\u2019s jobless rate was 4.1% in 2023", _angle(3)),
    ]
    assert numeric_conflicts(places) == []
    # source labels such as "S4" are not entities that two statements could share
    attributed = [
        _f("i", "Source S7 reports that India's jobless rate was 7.2% in 2023", _angle(0)),
        _f("j", "Source S4 reports that Kerala's jobless rate was 4.1% in 2023", _angle(3)),
    ]
    assert numeric_conflicts(attributed) == []


def test_numeric_conflict_tolerance_and_units() -> None:
    lakh = _f("a", "Rs 2.5 lakh crore was spent on rural jobs in 2023", _angle(0))
    million = _f("b", "Rs 2.5 million crore was spent on rural jobs in 2023", _angle(5))
    close = _f("c", "Rs 2.6 lakh crore was spent on rural jobs in 2023", _angle(5))
    dollars = _f("d", "$2.5 million was spent on rural jobs in 2023", _angle(5))
    assert [(a, b) for a, b, _ in numeric_conflicts([lakh, million])] == [("a", "b")]
    assert numeric_conflicts([lakh, close]) == []  # within the 10 % tolerance
    assert [(a, b) for a, b, _ in numeric_conflicts([lakh, close], rel_tol=0.01)] == [("a", "c")]
    assert numeric_conflicts([lakh, dollars]) == []  # different currencies: not comparable
    percent = _f("e", "2.5% of rural jobs spending in 2023 went unspent", _angle(5))
    assert numeric_conflicts([lakh, percent]) == []


def test_direction_conflict_detected() -> None:
    findings = [
        _f("a", "Formal employment in India rose in 2023", _angle(0)),
        _f("b", "Formal employment in India fell in 2023", _angle(10), domain="b.org"),
        _f("c", "Formal employment in India declined in 2021", _angle(10)),  # another year
        _f("d", "Formal employment in India did not rise in 2023", _angle(10)),  # negated
    ]
    assert numeric_conflicts(findings) == [("a", "b", "opposite directions: rose vs fell")]
    both = [
        _f("x", "Exports increased 5% in 2024", _angle(0)),
        _f("y", "Exports decreased 9% in 2024", _angle(3)),
    ]
    assert numeric_conflicts(both) == [
        ("x", "y", "different values: 5% vs 9%; opposite directions: increased vs decreased")
    ]


def test_ambiguous_pairs_are_similar_without_numbers() -> None:
    findings = [
        _f("p", "AI adoption in Indian IT firms is concentrated in large firms", _angle(0)),
        _f("q", "AI adoption in Indian IT firms is spread across firm sizes", _angle(25)),
        _f("r", "Most Indian IT firms adopted AI tools in 2024", _angle(32)),
        _f("s", "Cotton prices in Gujarat are volatile", [0.0, 0.0, 1.0]),
        _f("t", "AI adoption in Indian IT firms is concentrated in big firms", _angle(2)),  # dup
    ]
    pairs = ambiguous_pairs(findings)
    assert ("p", "q") in pairs
    assert ("p", "t") not in pairs  # near-duplicates are clustered, not checked for conflict
    assert all("s" not in pair for pair in pairs)
    assert numeric_conflicts(findings) == []
    # most similar first; the order does not depend on input order
    assert pairs == [("p", "q"), ("r", "t"), ("p", "r")]
    assert ambiguous_pairs(list(reversed(findings))) == pairs
    assert ambiguous_pairs(findings, max_pairs=1) == [("p", "q")]


def test_single_domain_subquestion_is_gap() -> None:
    same_domain = [
        _f("a", "x", _angle(0), domain="mospi.gov.in"),
        _f("b", "y", _angle(30), domain="www.mospi.gov.in"),
        _f("c", "z", _angle(60), domain="MOSPI.gov.in"),
    ]
    assert coverage(same_domain) == "gap"


def test_one_finding_is_gap() -> None:
    assert coverage([_f("a", "x", _angle(0))]) == "gap"
    assert coverage([]) == "gap"


def test_partial_and_covered() -> None:
    def findings(domains: list[str]) -> list[FindingLite]:
        return [_f(f"f{i}", "x", _angle(i), domain=d) for i, d in enumerate(domains)]

    assert coverage(findings(["a.org", "b.org"])) == "partial"
    assert coverage(findings(["a.org", "b.org", "c.org"])) == "partial"  # only 3 findings
    assert coverage(findings(["a.org", "b.org", "a.org", "b.org"])) == "partial"  # 2 domains
    assert coverage(findings(["a.org", "b.org", "c.org", "a.org"])) == "covered"

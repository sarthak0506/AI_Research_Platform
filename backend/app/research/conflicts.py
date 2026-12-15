"""Near-duplicate clusters, conflicts and coverage over findings (plan T4.4). Pure functions.

**Near-duplicates**: single-link clusters of findings whose vectors have cosine >= 0.92; each
cluster is named after its best-sourced member (highest credibility, then smallest id).

**Same metric** (builder's call): two findings are about the same metric when their statement
vectors have cosine >= 0.8, their named entities do not clash, and they share a named entity
or at least half the content words of the shorter statement (overlap coefficient >= 0.5).
Entities are acronyms and capitalised words of 2+ letters (not labels such as ``S4``), except
a sentence's first word unless it is possessive (``India's``); they clash when both findings
name entities and share none (``Kerala's`` rate is not ``India's``). Two findings whose
statements both name years and share none are about different periods and are never compared.

**Conflicts** (no LLM): same-metric findings whose statement numbers disagree, or that move in
opposite directions. Numbers come from ``quantities.scan_numbers`` on the statement; years are
context, not values. Values are compared only between compatible quantities (percent with
percent; equal or unstated currency): it is a conflict when there is such a pair and none of
them agree within ``rel_tol``. Direction words (rose/fell, increase/decrease...) count only when
a statement has words of one direction and no negation (``did not rise`` has no direction).

**Ambiguous pairs**: same-metric pairs that the rules above cannot decide (no compatible
numbers and no direction conflict), below the near-duplicate threshold (near-duplicates are
clustered as one finding), most similar first and capped at ``max_pairs`` (builder's call: 20)
for one batched LLM confirmation call. Known gap: a negated near-duplicate
("X is legal" / "X is not legal") is neither flagged nor sent to the LLM.

**Coverage** of a sub-question's supported findings: ``gap`` with fewer than 2 findings or a
single domain; ``partial`` (builder's call) with 2-3 findings or exactly 2 domains;
``covered`` with 4+ findings from 3+ domains.

Pairs are reported with ``finding_a < finding_b`` and in a deterministic order. Findings are
compared as given: pass one sub-question's findings to keep comparisons within it.
"""

import math
import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from itertools import combinations
from typing import Literal

from app.research.credibility import normalize_domain
from app.research.mmr import cosine
from app.research.quantities import Quantity, scan_numbers, units_compatible

Coverage = Literal["covered", "partial", "gap"]

DUPLICATE_SIMILARITY = 0.92
METRIC_SIMILARITY = 0.8
KEYWORD_OVERLAP = 0.5
MAX_AMBIGUOUS_PAIRS = 20
GAP_MIN_FINDINGS = 2
GAP_MIN_DOMAINS = 2
COVERED_MIN_FINDINGS = 4
COVERED_MIN_DOMAINS = 3


def _words(text: str) -> frozenset[str]:
    return frozenset(text.split())


_UP = _words(
    "rise rises rose risen rising increase increases increased increasing grew grow grows grown"
    " growing climb climbs climbed climbing jump jumps jumped surge surges surged surging gain"
    " gains gained expand expands expanded expanding doubled tripled"
)
_DOWN = _words(
    "fall falls fell fallen falling decrease decreases decreased decreasing decline declines"
    " declined declining drop drops dropped dropping shrink shrinks shrank shrunk shrinking"
    " contracted contracting slump slumped plunge plunged plummeted halved reduced"
)
_NEGATIONS = _words(
    "not no never neither nor without didn't don't doesn't hasn't haven't wasn't weren't"
    " isn't aren't"
)
_STOPWORDS = _words(
    "the and for with that this these those from was were are has have had been being its"
    " their there into over than then also which who whom whose what when where while about"
    " after before between during under among per cent percent according reported reports"
    " report said says source sources show shows showed data total all some most more less"
    " such other only nearly almost approximately roughly around will would can could may"
    " might not but out stood stands stand reached reach reaches lakh lakhs lac lacs crore"
    " crores thousand million billion trillion rupees rupee dollars dollar usd inr year years"
)
_RIGHT_QUOTE = "\u2019"  # typographic apostrophe, folded to "'" before matching
_WORD = re.compile(r"[A-Za-z0-9][A-Za-z0-9']*")
_KEYWORD = re.compile(r"[a-z]{3,}")
_SENTENCE = re.compile(r"(?<=[.!?])\s+")
_POSSESSIVE = re.compile(r"'s$")


@dataclass(frozen=True)
class FindingLite:
    finding_id: str
    sq_id: str
    source_id: str
    domain: str
    statement: str
    quote: str
    kind: str
    vector: list[float]
    credibility: float


@dataclass(frozen=True)
class _Profile:
    values: tuple[Quantity, ...]
    years: frozenset[int]
    direction: int  # +1 up, -1 down, 0 none/mixed/negated
    direction_word: str | None
    entities: frozenset[str]
    keywords: frozenset[str]


def _entities(text: str) -> frozenset[str]:
    found: set[str] = set()
    for sentence in _SENTENCE.split(text.replace(_RIGHT_QUOTE, "'").strip()):
        for index, word in enumerate(_WORD.findall(sentence)):
            base = _POSSESSIVE.sub("", word)
            if len(base) < 2 or not base.isalpha():
                continue  # numbers, labels such as "S4", single letters
            acronym = base.isupper()
            capitalised = base[0].isupper() and (index > 0 or base != word)
            if acronym or capitalised:
                found.add(base.lower())
    return frozenset(found)


def _direction(text: str) -> tuple[int, str | None]:
    words = re.findall(r"[a-z']+", text.lower().replace(_RIGHT_QUOTE, "'"))
    if _NEGATIONS.intersection(words):
        return 0, None
    up = next((w for w in words if w in _UP), None)
    down = next((w for w in words if w in _DOWN), None)
    if up and not down:
        return 1, up
    if down and not up:
        return -1, down
    return 0, None


def _profile(finding: FindingLite) -> _Profile:
    tokens = scan_numbers(finding.statement)
    direction, word = _direction(finding.statement)
    keywords = {
        w
        for w in _KEYWORD.findall(finding.statement.lower())
        if w not in _STOPWORDS and w not in _UP and w not in _DOWN
    }
    return _Profile(
        values=tuple(t.quantity for t in tokens if not t.is_year),
        years=frozenset(int(t.quantity.value) for t in tokens if t.is_year),
        direction=direction,
        direction_word=word,
        entities=_entities(finding.statement),
        keywords=frozenset(keywords),
    )


def _same_metric(a: _Profile, b: _Profile) -> bool:
    shared = a.entities & b.entities
    if a.entities and b.entities and not shared:
        return False
    if a.years and b.years and a.years.isdisjoint(b.years):
        return False
    if shared:
        return True
    smaller = min(len(a.keywords), len(b.keywords))
    return smaller > 0 and len(a.keywords & b.keywords) / smaller >= KEYWORD_OVERLAP


def _comparable(a: _Profile, b: _Profile) -> list[tuple[Quantity, Quantity]]:
    return [(x, y) for x in a.values for y in b.values if units_compatible(x, y)]


def _fmt(q: Quantity) -> str:
    text = f"{q.value:,.10g}" + ("%" if q.is_percent else "")
    return f"{q.unit} {text}" if q.unit else text


def _value_conflict(a: _Profile, b: _Profile, rel_tol: float) -> str | None:
    pairs = _comparable(a, b)
    if not pairs or any(math.isclose(x.value, y.value, rel_tol=rel_tol) for x, y in pairs):
        return None
    x, y = pairs[0]
    return f"different values: {_fmt(x)} vs {_fmt(y)}"


def _direction_conflict(a: _Profile, b: _Profile) -> str | None:
    if a.direction and b.direction and a.direction != b.direction:
        return f"opposite directions: {a.direction_word} vs {b.direction_word}"
    return None


def _metric_pairs(
    findings: Sequence[FindingLite],
) -> Iterator[tuple[FindingLite, FindingLite, _Profile, _Profile, float]]:
    """Same-metric pairs in ``(finding_a, finding_b)`` id order, with their similarity."""
    ordered = sorted(findings, key=lambda f: f.finding_id)
    profiles = [_profile(f) for f in ordered]
    for i, j in combinations(range(len(ordered)), 2):
        similarity = cosine(ordered[i].vector, ordered[j].vector)
        if similarity >= METRIC_SIMILARITY and _same_metric(profiles[i], profiles[j]):
            yield ordered[i], ordered[j], profiles[i], profiles[j], similarity


def cluster_near_duplicates(
    findings: Sequence[FindingLite], threshold: float = DUPLICATE_SIMILARITY
) -> dict[str, str]:
    """``finding_id -> cluster_id``; the cluster id is the best-sourced member's id."""
    ordered = sorted(findings, key=lambda f: f.finding_id)
    ids = [f.finding_id for f in ordered]
    if len(set(ids)) != len(ids):
        raise ValueError("duplicate finding_id in findings")
    parent = list(range(len(ordered)))

    def root(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i, j in combinations(range(len(ordered)), 2):
        if cosine(ordered[i].vector, ordered[j].vector) >= threshold:
            parent[root(j)] = root(i)

    groups: dict[int, list[int]] = {}
    for i in range(len(ordered)):
        groups.setdefault(root(i), []).append(i)
    mapping: dict[str, str] = {}
    for members in groups.values():
        best = min(members, key=lambda k: (-ordered[k].credibility, ordered[k].finding_id))
        for k in members:
            mapping[ordered[k].finding_id] = ordered[best].finding_id
    return mapping


def numeric_conflicts(
    findings: Sequence[FindingLite], rel_tol: float = 0.1
) -> list[tuple[str, str, str]]:
    """``(finding_a, finding_b, reason)`` for same-metric pairs that disagree (no LLM)."""
    conflicts: list[tuple[str, str, str]] = []
    for a, b, pa, pb, _ in _metric_pairs(findings):
        reasons = [r for r in (_value_conflict(pa, pb, rel_tol), _direction_conflict(pa, pb)) if r]
        if reasons:
            conflicts.append((a.finding_id, b.finding_id, "; ".join(reasons)))
    return conflicts


def ambiguous_pairs(
    findings: Sequence[FindingLite],
    dup_threshold: float = DUPLICATE_SIMILARITY,
    max_pairs: int = MAX_AMBIGUOUS_PAIRS,
) -> list[tuple[str, str]]:
    """Similar pairs that numbers and direction words cannot settle, for one LLM call."""
    candidates = [
        (similarity, a.finding_id, b.finding_id)
        for a, b, pa, pb, similarity in _metric_pairs(findings)
        if similarity < dup_threshold
        and not _comparable(pa, pb)
        and _direction_conflict(pa, pb) is None
    ]
    candidates.sort(key=lambda c: (-c[0], c[1], c[2]))
    return [(a, b) for _, a, b in candidates[: max(0, max_pairs)]]


def coverage(sq_findings: Sequence[FindingLite]) -> Coverage:
    """How well a sub-question's supported findings cover it (see the module docstring)."""
    domains = {normalize_domain(f.domain) for f in sq_findings}
    if len(sq_findings) < GAP_MIN_FINDINGS or len(domains) < GAP_MIN_DOMAINS:
        return "gap"
    if len(sq_findings) < COVERED_MIN_FINDINGS or len(domains) < COVERED_MIN_DOMAINS:
        return "partial"
    return "covered"

"""Source selection by Maximal Marginal Relevance with a per-domain cap (spec §5.1).

Greedy MMR: each step picks the candidate with the highest

    lambda_ * query_term - (1 - lambda_) * max cosine similarity to the sources already picked

where ``query_term = (1 - quality_weight) * relevance + quality_weight * credibility`` stands in
for similarity to the query (relevance is already the embedding similarity of a source's chunks
to its sub-question). No domain ever contributes more than ``max_per_domain`` sources; domains
are compared lower-cased and without a leading ``www.``. Exact score ties go to the smaller
``source_id``, so the result does not depend on input order.

Selection is greedy, so a larger ``k`` only appends: the gap loop's extra sources
(``research_modes.yaml`` ``sources.extra_for_gaps``) are chosen by calling again with
``k = initial_cap + extra_for_gaps``; the first ``initial_cap`` picks are unchanged.
"""

import math
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass

from app.research.credibility import normalize_domain


@dataclass(frozen=True)
class Candidate:
    source_id: str
    domain: str
    relevance: float
    credibility: float
    vector: list[float]


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    """Cosine similarity; 0.0 when either vector is all zeros."""
    if len(a) != len(b):
        raise ValueError(f"vector length mismatch: {len(a)} != {len(b)}")
    norm = math.hypot(*a) * math.hypot(*b)
    if norm == 0:
        return 0.0
    return math.sumprod(a, b) / norm


def mmr_select(
    candidates: Sequence[Candidate],
    k: int,
    lambda_: float = 0.7,
    max_per_domain: int = 2,
    quality_weight: float = 0.3,
) -> list[Candidate]:
    """Up to ``k`` candidates in selection order (see the module docstring)."""
    if k < 0:
        raise ValueError(f"k must be >= 0 (got {k})")
    if not 0 <= lambda_ <= 1:
        raise ValueError(f"lambda_ must be in [0, 1] (got {lambda_})")
    if max_per_domain < 1:
        raise ValueError(f"max_per_domain must be >= 1 (got {max_per_domain})")
    if not 0 <= quality_weight <= 1:
        raise ValueError(f"quality_weight must be in [0, 1] (got {quality_weight})")

    pool = sorted(candidates, key=lambda c: c.source_id)
    query = [(1 - quality_weight) * c.relevance + quality_weight * c.credibility for c in pool]
    max_sim = [0.0] * len(pool)  # max similarity of each candidate to the selection so far
    per_domain: Counter[str] = Counter()
    remaining = set(range(len(pool)))
    selected: list[Candidate] = []

    while len(selected) < k:
        eligible = [
            i for i in remaining if per_domain[normalize_domain(pool[i].domain)] < max_per_domain
        ]
        if not eligible:
            break
        # min over (-score, index): highest score, then smallest source_id (pool is sorted)
        best = min(eligible, key=lambda i: (-(lambda_ * query[i] - (1 - lambda_) * max_sim[i]), i))
        chosen = pool[best]
        selected.append(chosen)
        remaining.discard(best)
        per_domain[normalize_domain(chosen.domain)] += 1
        for i in remaining:
            max_sim[i] = max(max_sim[i], cosine(pool[i].vector, chosen.vector))
    return selected

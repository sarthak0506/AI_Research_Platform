"""Judge calibration (plan T6.7): Spearman rank correlation between the LLM judge's scores and
human scores for the same reports.

    cd backend && uv run python -m evals.calibration hand_scores.csv

The CSV has a header ``report_id,human,judge`` (any numeric scale per column). Until someone
hand-scores about ten reports, the judge's reliability is *unmeasured*, and the UI and docs say
so. A high correlation on ten reports is weak evidence; it does not make the judge a fact check.
"""

import csv
import sys
from collections.abc import Sequence
from pathlib import Path


def _ranks(values: Sequence[float]) -> list[float]:
    """1-based ranks, ties sharing their average rank."""
    order = sorted(range(len(values)), key=lambda i: values[i])
    ranks = [0.0] * len(values)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
            j += 1
        for k in range(i, j + 1):
            ranks[order[k]] = (i + j) / 2 + 1
        i = j + 1
    return ranks


def spearman(xs: Sequence[float], ys: Sequence[float]) -> float:
    """Pearson correlation of the ranks (handles ties)."""
    if len(xs) != len(ys) or len(xs) < 2:
        raise ValueError("need two equally long sequences of at least 2 values")
    rx, ry = _ranks(xs), _ranks(ys)
    mx, my = sum(rx) / len(rx), sum(ry) / len(ry)
    cov = sum((a - mx) * (b - my) for a, b in zip(rx, ry, strict=True))
    vx = sum((a - mx) ** 2 for a in rx)
    vy = sum((b - my) ** 2 for b in ry)
    if vx == 0 or vy == 0:
        raise ValueError("a constant sequence has no rank correlation")
    return float(cov / (vx * vy) ** 0.5)


def main(argv: list[str] | None = None) -> int:
    path = Path((argv or sys.argv[1:])[0])
    with path.open(newline="") as fh:
        rows = list(csv.DictReader(fh))
    rho = spearman([float(r["human"]) for r in rows], [float(r["judge"]) for r in rows])
    print(f"Spearman rho = {rho:.3f} over {len(rows)} reports")
    return 0


if __name__ == "__main__":
    sys.exit(main())

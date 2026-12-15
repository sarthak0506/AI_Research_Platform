"""Coverage gate (spec §21): `app/` as a whole and the critical modules, from `coverage json`.

python3 scripts/coverage_gate.py backend/.cov/coverage.json
"""

import json
import sys
from pathlib import Path
from typing import Any

TOTAL_MIN = 80.0
CRITICAL_MIN = 90.0
# a file, or every file under a folder (trailing slash)
CRITICAL = (
    "app/tools/fetch.py",
    "app/tools/url_policy.py",
    "app/cache/",
    "app/guardrails/",
    "app/evaluation/scoring.py",
    "app/db/repositories/",
)


def _percent(covered: int, statements: int) -> float:
    return 100.0 if statements == 0 else 100.0 * covered / statements


def _matches(name: str, target: str) -> bool:
    return name.startswith(target) if target.endswith("/") else name == target


def check(report: dict[str, Any]) -> list[str]:
    """The failures, as readable lines; empty when the gate passes."""
    files: dict[str, Any] = report["files"]
    failures: list[str] = []
    total = float(report["totals"]["percent_covered"])
    if total < TOTAL_MIN:
        failures.append(f"app/ total {total:.1f} % < {TOTAL_MIN:.0f} %")
    for target in CRITICAL:
        matched = [s["summary"] for name, s in files.items() if _matches(name, target)]
        if not matched:
            failures.append(f"{target}: no coverage data (renamed?)")
            continue
        covered = sum(int(m["covered_lines"]) for m in matched)
        statements = sum(int(m["num_statements"]) for m in matched)
        percent = _percent(covered, statements)
        if percent < CRITICAL_MIN:
            failures.append(f"{target} {percent:.1f} % < {CRITICAL_MIN:.0f} %")
    return failures


def main(argv: list[str]) -> int:
    report = json.loads(Path(argv[0]).read_text())
    failures = check(report)
    for line in failures:
        print(f"coverage gate: {line}", file=sys.stderr)
    if not failures:
        print(f"coverage gate passed: app/ {float(report['totals']['percent_covered']):.1f} %")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

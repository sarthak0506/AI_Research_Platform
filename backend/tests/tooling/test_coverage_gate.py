from typing import Any

import coverage_gate


def _report(total: float, files: dict[str, tuple[int, int]]) -> dict[str, Any]:
    return {
        "totals": {"percent_covered": total},
        "files": {
            name: {"summary": {"covered_lines": c, "num_statements": n}}
            for name, (c, n) in files.items()
        },
    }


GOOD = {
    target.rstrip("/") + ("/a.py" if target.endswith("/") else ""): (95, 100)
    for target in coverage_gate.CRITICAL
}


def test_passes_when_every_threshold_is_met() -> None:
    assert coverage_gate.check(_report(85.0, GOOD)) == []


def test_total_below_80_fails() -> None:
    assert coverage_gate.check(_report(79.9, GOOD)) == ["app/ total 79.9 % < 80 %"]


def test_a_critical_folder_is_judged_as_a_whole() -> None:
    files = dict(GOOD)
    files["app/cache/a.py"] = (80, 100)
    files["app/cache/b.py"] = (100, 100)  # 180 / 200 = 90 %: passes
    assert coverage_gate.check(_report(85.0, files)) == []
    files["app/cache/b.py"] = (99, 100)  # 179 / 200: fails
    assert coverage_gate.check(_report(85.0, files)) == ["app/cache/ 89.5 % < 90 %"]


def test_a_missing_critical_module_fails_rather_than_passing_silently() -> None:
    files = {k: v for k, v in GOOD.items() if k != "app/tools/fetch.py"}
    assert coverage_gate.check(_report(85.0, files)) == [
        "app/tools/fetch.py: no coverage data (renamed?)"
    ]

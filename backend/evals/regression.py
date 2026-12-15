"""Golden-topic regression (plan T6.6): every golden topic in Quick mode through the live API,
then a Markdown report of scores, failed checks and topic properties, with deltas against the
previous regression.

    make eval-regression        # or: cd backend && uv run python -m evals.regression

Uses real LLM quota: 12 Quick runs need roughly 12 x 20k tokens, more than one free-tier day.
It is resumable like ``evals.runner`` (finished topics are skipped, quota stops are resumed), so
run it again on later days until every topic is done; the report is rewritten each time.
Scores measure support by evidence, structure and an LLM's assessment. They do not prove that
a report is true, and a stable score does not prove the system is correct.
"""

import argparse
import json
import os
import re
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from evals.runner import RESULTS_DIR, ROOT, TOPICS_PATH, Api, read_env, run_topics

NOTICE = (
    "Scores combine evidence checks with an LLM's assessment. They do not prove that a report "
    "is true or complete."
)


def load_golden() -> dict[str, dict[str, Any]]:
    return {t["id"]: t for t in yaml.safe_load(TOPICS_PATH.read_text())["topics"]}


def check_properties(topic: dict[str, Any], markdown: str, source_types: list[str]) -> list[str]:
    """What a report misses of its topic's expected properties (coverage proxies only)."""
    text = markdown.lower()
    problems = [
        f"does not mention {' / '.join(alternatives)}"
        for alternatives in topic.get("must_cover", [])
        if not any(a.lower() in text for a in alternatives)
    ]
    required = topic.get("required_source_types") or []
    if required and not set(required) & set(source_types):
        problems.append(f"cites no {' or '.join(required)} source")
    problems += [
        f"contains a forbidden claim: {phrase}"
        for phrase in topic.get("forbidden_claims", [])
        if phrase.lower() in text
    ]
    return problems


def previous_results(current: Path) -> dict[str, Any] | None:
    """The most recent earlier regression's results, if any."""
    earlier = sorted(p for p in RESULTS_DIR.glob("regression-*.json") if p.name < current.name)
    return json.loads(earlier[-1].read_text()) if earlier else None


def _delta(now: float | None, before: float | None) -> str:
    if now is None or before is None:
        return "-"
    return f"{now - before:+.1f}"


def build_report(
    date: str, current: dict[str, Any], previous: dict[str, Any] | None, topics: list[str]
) -> str:
    previous = previous or {}
    rows = [
        "| Topic | Status | Score | Δ | Band | Failed checks | Property problems |",
        "|---|---|---|---|---|---|---|",
    ]
    scores, before = [], []
    for topic_id in topics:
        now = current.get(topic_id)
        if now is None:
            rows.append(f"| {topic_id} | not run yet | - | - | - | - | - |")
            continue
        old = previous.get(topic_id) or {}
        score = now.get("overall_score")
        if score is not None:
            scores.append(score)
            if old.get("overall_score") is not None:
                before.append(old["overall_score"])
        rows.append(
            f"| {topic_id} | {now['status']} | {score if score is not None else '-'} "
            f"| {_delta(score, old.get('overall_score'))} | {now.get('band') or '-'} "
            f"| {', '.join(now.get('failed_checks') or []) or '-'} "
            f"| {'; '.join(now.get('problems') or []) or '-'} |"
        )
    mean = sum(scores) / len(scores) if scores else None
    mean_before = sum(before) / len(before) if before else None
    summary = (
        f"Mean score {mean:.1f} over {len(scores)} scored topics"
        + (f" (previous {mean_before:.1f}, {_delta(mean, mean_before)})" if mean_before else "")
        if mean is not None
        else "No topic has a score yet."
    )
    return "\n".join(
        [f"# Evaluation regression {date}", "", NOTICE, "", summary + ".", "", *rows, ""]
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--topics", default=None, help="comma-separated ids (default: all)")
    args = parser.parse_args(argv)
    golden = load_golden()
    ids = args.topics.split(",") if args.topics else list(golden)
    env = {**read_env(ROOT / ".env"), **os.environ}
    date = datetime.now(UTC).date().isoformat()
    results = RESULTS_DIR / f"regression-{date}.json"
    results.parent.mkdir(parents=True, exist_ok=True)
    credentials = {"email": env["INITIAL_ADMIN_EMAIL"], "password": env["INITIAL_ADMIN_PASSWORD"]}
    api = Api(f"http://127.0.0.1:{env.get('API_PORT', '18000')}/api/v1", credentials)
    api.login()
    run_topics(api, ids, "quick", results)
    current: dict[str, Any] = json.loads(results.read_text()) if results.exists() else {}
    for topic_id, summary in current.items():
        if summary.get("run_id") and str(summary.get("status", "")).startswith("completed"):
            run = api.request("GET", f"/research/{summary['run_id']}")
            report = api.request("GET", f"/reports/{run['report_id']}")
            sources = api.request("GET", f"/research/{summary['run_id']}/sources")
            types = [s["source_type"] for s in sources if s.get("citation_number")]
            summary["problems"] = check_properties(golden[topic_id], report["markdown"], types)
    results.write_text(json.dumps(current, indent=1))
    out = RESULTS_DIR / date / "report.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(build_report(date, current, previous_results(results), ids))
    print(f"wrote {out.relative_to(ROOT)}")
    done = sum(
        1 for t in ids if re.match(r"completed|blocked", current.get(t, {}).get("status", ""))
    )
    print(f"{done} of {len(ids)} topics finished")
    return 0


if __name__ == "__main__":
    sys.exit(main())

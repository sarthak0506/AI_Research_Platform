"""Run golden topics through the live API and check the results (plan T4.10, reused by P6).

    cd backend && uv run python -m evals.runner --mode standard \\
        --topics india-genai-employment,india-ev-two-wheelers,rooftop-solar-kenya --check acceptance

Needs the stack running (``make up``) and uses real LLM quota. Logs in as the seeded admin from
``.env`` (read, never printed). Resumable: results go to ``evals/results/<mode>-<date>.json``; a
topic already finished is skipped, a run that stopped because every model was out of quota is
resumed from its checkpoint, and the runner stops at the first sign of the daily quota.

What the acceptance check proves: the run finished; it cites >= 8 sources; >= 80 % of its
factual claims were judged supported (NLI + checks; ``supported / factual claims``, partially
supported does not count); every citation marker points at a reference that is one of the run's
own sources; all 13 sections were written. It does NOT prove the report is true or complete.
"""

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml
from app.reports.sections import SECTIONS

ROOT = Path(__file__).resolve().parents[2]
TOPICS_PATH = Path(__file__).with_name("golden_topics.yaml")
RESULTS_DIR = Path(__file__).with_name("results")
TERMINAL = {"completed", "completed_with_warnings", "failed", "cancelled", "blocked"}
QUOTA_ERRORS = {"llm_unavailable"}  # every model refused: quota windows or open breakers
POLL_S = 10.0
MIN_SOURCES = 8
MIN_SUPPORT_RATE = 0.8
WALL_CLOCK_S = {"quick": 300, "standard": 900, "deep": 2400}


@dataclass
class RunSummary:
    topic_id: str
    mode: str
    run_id: str | None = None
    status: str = "not_started"
    error_code: str | None = None
    sources_cited: int = 0
    factual_claims: int = 0
    supported_claims: int = 0
    support_rate: float | None = None
    removed_claims: int = 0
    fabricated_citations: list[str] = field(default_factory=list)
    missing_sections: list[str] = field(default_factory=list)
    llm_calls: int = 0
    tokens: int = 0
    fallback_used: bool = False
    warnings: list[str] = field(default_factory=list)
    overall_score: float | None = None  # Phase 6 evaluation; None: not evaluated (yet)
    band: str | None = None
    failed_checks: list[str] = field(default_factory=list)
    judge_skipped: str | None = None


class QuotaReached(Exception):
    """The daily quota (user or provider) is used up: stop and resume tomorrow."""


def read_env(path: Path) -> dict[str, str]:
    env: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        m = re.match(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$", line)
        if not m:
            continue
        value = m.group(2)
        if not value.startswith(('"', "'")):
            value = re.split(r"\s+#", value, maxsplit=1)[0]
        env[m.group(1)] = value.strip().strip("\"'")
    return env


def summarize(
    topic_id: str,
    mode: str,
    run: dict[str, Any],
    report: dict[str, Any] | None,
    sources: list[dict[str, Any]],
) -> RunSummary:
    """Everything the acceptance check needs, from the API's run, report and sources."""
    summary = RunSummary(
        topic_id=topic_id,
        mode=mode,
        run_id=str(run["id"]),
        status=run["status"],
        error_code=run.get("error_code"),
        llm_calls=run.get("llm_calls", 0),
        tokens=run.get("input_tokens", 0) + run.get("output_tokens", 0),
        fallback_used=run.get("fallback_used", False),
        warnings=sorted({w.get("code", "?") for w in run.get("warnings", [])}),
    )
    if report is None:
        summary.missing_sections = [key for key, _ in SECTIONS]
        return summary
    markdown: str = report["markdown"]
    body, _, references = markdown.partition("\n## References\n")
    listed = dict(re.findall(r"^(\d+)\. .*<(\S+)>", references, re.M))
    own = {str(s["citation_number"]): s["url"] for s in sources if s.get("citation_number")}
    summary.sources_cited = len(listed)
    markers = set(re.findall(r"\[(\d+)\]", body))
    summary.fabricated_citations = sorted(
        (
            [f"[{n}] has no reference entry" for n in markers if n not in listed]
            + [
                f"[{n}] is not one of the run's sources"
                for n, url in listed.items()
                if own.get(n) != url
            ]
        ),
    )
    sections = {s["key"]: s for s in report["structured"].get("sections", [])}
    for key, heading in SECTIONS:
        written = key in sections and not _not_written(sections[key])
        present = f"\n## {heading}\n" in f"\n{markdown}"
        if not (written and present):
            summary.missing_sections.append(key)
    checks = report["structured"].get("verification") or {}
    summary.factual_claims = checks.get("factual_claims", 0)
    summary.supported_claims = checks.get("supported_claims", 0)
    summary.support_rate = checks.get("support_rate")
    summary.removed_claims = checks.get("removed_claims", 0)
    return summary


def _not_written(section: dict[str, Any]) -> bool:
    texts = [c["text"] for b in section.get("blocks", []) for c in b.get("claims", [])]
    return len(texts) == 1 and texts[0].startswith("Not written:")


def check_acceptance(summary: RunSummary) -> list[str]:
    """Failed acceptance criteria (spec §22.2), empty when the run passes."""
    failures = []
    if not summary.status.startswith("completed"):
        failures.append(f"run did not complete: {summary.status} ({summary.error_code})")
    if summary.sources_cited < MIN_SOURCES:
        failures.append(f"cites {summary.sources_cited} sources, needs >= {MIN_SOURCES}")
    if summary.support_rate is None or summary.support_rate < MIN_SUPPORT_RATE:
        rate = "unknown" if summary.support_rate is None else f"{summary.support_rate:.0%}"
        failures.append(f"supported claims {rate}, needs >= {MIN_SUPPORT_RATE:.0%}")
    if summary.fabricated_citations:
        failures.append(f"{len(summary.fabricated_citations)} invalid citations")
    if summary.missing_sections:
        failures.append(f"sections not written: {', '.join(summary.missing_sections)}")
    return failures


class Api:
    def __init__(self, base: str, credentials: dict[str, str] | None = None) -> None:
        self.base = base
        self.token: str | None = None
        self.credentials = credentials

    def login(self) -> None:
        if self.credentials is None:
            raise RuntimeError("no credentials to log in with")
        self.token = None
        self.token = self.request("POST", "/auth/login", self.credentials)["access_token"]

    def request(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> Any:
        """One call; a 401 with a token (it expired: access tokens last 15 min, a run as long)
        logs in again and retries once."""
        try:
            return self._send(method, path, body, headers)
        except urllib.error.HTTPError as exc:
            if exc.code != 401 or self.token is None or self.credentials is None:
                raise
        self.login()
        return self._send(method, path, body, headers)

    def _send(
        self,
        method: str,
        path: str,
        body: dict[str, Any] | None,
        headers: dict[str, str] | None,
    ) -> Any:
        all_headers = {"Content-Type": "application/json", **(headers or {})}
        if self.token:
            all_headers["Authorization"] = f"Bearer {self.token}"
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(  # noqa: S310 - local API URL from .env
            self.base + path, data=data, method=method, headers=all_headers
        )
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:  # noqa: S310 - local API
                raw = resp.read().decode()
        except urllib.error.HTTPError as exc:
            if exc.code == 429:
                raise QuotaReached(exc.read().decode()[:300]) from exc
            raise
        return json.loads(raw) if raw.startswith(("{", "[")) else raw


def load_topics(ids: list[str]) -> dict[str, str]:
    topics = {t["id"]: t["topic"] for t in yaml.safe_load(TOPICS_PATH.read_text())["topics"]}
    if unknown := [i for i in ids if i not in topics]:
        raise SystemExit(f"unknown topic ids: {', '.join(unknown)}")
    return {i: topics[i] for i in ids}


def to_run(state: dict[str, Any] | None) -> str | None:
    """What the runner does with a topic, given what an earlier invocation recorded."""
    if state is None or state.get("run_id") is None:
        return "start"
    if state["status"].startswith("completed"):
        return None  # done
    if state["status"] == "failed" and state.get("error_code") in QUOTA_ERRORS:
        return "resume"
    if state["status"] in TERMINAL:
        return None  # failed for another reason: reported, not retried automatically
    return "wait"


def run_topics(api: Api, topic_ids: list[str], mode: str, results_path: Path) -> list[RunSummary]:
    topics = load_topics(topic_ids)
    saved: dict[str, Any] = json.loads(results_path.read_text()) if results_path.exists() else {}
    summaries: list[RunSummary] = []
    for topic_id, topic in topics.items():
        state: dict[str, Any] = dict(saved.get(topic_id) or {})
        action = to_run(state or None)
        stop = False
        try:
            if action == "start":
                created = api.request(
                    "POST",
                    "/research",
                    {"topic": topic, "mode": mode, "require_plan_approval": False},
                    {"Idempotency-Key": f"eval-{mode}-{topic_id}-{results_path.stem}"},
                )
                state = {"run_id": created["run_id"], "status": created["status"]}
            elif action == "resume":
                api.request("POST", f"/research/{state['run_id']}/resume")
            if action is not None:
                print(f"{topic_id}: {action} run {state['run_id']}", flush=True)
                _wait(api, state["run_id"], mode)
        except QuotaReached as exc:
            print(f"stopping: daily quota reached ({exc})", flush=True)
            stop = True
        if state.get("run_id"):  # record progress after every topic: the next call resumes
            summary = _collect(api, topic_id, mode, state["run_id"])
            saved[topic_id] = asdict(summary)
            results_path.write_text(json.dumps(saved, indent=1))
            summaries.append(summary)
            if summary.status == "failed" and summary.error_code in QUOTA_ERRORS:
                print("stopping: every model is out of quota; run again later", flush=True)
                stop = True
        if stop:
            break
    return summaries


def _wait(api: Api, run_id: str, mode: str) -> None:
    deadline = time.monotonic() + WALL_CLOCK_S.get(mode, 900) + 900
    last = None
    while time.monotonic() < deadline:
        run = api.request("GET", f"/research/{run_id}")
        if run["status"] != last:
            print(f"  {run['status']} (llm calls {run['llm_calls']})", flush=True)
            last = run["status"]
        if run["status"] in TERMINAL or run["status"] == "awaiting_input":
            return
        time.sleep(POLL_S)
    print(f"  still {last} after the wall-clock limit plus 15 minutes", flush=True)


EVALUATION_WAIT_S = 120.0  # the score is stored just after the report (one judge call or more)


def add_evaluation(summary: RunSummary, evaluation: dict[str, Any] | None) -> RunSummary:
    if evaluation:
        summary.overall_score = evaluation["overall_score"]
        summary.band = evaluation["band"]
        summary.failed_checks = evaluation["failed_checks"]
        summary.judge_skipped = evaluation["model_assessment"]["skipped_reason"]
    return summary


def _evaluation(api: Api, report_id: str) -> dict[str, Any] | None:
    deadline = time.monotonic() + EVALUATION_WAIT_S
    while True:
        try:
            return api.request("GET", f"/reports/{report_id}/evaluation")  # type: ignore[no-any-return]
        except urllib.error.HTTPError as exc:
            if exc.code != 404 or time.monotonic() > deadline:
                return None
        time.sleep(POLL_S)


def _collect(api: Api, topic_id: str, mode: str, run_id: str) -> RunSummary:
    run = api.request("GET", f"/research/{run_id}")
    report = api.request("GET", f"/reports/{run['report_id']}") if run.get("report_id") else None
    sources = api.request("GET", f"/research/{run_id}/sources")
    summary = summarize(topic_id, mode, run, report, sources)
    return add_evaluation(summary, _evaluation(api, run["report_id"]) if report else None)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--mode", default="standard", choices=["quick", "standard", "deep"])
    parser.add_argument("--topics", required=True, help="comma-separated ids from golden_topics")
    parser.add_argument("--check", choices=["acceptance"], default=None)
    parser.add_argument("--results", type=Path, default=None)
    args = parser.parse_args(argv)
    env = {**read_env(ROOT / ".env"), **os.environ}
    date = datetime.now(UTC).date().isoformat()
    results = args.results or RESULTS_DIR / f"{args.mode}-{date}.json"
    results.parent.mkdir(parents=True, exist_ok=True)
    credentials = {"email": env["INITIAL_ADMIN_EMAIL"], "password": env["INITIAL_ADMIN_PASSWORD"]}
    api = Api(f"http://127.0.0.1:{env.get('API_PORT', '18000')}/api/v1", credentials)
    api.login()
    summaries = run_topics(api, args.topics.split(","), args.mode, results)
    failed = 0
    for s in summaries:
        rate = "n/a" if s.support_rate is None else f"{s.support_rate:.0%}"
        print(
            f"{s.topic_id}: {s.status}, {s.sources_cited} sources, supported {rate} "
            f"({s.supported_claims}/{s.factual_claims}), removed {s.removed_claims}, "
            f"{s.llm_calls} LLM calls, {s.tokens} tokens"
        )
        if args.check == "acceptance":
            problems = check_acceptance(s)
            failed += bool(problems)
            print("  PASS" if not problems else "  FAIL: " + "; ".join(problems))
    print(f"results: {results}")
    if len(summaries) < len(args.topics.split(",")):
        print("not every topic ran: run the same command again to continue")
        return 2
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

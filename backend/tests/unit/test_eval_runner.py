from typing import Any

import pytest
from app.reports.sections import SECTIONS
from evals.runner import RunSummary, check_acceptance, summarize, to_run

RUN = {
    "id": "r1",
    "status": "completed",
    "error_code": None,
    "llm_calls": 20,
    "input_tokens": 1000,
    "output_tokens": 500,
    "fallback_used": False,
    "warnings": [{"code": "coverage_gaps"}],
}


def report(markers: str = "[1][2]", n_refs: int = 8, support: float = 0.85) -> dict[str, Any]:
    sections = [
        {"key": k, "heading": h, "blocks": [{"type": "paragraph", "claims": [{"text": "X."}]}]}
        for k, h in SECTIONS
    ]
    body = "\n".join(f"## {h}\n\nText {markers}.\n" for _, h in SECTIONS if h != "References")
    refs = "\n".join(f"{n}. Title. Pub. <https://s{n}.example.org/a>" for n in range(1, n_refs + 1))
    return {
        "markdown": f"# T\n\n{body}\n## References\n\n{refs}\n",
        "structured": {
            "sections": sections,
            "verification": {
                "factual_claims": 20,
                "supported_claims": int(20 * support),
                "support_rate": support,
                "removed_claims": 1,
            },
        },
    }


SOURCES = [{"citation_number": n, "url": f"https://s{n}.example.org/a"} for n in range(1, 9)] + [
    {"citation_number": None, "url": "https://unused.example.org/"}
]


def test_passing_run() -> None:
    s = summarize("t", "standard", RUN, report(), SOURCES)
    assert (s.sources_cited, s.support_rate, s.fabricated_citations) == (8, 0.85, [])
    assert s.missing_sections == []
    assert s.tokens == 1500
    assert check_acceptance(s) == []


def test_marker_without_reference_is_fabricated() -> None:
    s = summarize("t", "standard", RUN, report(markers="[1][9]"), SOURCES)
    assert s.fabricated_citations == ["[9] has no reference entry"]
    assert "1 invalid citations" in check_acceptance(s)


def test_reference_not_from_the_run_is_fabricated() -> None:
    sources = [dict(s) for s in SOURCES]
    sources[2]["url"] = "https://other.example.org/"
    s = summarize("t", "standard", RUN, report(), sources)
    assert s.fabricated_citations == ["[3] is not one of the run's sources"]


def test_failures_are_listed() -> None:
    rep = report(n_refs=5, support=0.7)
    rep["structured"]["sections"][2]["blocks"][0]["claims"][0]["text"] = "Not written: budget."
    s = summarize("t", "standard", RUN | {"status": "failed", "error_code": "x"}, rep, SOURCES)
    problems = check_acceptance(s)
    assert problems == [
        "run did not complete: failed (x)",
        "cites 5 sources, needs >= 8",
        "supported claims 70%, needs >= 80%",
        f"sections not written: {SECTIONS[2][0]}",
    ]


def test_no_report_misses_every_section() -> None:
    s = summarize("t", "quick", RUN | {"status": "failed"}, None, [])
    assert len(s.missing_sections) == 13


def test_resume_rules() -> None:
    assert to_run(None) == "start"
    assert to_run({"run_id": "r", "status": "completed_with_warnings"}) is None
    assert to_run({"run_id": "r", "status": "failed", "error_code": "llm_unavailable"}) == "resume"
    assert to_run({"run_id": "r", "status": "failed", "error_code": "no_evidence"}) is None
    assert to_run({"run_id": "r", "status": "running"}) == "wait"


def test_summary_round_trips_as_json() -> None:
    from dataclasses import asdict

    s = RunSummary(topic_id="t", mode="quick")
    assert RunSummary(**asdict(s)) == s


class _Resp:
    def __init__(self, body: str) -> None:
        self.body = body

    def __enter__(self) -> "_Resp":
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def read(self) -> bytes:
        return self.body.encode()


def test_api_logs_in_again_when_the_token_expires(monkeypatch: pytest.MonkeyPatch) -> None:
    import io
    import urllib.error
    import urllib.request

    from evals.runner import Api

    sent: list[tuple[str, str | None]] = []

    def fake_urlopen(req: urllib.request.Request, timeout: float) -> _Resp:
        auth = req.get_header("Authorization")
        sent.append((req.full_url.rsplit("/v1", 1)[1], auth))
        if req.full_url.endswith("/auth/login"):
            return _Resp('{"access_token": "fresh"}')
        if auth == "Bearer stale":
            raise urllib.error.HTTPError(req.full_url, 401, "expired", {}, io.BytesIO(b"{}"))  # type: ignore[arg-type]
        return _Resp('{"status": "running"}')

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    api = Api("http://api/v1", {"email": "a@b.c", "password": "p"})
    api.token = "stale"
    assert api.request("GET", "/research/1") == {"status": "running"}
    assert sent == [
        ("/research/1", "Bearer stale"),
        ("/auth/login", None),
        ("/research/1", "Bearer fresh"),
    ]

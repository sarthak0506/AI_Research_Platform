"""Tool rails: the allowlist per agent, fetches limited to this run's results, refusals logged."""

from pathlib import Path

import pytest
from app.guardrails import GuardContext
from app.guardrails.tools import (
    TOOL_ALLOWLIST,
    ToolRefusal,
    ToolRefused,
    authorize_tool,
    fetch_refusal,
    refusal_rows,
)

READERS = ("planner", "extractor", "synthesizer", "writer", "verifier", "judge")
AGENTS = Path(__file__).resolve().parents[2] / "app" / "agents"
READER_MODULES = (
    "planner.py",
    "summarize_agent.py",
    "synthesizer.py",
    "writer_agent.py",
    "verifier_agent.py",
)


def test_search_may_fetch_and_readers_may_not() -> None:
    authorize_tool("search", "fetch_url")
    for agent in (*READERS, "unknown_agent"):
        with pytest.raises(ToolRefused, match="not_allowed"):
            authorize_tool(agent, "fetch_url")


def test_reader_agents_have_no_tools() -> None:
    assert all(TOOL_ALLOWLIST[a] == frozenset() for a in READERS)
    for name in READER_MODULES:
        source = (AGENTS / name).read_text()
        for tool_use in ("deps.fetcher", "deps.providers", "search_all(", "fetch_url("):
            assert tool_use not in source, f"{name} uses {tool_use}"


def test_fetch_of_url_not_in_results_refused() -> None:
    allowed = {"https://gov.example.in/report"}
    assert fetch_refusal("https://gov.example.in/report", allowed) is None
    refusal = fetch_refusal("https://elsewhere.example/page?email=a@b.c", allowed)
    assert refusal == ToolRefusal("search", "fetch_url", "not_in_results", "elsewhere.example")


@pytest.mark.parametrize(
    ("url", "reason"),
    [
        ("http://10.0.0.5/admin", "private_address"),
        ("http://127.0.0.1/x", "private_address"),
        ("http://169.254.169.254/latest/meta-data", "private_address"),
        ("https://user:pw@site.example/", "userinfo"),  # pragma: allowlist secret
        ("https://site.example:2375/", "port"),
        ("http://intranet/", "internal_host"),
    ],
)
def test_ip_literal_and_unsafe_urls_refused(url: str, reason: str) -> None:
    refusal = fetch_refusal(url, {url})
    assert refusal is not None
    assert refusal.reason == reason


def test_refusal_rows_keep_only_the_host() -> None:
    ctx = GuardContext(run_id="00000000-0000-0000-0000-0000000000aa")
    [row] = refusal_rows([ToolRefusal("search", "fetch_url", "private_address", "10.0.0.5")], ctx)
    assert (row.stage, row.action, row.detector, row.rule) == (
        "tool",
        "block",
        "tool_policy",
        "private_address",
    )
    assert row.excerpt == "10.0.0.5"
    assert row.details == {"agent": "search", "tool": "fetch_url"}

"""Tool rails (spec §16.3, plan T5.7): which agent may use which tool, and which URLs it may fetch.

Agents here never pick tools through LLM tool calls: the search branch fetches URLs taken from
this run's search results, and the reader agents (planner, extractor, synthesizer, writer,
verifier, judge) only call the LLM gateway. These checks make that a stated, enforced rule
rather than an accident of the code: a refusal raises or is recorded as a ``tool`` event.
"""

import uuid
from collections.abc import Collection
from dataclasses import dataclass
from urllib.parse import urlsplit

from app.db.models.guardrail import GuardrailEvent
from app.guardrails import GuardContext
from app.tools.url_policy import check_url

TOOL_ALLOWLIST: dict[str, frozenset[str]] = {
    "search": frozenset({"web_search", "academic_search", "fetch_url", "extract", "chunk_embed"}),
    "planner": frozenset(),
    "extractor": frozenset(),
    "synthesizer": frozenset(),
    "writer": frozenset(),
    "verifier": frozenset(),
    "judge": frozenset(),
}


class ToolRefused(Exception):
    def __init__(self, agent: str, tool: str, reason: str) -> None:
        super().__init__(f"{agent} may not use {tool}: {reason}")
        self.agent, self.tool, self.reason = agent, tool, reason


@dataclass(frozen=True)
class ToolRefusal:
    agent: str
    tool: str
    reason: str
    host: str  # never the full URL: a query string may carry personal data


def authorize_tool(agent: str, tool: str) -> None:
    if tool not in TOOL_ALLOWLIST.get(agent, frozenset()):
        raise ToolRefused(agent, tool, "not_allowed")


def host_of(url: str) -> str:
    try:
        return (urlsplit(url).hostname or "")[:255]
    except ValueError:
        return ""


def fetch_refusal(url: str, allowed: Collection[str]) -> ToolRefusal | None:
    """Why ``fetch_url`` may not fetch ``url`` (a canonical URL), or None if it may.

    Allowed: a URL from this run's search results (``allowed``) that passes the static URL
    policy (no IP literals for private ranges, internal hosts, odd ports, credentials in URLs).
    """
    if url not in allowed:
        return ToolRefusal("search", "fetch_url", "not_in_results", host_of(url))
    decision = check_url(url)
    if not decision.allowed:
        return ToolRefusal("search", "fetch_url", decision.reason, host_of(url))
    return None


def refusal_rows(refusals: list[ToolRefusal], ctx: GuardContext) -> list[GuardrailEvent]:
    return [
        GuardrailEvent(
            run_id=uuid.UUID(ctx.run_id) if ctx.run_id else None,
            user_id=uuid.UUID(ctx.user_id) if ctx.user_id else None,
            stage="tool",
            action="block",
            detector="tool_policy",
            rule=r.reason[:64],
            environment=ctx.environment,
            excerpt=r.host or None,
            details={"agent": r.agent, "tool": r.tool},
        )
        for r in refusals
    ]

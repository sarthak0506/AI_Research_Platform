"""After verify (spec §6.5 pseudo-code, plan T4.6). Pure: reads only the state and mode limits.

    if budget exhausted:                                    -> evaluate
    if research_gap and loops.search < max_search_loops:   -> targeted_search
    if writing_issue | citation_invalid | contradiction
       and loops.write < max_write_loops:                   -> write_report (revise)
    else                                                    -> evaluate

``evaluate`` leads to ``persist`` (the report is written) and then the ``evaluate`` node.
"""

from typing import Literal

from app.workflows.deps import GraphDeps
from app.workflows.state import ResearchState

Route = Literal["targeted_search", "write_report", "evaluate"]
WRITER_FIXABLE = frozenset({"writing_issue", "citation_invalid", "contradiction"})


def route_after_verify(state: ResearchState, deps: GraphDeps) -> Route:
    verification = state.get("verification") or {}
    if verification.get("budget_exhausted"):
        return "evaluate"
    limits = deps.limits(state["mode"]).loops
    loops = state.get("loops") or {}
    issues = set(verification.get("issue_types", []))
    if "research_gap" in issues and loops.get("search", 0) < limits.verify_to_search:
        return "targeted_search"
    if issues & WRITER_FIXABLE and loops.get("write", 0) < limits.verify_to_writer:
        return "write_report"
    return "evaluate"


def recursion_limit(deps: GraphDeps, mode: str) -> int:
    """Supersteps a run may take: the first pass (9, with plan approval), each search loop (7:
    targeted search to verify), each write loop (2: revise and verify), plus slack (builder's
    call)."""
    loops = deps.limits(mode).loops
    return 9 + 7 * loops.verify_to_search + 2 * loops.verify_to_writer + 10

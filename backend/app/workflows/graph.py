"""The research graph (spec §6) and its Postgres checkpointer (thread_id = run_id)."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import RetryPolicy, Send
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool
from sqlalchemy.exc import DBAPIError, InterfaceError, OperationalError
from valkey.exceptions import ConnectionError as ValkeyConnectionError

from app.agents.plan_approval import approve_plan
from app.agents.planner import plan_research
from app.agents.ranker import rank_and_select
from app.agents.search_agent import search_subquestion
from app.agents.summarize_agent import summarize
from app.agents.synthesizer import synthesize
from app.agents.targeted_search import targeted_search
from app.agents.verifier_agent import verify
from app.agents.writer_agent import write_report
from app.core.settings import Settings
from app.tools.ml_client import MlServiceError
from app.workflows.deps import GraphDeps
from app.workflows.instrument import instrument
from app.workflows.nodes.cache import cache_lookup
from app.workflows.nodes.evaluate import evaluate
from app.workflows.nodes.persist import persist
from app.workflows.routing import route_after_verify
from app.workflows.state import ResearchState

CHECKPOINT_SCHEMA = "langgraph"

# I/O nodes are retried on transient errors (plan T4.7); LLM nodes are not: the client already
# retries and falls back per call, and the runner redelivers when every model is unavailable.
IO_NODES = frozenset({"cache_lookup", "search_subquestion", "rank_and_select", "persist"})


def is_transient(exc: BaseException) -> bool:
    """Failures worth retrying in place: the service may answer on the next attempt."""
    if isinstance(exc, MlServiceError | httpx.TransportError | ValkeyConnectionError):
        return True
    if isinstance(exc, OperationalError | InterfaceError):
        return True
    return isinstance(exc, DBAPIError) and exc.connection_invalidated


RETRY = RetryPolicy(
    max_attempts=3,
    initial_interval=1.0,
    backoff_factor=2.0,
    max_interval=30.0,
    jitter=True,
    retry_on=is_transient,
)


# Node name, agent label, function. Edges are in ``build_graph``.
NODES = [
    ("cache_lookup", "cache", cache_lookup),
    ("plan_research", "planner", plan_research),
    ("approve_plan", "human", approve_plan),
    ("search_subquestion", "search", search_subquestion),
    ("rank_and_select", "ranker", rank_and_select),
    ("summarize", "extractor", summarize),
    ("synthesize", "synthesizer", synthesize),
    ("write_report", "writer", write_report),
    ("verify", "verifier", verify),
    ("targeted_search", "planner", targeted_search),
    ("persist", "persist", persist),
    ("evaluate", "judge", evaluate),
]


def build_graph(
    deps: GraphDeps, checkpointer: BaseCheckpointSaver[Any] | None
) -> CompiledStateGraph[Any, Any, Any, Any]:
    builder: StateGraph[Any] = StateGraph(ResearchState)
    for name, agent, fn in NODES:
        builder.add_node(  # type: ignore[call-overload]
            name,
            instrument(name, agent, fn, deps),
            retry_policy=RETRY if name in IO_NODES else None,
        )
    builder.add_edge(START, "cache_lookup")
    builder.add_conditional_edges(
        "cache_lookup",
        lambda s: END if s.get("cache_hit") else "plan_research",
        ["plan_research", END],
    )
    builder.add_edge("plan_research", "approve_plan")
    builder.add_conditional_edges(
        "approve_plan", lambda s: fan_out_search(s, deps), ["search_subquestion"]
    )
    builder.add_edge("search_subquestion", "rank_and_select")
    builder.add_conditional_edges("rank_and_select", fan_out_summarize, ["summarize", "synthesize"])
    builder.add_edge("summarize", "synthesize")
    builder.add_edge("synthesize", "write_report")
    builder.add_edge("write_report", "verify")
    builder.add_conditional_edges(
        "verify",
        lambda s: route_after_verify(s, deps),
        # the route label "evaluate" means "finish": persist writes the report, then it is scored
        {
            "targeted_search": "targeted_search",
            "write_report": "write_report",
            "evaluate": "persist",
        },
    )
    builder.add_conditional_edges(
        "targeted_search",
        lambda s: fan_out_gap_search(s, deps),
        ["search_subquestion", "rank_and_select"],
    )
    builder.add_edge("persist", "evaluate")
    builder.add_edge("evaluate", END)
    return builder.compile(checkpointer=checkpointer)


def _base(state: ResearchState) -> dict[str, Any]:
    return {k: state[k] for k in ("run_id", "user_id", "topic", "mode")}


def page_budgets(total: int, branches: int) -> list[int]:
    """Split the mode's page cap across sub-questions; earlier ones get the remainder."""
    base, extra = divmod(total, branches)
    return [base + (1 if i < extra else 0) for i in range(branches)]


def fan_out_search(state: ResearchState, deps: GraphDeps) -> list[Send]:
    """One search branch per sub-question (3/5/8 by mode), run in parallel (spec §6.2)."""
    sq_ids = state.get("sub_question_ids", [])
    budgets = page_budgets(deps.limits(state["mode"]).max_pages_fetched, max(1, len(sq_ids)))
    return [
        Send("search_subquestion", _base(state) | {"sq_id": sq, "page_budget": budget})
        for sq, budget in zip(sq_ids, budgets, strict=True)
    ]


def fan_out_gap_search(state: ResearchState, deps: GraphDeps) -> list[Send] | str:
    """Gap loop: search only the thin sub-questions, with their new queries."""
    limits = deps.limits(state["mode"])
    budget = max(2, limits.max_pages_fetched // max(1, limits.sub_questions))
    sends = [
        Send(
            "search_subquestion",
            _base(state) | {"sq_id": sq, "page_budget": budget, "queries": queries},
        )
        for sq, queries in (state.get("gap_queries") or {}).items()
    ]
    return sends or "rank_and_select"  # nothing new to search: re-rank with the extra sources


def fan_out_summarize(state: ResearchState) -> list[Send] | str:
    """One extraction branch per packed batch (each fits the extractor's input budget)."""
    sends = [
        Send("summarize", _base(state) | {"sq_id": b["sq_id"], "chunk_ids": b["chunk_ids"]})
        for b in state.get("extraction_batches", [])
        if b["chunk_ids"]
    ]
    return sends or "synthesize"


def checkpoint_conninfo(settings: Settings, role: str = "app_rw") -> str:
    url = settings.database_url("app_rw" if role == "app_rw" else "app_migrator")
    return (
        url.replace("postgresql+psycopg://", "postgresql://", 1)
        + f"?options=-csearch_path%3D{CHECKPOINT_SCHEMA}"
    )


@asynccontextmanager
async def open_checkpointer(
    settings: Settings, role: str = "app_rw"
) -> AsyncIterator[AsyncPostgresSaver]:
    """Checkpoints live in schema ``langgraph`` (spec §13.1) on a small dedicated pool."""
    async with AsyncConnectionPool(
        checkpoint_conninfo(settings, role),
        min_size=1,
        max_size=4,
        open=False,
        kwargs={"autocommit": True, "prepare_threshold": 0, "row_factory": dict_row},
    ) as pool:
        yield AsyncPostgresSaver(pool)  # type: ignore[arg-type]

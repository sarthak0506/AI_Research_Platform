"""The research graph (spec §6) and its Postgres checkpointer (thread_id = run_id)."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from app.agents.planner import plan_research
from app.agents.ranker import rank_and_select
from app.agents.search_agent import search_subquestion
from app.agents.summarize_agent import summarize
from app.agents.verifier_agent import verify
from app.agents.writer_agent import write_report
from app.core.settings import Settings
from app.workflows.deps import GraphDeps
from app.workflows.instrument import instrument
from app.workflows.nodes.persist import persist
from app.workflows.state import ResearchState

CHECKPOINT_SCHEMA = "langgraph"

# P3 edges (spec plan T3.9); P4 adds the gap loop and parallel branches without renaming nodes
NODES = [
    ("plan_research", "planner", plan_research),
    ("search_subquestion", "search", search_subquestion),
    ("rank_and_select", "ranker", rank_and_select),
    ("summarize", "extractor", summarize),
    ("write_report", "writer", write_report),
    ("verify", "verifier", verify),
    ("persist", "persist", persist),
]


def build_graph(
    deps: GraphDeps, checkpointer: BaseCheckpointSaver[Any] | None
) -> CompiledStateGraph[Any, Any, Any, Any]:
    builder: StateGraph[Any] = StateGraph(ResearchState)
    previous = START
    for name, agent, fn in NODES:
        builder.add_node(name, instrument(name, agent, fn, deps))  # type: ignore[call-overload]
        builder.add_edge(previous, name)
        previous = name
    builder.add_edge(previous, END)
    return builder.compile(checkpointer=checkpointer)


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

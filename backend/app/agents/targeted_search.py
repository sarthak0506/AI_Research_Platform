"""targeted_search (spec §6.5, plan T4.6): one planner call writes new queries for the
sub-questions with thin evidence (at most 5); the graph then searches only those."""

import uuid
from typing import Any

from sqlalchemy import select

from app.db.models import SubQuestion
from app.llm.client import CallContext, NodeError
from app.schemas.research import GapQueries
from app.workflows.deps import GraphDeps
from app.workflows.state import ResearchState

MAX_GAPS = 5


async def targeted_search(state: ResearchState, deps: GraphDeps) -> dict[str, Any]:
    loops = dict(state.get("loops") or {})
    loops["search"] = loops.get("search", 0) + 1
    gaps = [uuid.UUID(g) for g in (state.get("digest") or {}).get("gaps", [])][:MAX_GAPS]
    async with deps.sessions() as session:
        rows = list(
            await session.scalars(
                select(SubQuestion).where(SubQuestion.id.in_(gaps)).order_by(SubQuestion.ordinal)
            )
        )
    refs = {f"S{n + 1}": sq for n, sq in enumerate(rows)}
    prompt = deps.prompts.render(
        "planner.gap_queries",
        {
            "topic": state["topic"],
            "gaps": [
                {"ref": ref, "question": sq.question, "tried": sq.queries}
                for ref, sq in refs.items()
            ],
        },
    )
    ctx = CallContext(
        node="targeted_search",
        run_id=state["run_id"],
        prompt_name=prompt.name,
        prompt_version=prompt.version,
    )
    reset = {"verification": {}, "loops": loops}  # the next draft is new: verify it afresh
    try:
        result = await deps.llm.complete("planner", prompt.messages, GapQueries, ctx=ctx)
    except NodeError:
        return reset | {
            "gap_queries": {},
            "warnings": [{"code": "gap_planning_failed", "sub_questions": len(refs)}],
        }
    planned: dict[str, list[str]] = {}
    async with deps.sessions() as session:
        for item in result.output.items:
            sq = refs.get(item.sq_ref)
            if sq is None:
                continue
            new = [q.strip()[:200] for q in item.queries if q.strip() and q not in sq.queries]
            if new:
                planned[str(sq.id)] = new
                row = await session.get(SubQuestion, sq.id)
                if row is not None:
                    row.queries = [*row.queries, *new]
        await session.commit()
    return reset | {
        "gap_queries": planned,
        "_details": {"gaps": len(refs), "planned": len(planned)},
    }

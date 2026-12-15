"""plan_research (spec §5.1): one planner call; sees the topic only, never web content."""

import uuid
from typing import Any

from sqlalchemy import update
from sqlalchemy.dialects.postgresql import insert

from app.db.models import ResearchRun, SubQuestion
from app.llm.client import CallContext
from app.schemas.plan import ResearchPlan
from app.workflows.deps import GraphDeps
from app.workflows.state import ResearchState, stable_id

MAX_QUERIES_PER_SUB_QUESTION = 2


async def plan_research(state: ResearchState, deps: GraphDeps) -> dict[str, Any]:
    limits = deps.limits(state["mode"])
    prompt = deps.prompts.render(
        "planner.plan",
        {
            "topic": state["topic"],
            "mode_limits": {
                "max_sub_questions": limits.sub_questions,
                "max_queries_per_sub_question": MAX_QUERIES_PER_SUB_QUESTION,
            },
            "memory_hints": [],
            "gap_issues": [],
        },
    )
    ctx = CallContext(
        node="plan_research",
        run_id=state["run_id"],
        prompt_name=prompt.name,
        prompt_version=prompt.version,
    )
    result = await deps.llm.complete("planner", prompt.messages, ResearchPlan, ctx=ctx)
    plan = result.output
    sub_questions = plan.sub_questions[: limits.sub_questions]
    run_id = uuid.UUID(state["run_id"])
    rows = [
        {
            "id": stable_id(run_id, "sq", i),
            "run_id": run_id,
            "ordinal": i,
            "sq_key": f"sq{i + 1}",
            "question": sq.q,
            "queries": sq.queries[:MAX_QUERIES_PER_SUB_QUESTION],
        }
        for i, sq in enumerate(sub_questions)
    ]
    async with deps.sessions() as session:
        await session.execute(insert(SubQuestion).values(rows).on_conflict_do_nothing())
        await session.execute(
            update(ResearchRun)
            .where(ResearchRun.id == run_id)
            .values(
                plan=plan.model_dump(),
                fallback_used=ResearchRun.fallback_used | result.fallback_used,
            )
        )
        await session.commit()
    await deps.events.append(
        state["run_id"],
        "plan",
        {"sub_questions": [{"id": r["sq_key"], "question": r["question"]} for r in rows]},
    )
    return {
        "sub_question_ids": [str(r["id"]) for r in rows],
        "_details": {"sub_questions": len(rows), "served_by": result.model},
    }

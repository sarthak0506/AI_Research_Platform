"""approve_plan (spec §6.4, plan T4.8): wait for the user to approve, edit or reject the plan.

A separate node from plan_research because LangGraph re-runs an interrupted node from its start
on resume: here that costs a database read, not another planner call.
"""

import uuid
from typing import Any

from langgraph.types import interrupt
from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert

from app.db.models import ResearchRun, SubQuestion
from app.schemas.plan import PlanEdits
from app.workflows.control import RunCancelled, needs_plan_approval
from app.workflows.deps import GraphDeps
from app.workflows.state import ResearchState, stable_id


async def approve_plan(state: ResearchState, deps: GraphDeps) -> dict[str, Any]:
    run_id = uuid.UUID(state["run_id"])
    limits = deps.limits(state["mode"])
    async with deps.sessions() as session:
        requested = await session.scalar(
            select(ResearchRun.require_plan_approval).where(ResearchRun.id == run_id)
        )
        rows = list(
            await session.scalars(
                select(SubQuestion)
                .where(SubQuestion.run_id == run_id)
                .order_by(SubQuestion.ordinal)
            )
        )
    if not needs_plan_approval(limits.plan_approval, requested):
        return {"_details": {"approval": "not_required"}}
    answer: dict[str, Any] = interrupt(
        {
            "type": "plan_approval",
            "max_sub_questions": limits.sub_questions,
            "sub_questions": [
                {"id": r.sq_key, "question": r.question, "queries": r.queries} for r in rows
            ],
        }
    )
    decision = answer.get("decision")
    if decision == "reject":
        raise RunCancelled("the plan was rejected")
    if decision != "edit":
        return {"_details": {"approval": "approved"}}
    edits = PlanEdits.model_validate(answer.get("edits") or {})
    ids = await _apply(deps, run_id, rows, edits, limits.sub_questions)
    return {"sub_question_ids": ids, "_details": {"approval": "edited", "sub_questions": len(ids)}}


async def _apply(
    deps: GraphDeps, run_id: uuid.UUID, rows: list[SubQuestion], edits: PlanEdits, cap: int
) -> list[str]:
    """Replace the sub-questions with the edited list. Deterministic ids: re-running after a
    crash writes the same rows."""
    by_key = {r.sq_key: r for r in rows}
    new_rows = []
    for i, item in enumerate(edits.sub_questions[:cap]):
        kept = by_key.get(item.id or "")
        new_rows.append(
            {
                "id": kept.id if kept else stable_id(run_id, "sq-added", i),
                "run_id": run_id,
                "ordinal": i,
                "sq_key": f"sq{i + 1}",
                "question": " ".join(item.question.split()),
                "queries": item.queries,
            }
        )
    async with deps.sessions() as session:
        await session.execute(delete(SubQuestion).where(SubQuestion.run_id == run_id))
        await session.execute(insert(SubQuestion).values(new_rows))
        plan = await session.scalar(select(ResearchRun.plan).where(ResearchRun.id == run_id))
        edited = {
            "sub_questions": [
                {"id": r["sq_key"], "q": r["question"], "queries": r["queries"]} for r in new_rows
            ]
        }
        await session.execute(
            update(ResearchRun)
            .where(ResearchRun.id == run_id)
            .values(plan={**(plan or {}), "edited_by_user": edited})
        )
        await session.commit()
    return [str(r["id"]) for r in new_rows]

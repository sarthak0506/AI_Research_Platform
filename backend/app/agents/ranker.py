"""rank_and_select (spec §5.1): relevance = best chunk similarity to the sub-question embedding."""

import uuid
from typing import Any

from sqlalchemy import func, select, update

from app.agents.search_agent import load_sub_questions
from app.db.models import RunSource, SourceChunk
from app.workflows.deps import GraphDeps
from app.workflows.state import ResearchState

CHUNKS_PER_SUB_QUESTION = 5


async def rank_and_select(state: ResearchState, deps: GraphDeps) -> dict[str, Any]:
    cap = deps.limits(state["mode"]).sources.initial_cap
    run_id = uuid.UUID(state["run_id"])
    sub_questions = await load_sub_questions(deps, state["run_id"])
    vectors = await deps.ml.embed([sq.question for sq in sub_questions])
    candidates = state.get("candidates_by_sq", {})

    ranked: dict[str, list[tuple[str, float]]] = {}
    async with deps.sessions() as session:
        for sq, vec in zip(sub_questions, vectors, strict=True):
            ids = [uuid.UUID(s) for s in candidates.get(str(sq.id), [])]
            if not ids:
                ranked[str(sq.id)] = []
                continue
            similarity = func.max(1 - SourceChunk.embedding.cosine_distance(vec))
            rows = await session.execute(
                select(SourceChunk.source_id, similarity)
                .where(
                    SourceChunk.source_id.in_(ids),
                    SourceChunk.embedding.is_not(None),
                    SourceChunk.quarantined.is_(False),
                )
                .group_by(SourceChunk.source_id)
                .order_by(similarity.desc())
            )
            ranked[str(sq.id)] = [(str(s), float(r)) for s, r in rows.all()]

    # round-robin over sub-questions so each gets its best sources before any gets a second
    selected: dict[str, float] = {}
    queues = {k: list(v) for k, v in ranked.items()}
    while len(selected) < cap and any(queues.values()):
        for queue in queues.values():
            while queue and queue[0][0] in selected:
                queue.pop(0)
            if queue and len(selected) < cap:
                source_id, relevance = queue.pop(0)
                selected[source_id] = relevance

    chunk_ids_by_sq: dict[str, list[str]] = {}
    async with deps.sessions() as session:
        for rank, (source_id, relevance) in enumerate(selected.items(), start=1):
            await session.execute(
                update(RunSource)
                .where(RunSource.run_id == run_id, RunSource.source_id == uuid.UUID(source_id))
                .values(selected=True, rank=rank, relevance_score=round(relevance, 4))
            )
        chosen = [uuid.UUID(s) for s in selected]
        for sq, vec in zip(sub_questions, vectors, strict=True):
            chunk_ids: list[uuid.UUID] = []
            if chosen:
                chunk_ids = list(
                    await session.scalars(
                        select(SourceChunk.id)
                        .where(
                            SourceChunk.source_id.in_(chosen),
                            SourceChunk.embedding.is_not(None),
                            SourceChunk.quarantined.is_(False),
                        )
                        .order_by(SourceChunk.embedding.cosine_distance(vec))
                        .limit(CHUNKS_PER_SUB_QUESTION)
                    )
                )
            chunk_ids_by_sq[str(sq.id)] = [str(c) for c in chunk_ids]
        await session.commit()
    return {
        "selected_source_ids": list(selected),
        "chunk_ids_by_sq": chunk_ids_by_sq,
        "_details": {"selected": len(selected), "cap": cap},
    }

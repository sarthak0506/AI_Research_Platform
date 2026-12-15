"""rank_and_select (spec §5.1, plan T4.2): relevance, credibility and diversity.

Per sub-question, each candidate source gets relevance (its best chunk's similarity to the
sub-question) and credibility (scored when stored); MMR orders them so near-duplicates of an
already-chosen source fall back. Sub-questions then take turns, so each gets its best sources
before any gets another, under the run's cap and ``max_per_domain`` across the whole run.
A gap loop (``loops.search`` > 0) may select ``extra_for_gaps`` more sources.
"""

import uuid
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import distinct_on

from app.agents.search_agent import load_sub_questions
from app.agents.summarize_agent import extraction_budget
from app.db.models import RunSource, Source, SourceChunk
from app.llm.packing import ChunkRef, pack_batches
from app.research.credibility import normalize_domain
from app.research.mmr import Candidate, mmr_select
from app.workflows.deps import GraphDeps
from app.workflows.state import ResearchState

MMR_LAMBDA = 0.7  # builder's call: relevance and quality weigh more than diversity
UNSCORED_CREDIBILITY = 0.4  # a source stored before credibility existed: the default tier


def source_cap(deps: GraphDeps, state: ResearchState) -> int:
    limits = deps.limits(state["mode"]).sources
    gap_loop = state.get("loops", {}).get("search", 0) > 0
    return limits.initial_cap + (limits.extra_for_gaps if gap_loop else 0)


async def _candidates(deps: GraphDeps, ids: list[uuid.UUID], vec: list[float]) -> list[Candidate]:
    distance = SourceChunk.embedding.cosine_distance(vec)
    async with deps.sessions() as session:
        rows = (
            await session.execute(
                select(
                    SourceChunk.source_id,
                    (1 - distance).label("similarity"),
                    SourceChunk.embedding,
                    Source.domain,
                    Source.credibility_score,
                )
                .join(Source, Source.id == SourceChunk.source_id)
                .where(
                    SourceChunk.source_id.in_(ids),
                    SourceChunk.embedding.is_not(None),
                    SourceChunk.quarantined.is_(False),
                )
                .ext(distinct_on(SourceChunk.source_id))
                .order_by(SourceChunk.source_id, distance)
            )
        ).all()
    return [
        Candidate(
            source_id=str(r.source_id),
            domain=r.domain,
            relevance=float(r.similarity),
            credibility=(
                float(r.credibility_score)
                if r.credibility_score is not None
                else UNSCORED_CREDIBILITY
            ),
            vector=[float(x) for x in r.embedding],
        )
        for r in rows
    ]


def select_round_robin(
    ordered: dict[str, list[Candidate]], cap: int, max_per_domain: int
) -> dict[str, Candidate]:
    selected: dict[str, Candidate] = {}
    per_domain: dict[str, int] = {}
    queues = {k: list(v) for k, v in ordered.items()}
    while len(selected) < cap and any(queues.values()):
        for queue in queues.values():
            while queue and (
                queue[0].source_id in selected
                or per_domain.get(normalize_domain(queue[0].domain), 0) >= max_per_domain
            ):
                queue.pop(0)
            if queue and len(selected) < cap:
                chosen = queue.pop(0)
                selected[chosen.source_id] = chosen
                domain = normalize_domain(chosen.domain)
                per_domain[domain] = per_domain.get(domain, 0) + 1
    return selected


async def rank_and_select(state: ResearchState, deps: GraphDeps) -> dict[str, Any]:
    cap = source_cap(deps, state)
    max_per_domain = deps.credibility.max_per_domain
    run_id = uuid.UUID(state["run_id"])
    sub_questions = await load_sub_questions(deps, state["run_id"])
    vectors = await deps.ml.embed([sq.question for sq in sub_questions])
    candidates = state.get("candidates_by_sq", {})

    ordered: dict[str, list[Candidate]] = {}
    for sq, vec in zip(sub_questions, vectors, strict=True):
        ids = [uuid.UUID(s) for s in candidates.get(str(sq.id), [])]
        found = await _candidates(deps, ids, vec) if ids else []
        # full MMR order per sub-question; the run-wide domain cap is applied when taking turns
        ordered[str(sq.id)] = mmr_select(
            found, k=len(found), lambda_=MMR_LAMBDA, max_per_domain=len(found) or 1
        )
    selected = select_round_robin(ordered, cap, max_per_domain)

    per_sq = deps.limits(state["mode"]).chunks_per_sub_question
    budget = extraction_budget(deps)
    done = set(state.get("extracted_chunk_ids", []))
    chunk_ids_by_sq: dict[str, list[str]] = {}
    batches: list[dict[str, Any]] = []
    async with deps.sessions() as session:
        for rank, chosen in enumerate(selected.values(), start=1):
            await session.execute(
                update(RunSource)
                .where(
                    RunSource.run_id == run_id, RunSource.source_id == uuid.UUID(chosen.source_id)
                )
                .values(selected=True, rank=rank, relevance_score=round(chosen.relevance, 4))
            )
        chosen_ids = [uuid.UUID(s) for s in selected]
        for sq, vec in zip(sub_questions, vectors, strict=True):
            if not chosen_ids:
                chunk_ids_by_sq[str(sq.id)] = []
                continue
            distance = SourceChunk.embedding.cosine_distance(vec)
            rows = (
                await session.execute(
                    select(SourceChunk.id, SourceChunk.text, (1 - distance).label("similarity"))
                    .where(
                        SourceChunk.source_id.in_(chosen_ids),
                        SourceChunk.embedding.is_not(None),
                        SourceChunk.quarantined.is_(False),
                    )
                    .order_by(distance)
                    .limit(per_sq)
                )
            ).all()
            chunk_ids_by_sq[str(sq.id)] = [str(r.id) for r in rows]
            refs = [
                ChunkRef(str(r.id), r.text, float(r.similarity))
                for r in rows
                if str(r.id) not in done  # a gap loop extracts only new evidence
            ]
            batches += [
                {"sq_id": str(sq.id), "chunk_ids": [c.chunk_id for c in batch]}
                for batch in pack_batches(refs, budget)
            ]
        await session.commit()
    domains = {normalize_domain(c.domain) for c in selected.values()}
    return {
        "selected_source_ids": list(selected),
        "chunk_ids_by_sq": chunk_ids_by_sq,
        "extraction_batches": batches,
        "_details": {
            "batches": len(batches),
            "batch_budget_tokens": budget.input_tokens,
            "selected": len(selected),
            "cap": cap,
            "domains": len(domains),
            "mean_credibility": round(
                sum(c.credibility for c in selected.values()) / max(1, len(selected)), 3
            ),
        },
    }

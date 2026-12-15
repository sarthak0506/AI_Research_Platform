"""synthesize (plan T4.4): near-duplicate clusters, conflicts and coverage per sub-question.

Deterministic first: findings are embedded and clustered (the best-sourced member represents a
cluster and is what the writer sees; the others count as corroboration). Numeric and direction
conflicts are found by code. Pairs that look like the same claim but cannot be settled that way
go to the model in one batched call, which may only label them; it never decides which side is
right. A sub-question with fewer than 2 findings or a single domain is a gap.
"""

import uuid
from collections import defaultdict
from typing import Any

from sqlalchemy import select, update

from app.db.models import Finding, Source, SubQuestion
from app.llm.client import CallContext, NodeError
from app.research.conflicts import (
    FindingLite,
    ambiguous_pairs,
    cluster_near_duplicates,
    coverage,
    numeric_conflicts,
)
from app.schemas.research import ConflictJudgements
from app.tools.extract import estimate_tokens
from app.workflows.budget import (
    WRITER_RESERVE_CALLS,
    WRITER_RESERVE_S,
    WRITER_RESERVE_TOKENS,
    load_budget,
)
from app.workflows.deps import GraphDeps
from app.workflows.state import ResearchState

MAX_LLM_PAIRS = 20
SYNTH_MAX_OUT = 1500  # config/llm.yaml synthesizer max_tokens
UNSCORED_CREDIBILITY = 0.4


async def _load(deps: GraphDeps, ids: list[str]) -> list[FindingLite]:
    if not ids:
        return []
    async with deps.sessions() as session:
        rows = (
            await session.execute(
                select(
                    Finding.id,
                    Finding.sub_question_id,
                    Finding.source_id,
                    Finding.statement,
                    Finding.quote,
                    Finding.kind,
                    Source.domain,
                    Source.credibility_score,
                )
                .join(Source, Source.id == Finding.source_id)
                .where(Finding.id.in_([uuid.UUID(i) for i in ids]))
            )
        ).all()
    order = {fid: n for n, fid in enumerate(ids)}
    rows = sorted(rows, key=lambda r: order[str(r.id)])
    vectors = await deps.ml.embed([r.statement for r in rows]) if rows else []
    return [
        FindingLite(
            finding_id=str(r.id),
            sq_id=str(r.sub_question_id),
            source_id=str(r.source_id),
            domain=r.domain,
            statement=r.statement,
            quote=r.quote,
            kind=r.kind,
            vector=v,
            credibility=(
                float(r.credibility_score)
                if r.credibility_score is not None
                else UNSCORED_CREDIBILITY
            ),
        )
        for r, v in zip(rows, vectors, strict=True)
    ]


async def _confirm(
    deps: GraphDeps,
    state: ResearchState,
    by_id: dict[str, FindingLite],
    pairs: list[tuple[str, str]],
    warnings: list[dict[str, Any]],
) -> list[dict[str, str]]:
    """One batched model call labels ambiguous pairs; only ``conflict`` labels are kept."""
    refs = {f"P{n + 1}": pair for n, pair in enumerate(pairs[:MAX_LLM_PAIRS])}
    prompt = deps.prompts.render(
        "synthesizer.conflicts",
        {
            "pairs": [
                {
                    "ref": ref,
                    "a_statement": by_id[a].statement,
                    "a_quote": by_id[a].quote,
                    "a_source": by_id[a].domain,
                    "b_statement": by_id[b].statement,
                    "b_quote": by_id[b].quote,
                    "b_source": by_id[b].domain,
                }
                for ref, (a, b) in refs.items()
            ]
        },
    )
    budget = await load_budget(deps, state["run_id"], state["mode"])
    need = estimate_tokens(" ".join(m["content"] for m in prompt.messages)) + SYNTH_MAX_OUT
    if not budget.can_afford(
        1 + WRITER_RESERVE_CALLS, need + WRITER_RESERVE_TOKENS, WRITER_RESERVE_S
    ):
        warnings.append(
            budget.as_warning(budget.exhausted() or "reserve_for_writer", "skipped_conflict_check")
        )
        return []
    ctx = CallContext(
        node="synthesize",
        run_id=state["run_id"],
        prompt_name=prompt.name,
        prompt_version=prompt.version,
    )
    try:
        result = await deps.llm.complete(
            "synthesizer", prompt.messages, ConflictJudgements, ctx=ctx
        )
    except NodeError:
        warnings.append({"code": "conflict_check_failed", "pairs": len(refs)})
        return []
    found = []
    for judgement in result.output.judgements:
        pair = refs.get(judgement.pair_ref)
        if pair is not None and judgement.verdict == "conflict":
            found.append({"a": pair[0], "b": pair[1], "reason": judgement.reason, "by": "llm"})
    return found


async def synthesize(state: ResearchState, deps: GraphDeps) -> dict[str, Any]:
    findings = await _load(deps, state.get("finding_ids", []))
    warnings: list[dict[str, Any]] = []
    by_sq: dict[str, list[FindingLite]] = defaultdict(list)
    for f in findings:
        by_sq[f.sq_id].append(f)

    clusters: dict[str, str] = {}
    for items in by_sq.values():
        clusters |= cluster_near_duplicates(items)
    representatives = [
        f for f in findings if clusters.get(f.finding_id, f.finding_id) == f.finding_id
    ]

    # Conflicts across the whole run (the same measure may come up under two sub-questions),
    # between cluster representatives only: duplicates agree by construction.
    conflicts = [
        {"a": a, "b": b, "reason": reason, "by": "numbers"}
        for a, b, reason in numeric_conflicts(representatives)
    ]
    settled = {frozenset((c["a"], c["b"])) for c in conflicts}
    unsettled = [p for p in ambiguous_pairs(representatives) if frozenset(p) not in settled]
    if unsettled:
        by_id = {f.finding_id: f for f in findings}
        conflicts += await _confirm(deps, state, by_id, unsettled, warnings)

    async with deps.sessions() as session:
        sub_questions = list(
            await session.scalars(
                select(SubQuestion).where(SubQuestion.run_id == uuid.UUID(state["run_id"]))
            )
        )
        labels = {str(sq.id): coverage(by_sq.get(str(sq.id), [])) for sq in sub_questions}
        for sq in sub_questions:
            sq.coverage = labels[str(sq.id)]
        for fid, rep in clusters.items():
            await session.execute(
                update(Finding).where(Finding.id == uuid.UUID(fid)).values(cluster_id=rep)
            )
        await session.commit()

    gaps = [sq for sq, label in labels.items() if label == "gap"]
    if gaps:
        warnings.append({"code": "coverage_gaps", "sub_questions": len(gaps)})
    return {
        "digest": {
            "representatives": [f.finding_id for f in representatives],
            "conflicts": conflicts,
            "coverage": labels,
            "gaps": gaps,
        },
        "warnings": warnings,
        "_details": {
            "findings": len(findings),
            "clusters": len(representatives),
            "conflicts": len(conflicts),
            "llm_pairs": min(len(unsettled), MAX_LLM_PAIRS),
            "gaps": len(gaps),
        },
    }

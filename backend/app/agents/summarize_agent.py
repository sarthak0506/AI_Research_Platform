"""summarize (spec §5.2, plan T4.3): extractor calls over packed batches of chunks.

``rank_and_select`` packs each sub-question's top chunks into batches that fit the extractor's
input budget (``extraction_budget``) and the graph runs one branch per batch. Only findings whose
quote is found in the chunk (and whose numbers are in the quote) are kept.
"""

import asyncio
import uuid
from collections import Counter
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from app.db.models import Finding, Source, SourceChunk, SubQuestion
from app.guardrails.signatures import match_signatures
from app.llm.aliases import resolve_alias
from app.llm.client import CallContext, NodeError
from app.llm.packing import ChunkRef, PackBudget, pack_budget, split_chunk
from app.reports.renderer import strip_urls
from app.research.quotes import QUOTE_MIN_SCORE, normalize, numbers_in_quote, quote_match_score
from app.schemas.research import ExtractedFinding, ExtractedFindings
from app.tools.extract import estimate_tokens
from app.workflows.budget import (
    WRITER_RESERVE_CALLS,
    WRITER_RESERVE_S,
    WRITER_RESERVE_TOKENS,
    load_budget,
)
from app.workflows.deps import GraphDeps
from app.workflows.state import ResearchState, stable_id

MAX_FINDINGS_PER_CALL = 6
EXTRACTOR_MAX_OUT = 2000  # config/llm.yaml extractor max_tokens (repo test keeps them equal)
MAX_QUOTE_CHARS = 300  # spec §5.2
MAX_STATEMENT_CHARS = 400
PACK_SAFETY_MARGIN = 500
# Longest sub-question the planner may write (schema), used to size the prompt's fixed part.
SUB_QUESTION_PLACEHOLDER = "x" * 300


def extraction_budget(deps: GraphDeps) -> PackBudget:
    """Input tokens for chunk text in one extractor call: the tightest model in the chain (its
    context or TPM), minus the reply allowance, a margin and the prompt's own fixed text."""
    fixed = deps.prompts.render(
        "extractor.findings",
        {
            "sub_question": SUB_QUESTION_PLACEHOLDER,
            "max_findings": MAX_FINDINGS_PER_CALL,
            "chunks": [],
        },
    )
    overhead = estimate_tokens(" ".join(m["content"] for m in fixed.messages))
    chain = resolve_alias(deps.llm.config, "extractor", deps.llm.overrides).chain
    budgets = [
        pack_budget(p, EXTRACTOR_MAX_OUT, PACK_SAFETY_MARGIN + overhead)
        for p in chain
        if p.max_context_tokens or p.quota.get("tpm")
    ]
    if not budgets:
        raise ValueError("no extractor model has a context or TPM limit to pack against")
    return min(budgets, key=lambda b: b.input_tokens)


def _check(finding: ExtractedFinding, chunk_text: str) -> tuple[float, str | None]:
    if len(finding.quote) > MAX_QUOTE_CHARS:
        return 0.0, "quote_too_long"
    if len(finding.statement) > MAX_STATEMENT_CHARS:
        return 0.0, "statement_too_long"
    score = quote_match_score(finding.quote, chunk_text)
    if score < QUOTE_MIN_SCORE:
        return score, "quote_mismatch"
    if finding.kind == "statistic" and not (
        finding.numbers and numbers_in_quote([n.value for n in finding.numbers], finding.quote)
    ):
        return score, "number_not_in_quote"
    return score, None


def is_flagged(deps: GraphDeps, injection_score: float | None, text: str) -> bool:
    """An excerpt the extractor gets with ``flagged="true"``: the injection classifier scored it
    at or above ``RETRIEVED_FLAG_THRESHOLD``, or it matches a known injection pattern."""
    scored = (
        injection_score is not None and injection_score >= deps.settings.RETRIEVED_FLAG_THRESHOLD
    )
    return scored or bool(match_signatures(text))


async def _load_batch(
    deps: GraphDeps, chunk_ids: list[str]
) -> list[tuple[str, uuid.UUID, uuid.UUID, str, str, bool]]:
    """(ref text id, chunk id, source id, domain, text, flagged) in batch order; ``<id>#p<n>``
    is a piece of an oversized chunk, cut exactly as the packer cut it."""
    base = [uuid.UUID(c.split("#", 1)[0]) for c in chunk_ids]
    async with deps.sessions() as session:
        rows = (
            await session.execute(
                select(
                    SourceChunk.id,
                    SourceChunk.text,
                    SourceChunk.source_id,
                    SourceChunk.injection_score,
                    Source.domain,
                )
                .join(Source, Source.id == SourceChunk.source_id)
                .where(SourceChunk.id.in_(base))
            )
        ).all()
    by_id = {r.id: r for r in rows}
    budget = extraction_budget(deps) if any("#" in c for c in chunk_ids) else None
    out = []
    for cid, bid in zip(chunk_ids, base, strict=True):
        row = by_id.get(bid)
        if row is None:
            continue
        text = row.text
        if budget is not None and "#" in cid:
            pieces = {p.chunk_id: p.text for p in split_chunk(ChunkRef(str(bid), text, 0), budget)}
            text = pieces.get(cid, text)
        flagged = is_flagged(deps, row.injection_score, text)
        out.append((cid, row.id, row.source_id, row.domain, text, flagged))
    return out


async def summarize(state: ResearchState, deps: GraphDeps) -> dict[str, Any]:
    """One branch per packed batch of one sub-question's chunks (``Send``)."""
    run_id = uuid.UUID(state["run_id"])
    kept: list[str] = []
    dropped: Counter[str] = Counter()
    warnings: list[dict[str, Any]] = []
    details: dict[str, Any] = {"chunks": len(state["chunk_ids"])}
    async with deps.sessions() as session:
        sq = await session.get(SubQuestion, uuid.UUID(state["sq_id"]))
    batch = await _load_batch(deps, state["chunk_ids"])
    if sq is None or not batch:
        return {"finding_ids": [], "_details": details | {"findings": 0}}
    refs = {f"C{i + 1}": item for i, item in enumerate(batch)}
    prompt = deps.prompts.render(
        "extractor.findings",
        {
            "sub_question": sq.question,
            "max_findings": MAX_FINDINGS_PER_CALL,
            "chunks": [
                {"ref": ref, "source": it[3], "text": it[4], "flagged": it[5]}
                for ref, it in refs.items()
            ],
        },
    )
    budget = await load_budget(deps, state["run_id"], state["mode"])
    need = estimate_tokens(" ".join(m["content"] for m in prompt.messages)) + EXTRACTOR_MAX_OUT
    if not budget.can_afford(
        1 + WRITER_RESERVE_CALLS, need + WRITER_RESERVE_TOKENS, WRITER_RESERVE_S
    ):
        reason = budget.exhausted() or "reserve_for_writer"
        warnings.append(budget.as_warning(reason, f"skipped_extraction:{sq.sq_key}"))
        return {"finding_ids": [], "warnings": warnings, "_details": details | {"findings": 0}}
    ctx = CallContext(
        node="summarize",
        run_id=state["run_id"],
        prompt_name=prompt.name,
        prompt_version=prompt.version,
    )
    try:
        result = await deps.llm.complete("extractor", prompt.messages, ExtractedFindings, ctx=ctx)
    except NodeError as exc:
        warnings.append(
            {
                "code": "extraction_failed",
                "sub_question": sq.sq_key,
                "reason": exc.attempts[-1][1] if exc.attempts else "unknown",
            }
        )
        return {"finding_ids": [], "warnings": warnings, "_details": details | {"findings": 0}}
    values = []
    for finding in result.output.findings:
        item = refs.get(finding.chunk_ref)
        if item is None:
            dropped["unknown_chunk"] += 1
            continue
        _, chunk_id, source_id, _, text, _ = item
        score, problem = await asyncio.to_thread(_check, finding, text)
        if problem:
            dropped[problem] += 1
            continue
        statement, urls = strip_urls(finding.statement)
        if urls:
            dropped["urls_stripped"] += urls  # counted, finding kept without the URL
        finding_id = stable_id(run_id, chunk_id, normalize(finding.quote))
        values.append(
            {
                "id": finding_id,
                "run_id": run_id,
                "sub_question_id": sq.id,
                "source_id": source_id,
                "chunk_id": chunk_id,
                "statement": statement,
                "kind": finding.kind,
                "quote": finding.quote,
                "quote_match_score": score,
                "numbers": [n.model_dump() for n in finding.numbers],
                "entities": finding.entities,
            }
        )
        kept.append(str(finding_id))
    if values:
        # Parallel batches can extract the same quote from a chunk two sub-questions share: the
        # same finding id. Rows go in id order so concurrent inserts lock keys in one order and
        # one waits for the other, instead of deadlocking (seen in the integration suite).
        unique = {v["id"]: v for v in values}
        async with deps.sessions() as session:
            await session.execute(
                insert(Finding)
                .values(sorted(unique.values(), key=lambda v: v["id"]))
                .on_conflict_do_nothing()
            )
            await session.commit()
    return {
        "finding_ids": kept,
        "extracted_chunk_ids": [c.split("#", 1)[0] for c in state["chunk_ids"]],
        "warnings": warnings,
        "_details": details | {"findings": len(kept), "dropped": dict(dropped)},
    }

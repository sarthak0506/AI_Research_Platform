"""summarize (spec §5.2): one extractor call per sub-question; only quote-validated findings."""

import asyncio
import uuid
from collections import Counter
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from app.db.models import Finding, Source, SourceChunk, SubQuestion
from app.llm.client import CallContext, NodeError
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


async def summarize(state: ResearchState, deps: GraphDeps) -> dict[str, Any]:
    """One branch per sub-question (``Send``) with that sub-question's selected chunk ids."""
    run_id = uuid.UUID(state["run_id"])
    kept: list[str] = []
    dropped: Counter[str] = Counter()
    warnings: list[dict[str, Any]] = []
    async with deps.sessions() as session:
        sq_row = await session.get(SubQuestion, uuid.UUID(state["sq_id"]))
    for sq in [sq_row] if sq_row is not None else []:
        ids = [uuid.UUID(c) for c in state["chunk_ids"]]
        if not ids:
            continue
        async with deps.sessions() as session:
            rows = (
                await session.execute(
                    select(SourceChunk.id, SourceChunk.text, SourceChunk.source_id, Source.domain)
                    .join(Source, Source.id == SourceChunk.source_id)
                    .where(SourceChunk.id.in_(ids))
                )
            ).all()
        by_id = {r.id: r for r in rows}
        ordered = [by_id[i] for i in ids if i in by_id]
        refs = {f"C{i + 1}": row for i, row in enumerate(ordered)}
        prompt = deps.prompts.render(
            "extractor.findings",
            {
                "sub_question": sq.question,
                "max_findings": MAX_FINDINGS_PER_CALL,
                "chunks": [
                    {"ref": ref, "source": row.domain, "text": row.text}
                    for ref, row in refs.items()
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
            continue
        ctx = CallContext(
            node="summarize",
            run_id=state["run_id"],
            prompt_name=prompt.name,
            prompt_version=prompt.version,
        )
        try:
            result = await deps.llm.complete(
                "extractor", prompt.messages, ExtractedFindings, ctx=ctx
            )
        except NodeError as exc:
            warnings.append(
                {
                    "code": "extraction_failed",
                    "sub_question": sq.sq_key,
                    "reason": exc.attempts[-1][1] if exc.attempts else "unknown",
                }
            )
            continue
        values = []
        for finding in result.output.findings:
            row = refs.get(finding.chunk_ref)
            if row is None:
                dropped["unknown_chunk"] += 1
                continue
            score, problem = await asyncio.to_thread(_check, finding, row.text)
            if problem:
                dropped[problem] += 1
                continue
            statement, urls = strip_urls(finding.statement)
            if urls:
                dropped["urls_stripped"] += urls  # counted, finding kept without the URL
            finding_id = stable_id(run_id, row.id, normalize(finding.quote))
            values.append(
                {
                    "id": finding_id,
                    "run_id": run_id,
                    "sub_question_id": sq.id,
                    "source_id": row.source_id,
                    "chunk_id": row.id,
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
            async with deps.sessions() as session:
                await session.execute(insert(Finding).values(values).on_conflict_do_nothing())
                await session.commit()
    return {
        "finding_ids": kept,
        "warnings": warnings,
        "_details": {"findings": len(kept), "dropped": dict(dropped)},
    }

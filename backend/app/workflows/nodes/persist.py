"""persist (spec §5.3, §13.2, plan T4.9): final clean-up, the 13 sections, report v1, claims with
their checks, citation numbers, run totals and final status."""

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import (
    AgentExecution,
    Claim,
    Finding,
    GuardrailEvent,
    LlmCall,
    Report,
    ResearchRun,
    RunSource,
    Source,
    SubQuestion,
)
from app.guardrails import GuardContext
from app.guardrails.events import event_rows
from app.guardrails.output import MIN_GROUNDING, grounding_blocks, sanitize_markdown
from app.reports.renderer import ReferenceEntry, build_citation_map, render_markdown
from app.reports.sections import (
    RunFacts,
    assemble,
    conflicting_evidence,
    finalize,
    limitations,
    methodology,
)
from app.research.confidence import confidence_label
from app.workflows.deps import GraphDeps
from app.workflows.instrument import run_totals
from app.workflows.state import ResearchState, stable_id


def _claim_checks(result: dict[str, Any]) -> dict[str, Any]:
    return {
        "p_entail": result.get("p_entail"),
        "llm_verdict": result.get("llm_verdict"),
        "confidence": result.get("confidence"),
        "confidence_label": result.get("label"),
        "issue_type": result.get("issue_type"),
    }


async def _facts(
    deps: GraphDeps, state: ResearchState, verification: dict[str, Any], cited: int
) -> RunFacts:
    run_id = uuid.UUID(state["run_id"])
    async with deps.sessions() as session:
        n_sq = await session.scalar(
            select(func.count()).select_from(SubQuestion).where(SubQuestion.run_id == run_id)
        )
        candidates = await session.scalar(
            select(
                func.coalesce(func.sum(AgentExecution.details["candidates"].as_integer()), 0)
            ).where(
                AgentExecution.run_id == run_id,
                AgentExecution.node == "search_subquestion",
                AgentExecution.status == "completed",
            )
        )
        stored, selected = (
            await session.execute(
                select(func.count(), func.count().filter(RunSource.selected.is_(True))).where(
                    RunSource.run_id == run_id
                )
            )
        ).one()
        n_findings = await session.scalar(
            select(func.count()).select_from(Finding).where(Finding.run_id == run_id)
        )
        models = list(
            await session.scalars(
                select(LlmCall.model)
                .where(LlmCall.run_id == run_id, LlmCall.status == "ok")
                .distinct()
                .order_by(LlmCall.model)
            )
        )
    claims = verification.get("claims", {})
    return RunFacts(
        mode=state["mode"],
        sub_questions=int(n_sq or 0),
        candidates=int(candidates or 0),
        sources_stored=int(stored),
        sources_selected=int(selected),
        sources_cited=cited,
        findings=int(n_findings or 0),
        factual_claims=int(verification.get("factual_claims", len(claims))),
        supported_claims=sum(1 for c in claims.values() if c["verdict"] == "supported"),
        models=models,
        nli_model=deps.settings.NLI_MODEL,
        search_providers=[p.name for p in deps.providers],
    )


def overall_label(verification: dict[str, Any], kept: set[str]) -> str | None:
    """The report's label: mean confidence of the factual claims that stayed, with the same
    source rule as a claim (most claims need two independent sources, or a tier-1 source)."""
    results = [r for cid, r in verification.get("claims", {}).items() if cid in kept]
    if not results:
        return None
    mean = sum(r["confidence"] for r in results) / len(results)
    multi = sum(1 for r in results if r.get("independent_sources", 1) >= 2) * 2 >= len(results)
    return confidence_label(mean, 2 if multi else 1, any(r.get("tier1") for r in results))


def _text_slots(draft: dict[str, Any]) -> list[tuple[Any, Any]]:
    """Every text of the structured report a reader can see, as (container, key) pairs so masked
    text can be written back: the title, paragraph claims, and table captions, headers and cells.
    The API returns the structured report, so masking only the Markdown would not be enough."""
    slots: list[tuple[Any, Any]] = []
    if draft.get("title"):
        slots.append((draft, "title"))
    for sec in draft["sections"]:
        for block in sec["blocks"]:
            if block.get("type") == "paragraph":
                slots += [(claim, "text") for claim in block["claims"]]
            elif block.get("type") == "table":
                if block.get("caption"):
                    slots.append((block, "caption"))
                columns = block.get("columns", [])
                slots += [(columns, i) for i in range(len(columns))]
                slots += [(row, i) for row in block.get("rows", []) for i in range(len(row))]
    return slots


async def _mask_output(
    deps: GraphDeps,
    state: ResearchState,
    draft: dict[str, Any],
    markdown: str,
    session: AsyncSession,
    warnings: list[dict[str, Any]],
) -> str:
    """Mask secrets and contact/identity numbers in the Markdown and in every visible text of the
    stored structured report (not only what is rendered); record what was masked."""
    slots = _text_slots(draft)
    texts = [markdown, *(str(container[key]) for container, key in slots)]
    ctx = GuardContext(run_id=state["run_id"], user_id=state["user_id"])
    decision = await deps.guardrails.check("output", texts, ctx)
    masked = decision.masked_texts or texts
    if decision.action == "allow":
        return markdown
    for (container, key), text in zip(slots, masked[1:], strict=True):
        container[key] = text
    session.add_all(event_rows("output", decision, ctx, excerpts=masked))
    kinds = sorted({f.rule for f in decision.findings})
    warnings.append({"code": "output_masked", "kinds": kinds})
    return masked[0]


async def persist(state: ResearchState, deps: GraphDeps) -> dict[str, Any]:
    run_id = uuid.UUID(state["run_id"])
    verification = state.get("verification", {})
    digest = state.get("digest") or {}
    draft, removed = finalize(state["draft"], verification)
    async with deps.sessions() as session:
        statements = {
            str(fid): text
            for fid, text in (
                await session.execute(
                    select(Finding.id, Finding.statement).where(Finding.run_id == run_id)
                )
            ).all()
        }
        thin = [
            q
            for sq_id, q in (
                await session.execute(
                    select(SubQuestion.id, SubQuestion.question).where(SubQuestion.run_id == run_id)
                )
            ).all()
            if str(sq_id) in set(digest.get("gaps", []))
        ]
    warnings = list(state.get("warnings", []))
    if removed:
        warnings.append({"code": "claims_unsupported_removed", "count": len(removed)})
    deterministic = {
        "conflicting_evidence": conflicting_evidence(
            state["run_id"], digest.get("conflicts", []), statements
        ),
        "limitations_unresolved": limitations(state["run_id"], removed, thin, warnings),
    }
    reason = (
        "the run reached its budget limit before this section was written"
        if draft.get("degraded")
        else "the writer did not produce this section"
    )
    draft = assemble(state["run_id"], draft, deterministic, reason)
    claims = verification.get("claims", {})
    # run-level checks, stored with the report (evaluation reads them; spec §17)
    draft["verification"] = {
        "factual_claims": verification.get("factual_claims", len(claims)),
        "supported_claims": sum(1 for c in claims.values() if c["verdict"] == "supported"),
        "support_rate": verification.get("support_rate"),
        "removed_claims": len(removed),
        "issue_types": verification.get("issue_types", []),
        "nli_model": deps.settings.NLI_MODEL,
    }
    async with deps.sessions() as session:
        finding_source = {
            str(f): str(s)
            for f, s in (
                await session.execute(
                    select(Finding.id, Finding.source_id).where(Finding.run_id == run_id)
                )
            ).all()
        }
        numbers = build_citation_map(draft, finding_source)
        facts = await _facts(deps, state, verification, len(numbers))
        sections = draft["sections"]
        at = next(i for i, sec in enumerate(sections) if sec["key"] == "methodology")
        sections[at] = methodology(state["run_id"], facts)
        kept = {
            c["claim_id"]
            for sec in sections
            for b in sec["blocks"]
            if b.get("type") == "paragraph"
            for c in b["claims"]
        }
        sources = (
            await session.scalars(
                select(Source).where(Source.id.in_([uuid.UUID(s) for s in numbers]))
            )
        ).all()
        references = {
            str(s.id): ReferenceEntry(
                str(s.id), s.title, s.publisher, s.domain, s.url, s.published_at, s.source_type
            )
            for s in sources
        }
        markdown = render_markdown(
            draft, finding_source, numbers, references, datetime.now(UTC).date().isoformat()
        )
        allowed = {s.url for s in sources} | {s.canonical_url for s in sources}
        markdown, cleaned = sanitize_markdown(markdown, allowed)
        if cleaned:
            warnings.append({"code": "output_sanitized", **cleaned})
        markdown = await _mask_output(deps, state, draft, markdown, session, warnings)
        blocked = grounding_blocks(draft["verification"])
        if blocked:
            rate = draft["verification"]["support_rate"]
            warnings.append({"code": "report_blocked", "reason": "grounding", "support_rate": rate})
            session.add(
                GuardrailEvent(
                    run_id=run_id,
                    user_id=uuid.UUID(state["user_id"]),
                    stage="output",
                    action="block",
                    detector="grounding",
                    rule=f"support_rate_below_{MIN_GROUNDING}",
                    score=rate,
                )
            )
        report_id = stable_id(run_id, "report", 1)
        await session.execute(
            insert(Report)
            .values(
                id=report_id,
                run_id=run_id,
                user_id=uuid.UUID(state["user_id"]),
                version=1,
                title=draft["title"],
                structured=draft,
                markdown=markdown,
                status="blocked" if blocked else "final",
                confidence_label=overall_label(verification, kept),
            )
            .on_conflict_do_nothing()
        )
        claims = [
            {
                "id": uuid.UUID(c["claim_id"]),
                "report_id": report_id,
                "section_key": s["key"],
                "ordinal": i,
                "text": c["text"],
                "kind": c["kind"],
                "finding_ids": [uuid.UUID(f) for f in c["finding_ids"]],
                "verdict": verification.get("verdicts", {}).get(c["claim_id"])
                or ("connective" if c["kind"] == "connective" else None),
                **_claim_checks(verification.get("claims", {}).get(c["claim_id"], {})),
            }
            for s in draft["sections"]
            for b in s["blocks"]
            if b.get("type") == "paragraph"
            for i, c in enumerate(b["claims"])
        ]
        if claims:
            await session.execute(insert(Claim).values(claims).on_conflict_do_nothing())
        for source_id, n in numbers.items():
            await session.execute(
                update(RunSource)
                .where(RunSource.run_id == run_id, RunSource.source_id == uuid.UUID(source_id))
                .values(citation_number=n)
            )
        totals = await run_totals(session, run_id)
        status = "blocked" if blocked else "completed_with_warnings" if warnings else "completed"
        await session.execute(
            update(ResearchRun)
            .where(ResearchRun.id == run_id)
            .values(
                status=status,
                finished_at=datetime.now(UTC),
                warnings=warnings,
                **totals,
            )
        )
        await session.commit()
    if blocked:
        await deps.events.append(state["run_id"], "run_blocked", {"reason": "grounding"})
    else:
        await deps.events.append(state["run_id"], "report_ready", {"report_id": str(report_id)})
    await deps.events.append(state["run_id"], "status", {"status": status})
    return {
        "report_id": str(report_id),
        "_details": {"citations": len(numbers), "claims": len(claims), "status": status},
    }

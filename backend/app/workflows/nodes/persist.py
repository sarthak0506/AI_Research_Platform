"""persist (spec §5.3, §13.2): report v1, claims, citation numbers, run totals and final status."""

import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert

from app.db.models import Claim, Finding, LlmCall, Report, ResearchRun, RunSource, Source
from app.reports.renderer import ReferenceEntry, build_citation_map, render_markdown
from app.workflows.deps import GraphDeps
from app.workflows.state import ResearchState, stable_id


async def persist(state: ResearchState, deps: GraphDeps) -> dict[str, Any]:
    run_id = uuid.UUID(state["run_id"])
    draft = state["draft"]
    verification = state.get("verification", {})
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
                status="final",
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
                "verdict": verification.get("verdicts", {}).get(c["claim_id"]),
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
        calls, tin, tout, cost, fallback = (
            await session.execute(
                select(
                    func.count(),
                    func.coalesce(func.sum(LlmCall.input_tokens), 0),
                    func.coalesce(func.sum(LlmCall.output_tokens), 0),
                    func.coalesce(func.sum(LlmCall.est_cost_usd), 0),
                    func.coalesce(func.bool_or(LlmCall.fallback_used), False),
                ).where(LlmCall.run_id == run_id)
            )
        ).one()
        warnings = state.get("warnings", [])
        status = "completed_with_warnings" if warnings else "completed"
        await session.execute(
            update(ResearchRun)
            .where(ResearchRun.id == run_id)
            .values(
                status=status,
                finished_at=datetime.now(UTC),
                llm_calls=int(calls),
                input_tokens=int(tin),
                output_tokens=int(tout),
                est_cost_usd=Decimal(cost),
                fallback_used=bool(fallback),
                warnings=warnings,
            )
        )
        await session.commit()
    await deps.events.append(state["run_id"], "report_ready", {"report_id": str(report_id)})
    await deps.events.append(state["run_id"], "status", {"status": status})
    return {
        "report_id": str(report_id),
        "_details": {"citations": len(numbers), "claims": len(claims), "status": status},
    }

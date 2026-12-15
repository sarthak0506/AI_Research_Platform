"""verify (spec §5.4, checks 1-2 in Phase 3): citations exist and their quotes matched."""

import copy
import uuid
from typing import Any

from sqlalchemy import select

from app.db.models import Finding
from app.research.verify import remove_invalid, verify_draft
from app.workflows.deps import GraphDeps
from app.workflows.state import ResearchState


async def verify(state: ResearchState, deps: GraphDeps) -> dict[str, Any]:
    draft = copy.deepcopy(state["draft"])
    async with deps.sessions() as session:
        rows = await session.execute(
            select(Finding.id, Finding.quote_match_score).where(
                Finding.run_id == uuid.UUID(state["run_id"])
            )
        )
        scores = {str(fid): float(score) for fid, score in rows.all()}
    result = verify_draft(draft, scores)
    cleaned = remove_invalid(draft, result)
    removed = sum(1 for v in result.verdicts.values() if v == "citation_invalid")
    warnings = [{"code": "claims_removed", "count": removed}] if removed else []
    verification = {
        "verdicts": result.verdicts,
        "support_rate": round(result.support_rate, 4),
        "factual_claims": result.factual_claims,
        "issues": result.issues[:50],
        "unresolved": [],
    }
    return {
        "draft": cleaned,
        "verification": verification,
        "warnings": warnings,
        "_details": {"support_rate": verification["support_rate"], "removed": removed},
    }

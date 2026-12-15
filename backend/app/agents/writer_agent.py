"""write_report (spec §5.3): five writer calls (four in parallel), then deterministic sections.

The model cites findings as ``F1..Fn``; code maps them to finding ids, drops unknown refs and
strips any URL the model writes. Methodology and References are written by code from run data.
"""

import copy
import uuid
from typing import Any

from sqlalchemy import select

from app.agents.search_agent import load_sub_questions
from app.core.aio import gather_or_cancel
from app.db.models import Finding, Source
from app.llm.client import CallContext
from app.reports.renderer import strip_urls
from app.schemas.research import DraftSection, RevisedSections, WriterSections
from app.tools.extract import estimate_tokens
from app.workflows.budget import WRITER_RESERVE_TOKENS, load_budget
from app.workflows.deps import GraphDeps
from app.workflows.instrument import RunAborted
from app.workflows.routing import WRITER_FIXABLE
from app.workflows.state import ResearchState, stable_id

REPORT_SECTIONS = [
    "executive_summary",
    "introduction",
    "research_objectives",
    "methodology",
    "key_findings",
    "detailed_analysis",
    "advantages_limitations",
    "challenges",
    "future_opportunities",
    "conflicting_evidence",
    "limitations_unresolved",
    "conclusion",
    "references",
]

# spec §5.3 call plan; the executive summary is written last, from everything before it
CALLS: list[tuple[list[tuple[str, str]], bool]] = [
    ([("key_findings", "4-7 sentences on the most important, best-supported findings")], False),
    (
        [
            ("introduction", "context and why the topic matters, 2-4 sentences"),
            ("research_objectives", "the questions this report answers: {objectives}"),
        ],
        False,
    ),
    (
        [
            (
                "detailed_analysis",
                "the evidence organised by theme, one paragraph per theme; "
                "a table only if findings give comparable numbers",
            )
        ],
        False,
    ),
    (
        [
            ("advantages_limitations", "benefits and drawbacks the evidence shows"),
            ("challenges", "obstacles and risks the evidence shows"),
            ("future_opportunities", "outlook and forecasts the evidence supports"),
        ],
        False,
    ),
    (
        [
            ("conclusion", "what the evidence adds up to, 3-5 sentences"),
            ("executive_summary", "3-5 sentences summarising the whole report for a busy reader"),
        ],
        True,
    ),
]
MAX_PRIOR_CHARS = 2500


async def _findings(deps: GraphDeps, ids: list[str]) -> list[dict[str, Any]]:
    async with deps.sessions() as session:
        rows = (
            await session.execute(
                select(
                    Finding.id,
                    Finding.statement,
                    Finding.kind,
                    Source.domain,
                    Finding.sub_question_id,
                )
                .join(Source, Source.id == Finding.source_id)
                .where(Finding.id.in_([uuid.UUID(i) for i in ids]))
            )
        ).all()
    order = {fid: i for i, fid in enumerate(ids)}
    rows = sorted(rows, key=lambda r: order[str(r.id)])
    return [
        {
            "ref": f"F{i + 1}",
            "id": str(r.id),
            "statement": r.statement,
            "kind": r.kind,
            "source": r.domain,
        }
        for i, r in enumerate(rows)
    ]


def _convert(
    section: DraftSection, refs: dict[str, str], run_id: str, stats: dict[str, int]
) -> dict[str, Any]:
    blocks: list[dict[str, Any]] = []
    ordinal = 0
    for paragraph in section.paragraphs:
        claims = []
        for claim in paragraph.claims:
            text, urls = strip_urls(claim.text)
            stats["urls_stripped"] += urls
            ids = [refs[r] for r in claim.finding_refs if r in refs]
            stats["unknown_refs"] += len(claim.finding_refs) - len(ids)
            if not text:
                continue
            claims.append(
                {
                    "claim_id": str(stable_id(run_id, section.key, ordinal)),
                    "text": text,
                    "kind": claim.kind,
                    "finding_ids": list(dict.fromkeys(ids)),
                }
            )
            ordinal += 1
        if claims:
            blocks.append({"type": "paragraph", "claims": claims})
    for table in section.tables:
        ids = [refs[r] for r in table.finding_refs if r in refs]
        if ids:  # a table without valid evidence is dropped, not published
            blocks.append(
                {
                    "type": "table",
                    "caption": strip_urls(table.caption)[0],
                    "columns": [strip_urls(c)[0] for c in table.columns],
                    "rows": [[strip_urls(c)[0] for c in row] for row in table.rows],
                    "finding_ids": ids,
                }
            )
    return {"key": section.key, "heading": strip_urls(section.heading)[0], "blocks": blocks}


def _keep(
    written: dict[str, dict[str, Any]],
    output: WriterSections,
    sections: list[tuple[str, str]],
    refs: dict[str, str],
    run_id: str,
    stats: dict[str, int],
) -> None:
    wanted = {k for k, _ in sections}
    for section in output.sections:
        if section.key in wanted and section.key not in written:
            written[section.key] = _convert(section, refs, run_id, stats)


def _evidence_list(
    state: ResearchState, findings: list[dict[str, Any]], warning: dict[str, Any]
) -> dict[str, Any]:
    """Degraded report when the budget cannot cover the writer: the validated findings, each with
    its own citation, and a disclosure. Nothing is synthesised, so nothing is invented."""
    run_id = state["run_id"]
    claims = [
        {
            "claim_id": str(stable_id(run_id, "key_findings", i)),
            "text": f["statement"],
            "kind": "factual",
            "finding_ids": [f["id"]],
        }
        for i, f in enumerate(findings)
    ]
    disclosure = (
        f"This run reached its {str(warning['reason']).replace('_', ' ')} before the narrative "
        "report could be written, so the quote-validated findings are listed as extracted, "
        "without synthesis, comparison or conclusions."
    )
    disclosure_claim = {
        "claim_id": str(stable_id(run_id, "key_findings", "disclosure")),
        "text": disclosure,
        "kind": "connective",
        "finding_ids": [],
    }
    # Methodology and Limitations are added by persist from run data, like every report's.
    sections = [
        {
            "key": "key_findings",
            "heading": "Key Findings",
            "blocks": [{"type": "paragraph", "claims": [disclosure_claim]}]
            + [{"type": "paragraph", "claims": [c]} for c in claims],
        }
    ]
    return {
        "draft": {"title": state["topic"][:200], "sections": sections, "degraded": True},
        "warnings": [warning],
        "_details": {"degraded": True, "sections": len(sections)},
    }


def _prior_text(sections: dict[str, dict[str, Any]]) -> str:
    text = " ".join(
        c["text"] for s in sections.values() for b in s["blocks"] for c in b.get("claims", [])
    )
    return text[:MAX_PRIOR_CHARS]


REVISE_SECTIONS_PER_CALL = 3
REVISE_MAX_OUT = 4000  # config/llm.yaml writer max_tokens


async def _revise(
    state: ResearchState, deps: GraphDeps, findings: list[dict[str, Any]]
) -> dict[str, Any]:
    """Rewrite only the sections the verifier flagged (spec §6.5 write loop)."""
    verification = state.get("verification") or {}
    loops = dict(state.get("loops") or {})
    loops["write"] = loops.get("write", 0) + 1
    draft = copy.deepcopy(state["draft"])
    refs = {f["ref"]: f["id"] for f in findings}
    ref_of = {f["id"]: f["ref"] for f in findings}
    problems: dict[str, list[dict[str, str]]] = {}
    for issue in verification.get("issues", []):
        if issue["type"] in WRITER_FIXABLE and issue.get("section"):
            problems.setdefault(issue["section"], []).append(
                {"text": issue.get("text", ""), "detail": issue["detail"]}
            )
    by_key = {sec["key"]: sec for sec in draft["sections"]}
    keys = [k for k in problems if k in by_key]
    stats = {"urls_stripped": 0, "unknown_refs": 0}
    warnings: list[dict[str, Any]] = []
    revised = 0
    for start in range(0, len(keys), REVISE_SECTIONS_PER_CALL):
        group = keys[start : start + REVISE_SECTIONS_PER_CALL]
        prompt = deps.prompts.render(
            "writer.revise",
            {
                "topic": state["topic"],
                "sections": [
                    {
                        "key": k,
                        "heading": by_key[k]["heading"],
                        "claims": [
                            {
                                "text": c["text"],
                                "refs": [ref_of[f] for f in c["finding_ids"] if f in ref_of],
                            }
                            for b in by_key[k]["blocks"]
                            if b.get("type") == "paragraph"
                            for c in b["claims"]
                        ],
                        "problems": problems[k],
                    }
                    for k in group
                ],
                "findings": findings,
            },
        )
        budget = await load_budget(deps, state["run_id"], state["mode"])
        need = estimate_tokens(" ".join(m["content"] for m in prompt.messages)) + REVISE_MAX_OUT
        if not budget.can_afford(1, need):
            warnings.append(
                budget.as_warning(
                    budget.exhausted() or "insufficient_for_revision", "skipped_revision"
                )
            )
            break
        ctx = CallContext(
            node="write_report",
            run_id=state["run_id"],
            prompt_name=prompt.name,
            prompt_version=prompt.version,
        )
        output = (
            await deps.llm.complete("writer", prompt.messages, RevisedSections, ctx=ctx)
        ).output
        for section in output.sections:
            if section.key in group:
                new = _convert(section, refs, state["run_id"], stats)
                by_key[section.key].update(blocks=new["blocks"])
                revised += 1
    if stats["urls_stripped"]:
        warnings.append({"code": "llm_urls_stripped", "count": stats["urls_stripped"]})
    return {
        "draft": draft,
        "loops": loops,
        "warnings": warnings,
        "_details": {"revision": loops["write"], "sections_revised": revised, **stats},
    }


async def write_report(state: ResearchState, deps: GraphDeps) -> dict[str, Any]:
    digest = state.get("digest") or {}
    # cluster representatives only: duplicates of a finding add corroboration, not new text
    findings = await _findings(deps, digest.get("representatives") or state.get("finding_ids", []))
    if not findings:
        raise RunAborted("no_evidence", "no quote-validated findings to write from")
    if state.get("draft") and (state.get("verification") or {}).get("issues"):
        return await _revise(state, deps, findings)
    budget = await load_budget(deps, state["run_id"], state["mode"])
    if not budget.can_afford(len(CALLS), WRITER_RESERVE_TOKENS):
        reason = budget.exhausted() or "insufficient_for_writer"
        return _evidence_list(state, findings, budget.as_warning(reason, "evidence_list_report"))
    refs = {f["ref"]: f["id"] for f in findings}
    ref_of = {f["id"]: f["ref"] for f in findings}
    conflicts = [
        {"a": ref_of[c["a"]], "b": ref_of[c["b"]], "reason": c["reason"]}
        for c in digest.get("conflicts", [])
        if c["a"] in ref_of and c["b"] in ref_of
    ]
    sub_questions = await load_sub_questions(deps, state["run_id"])
    thin = [sq.question for sq in sub_questions if str(sq.id) in set(digest.get("gaps", []))]
    objectives = "; ".join(sq.question for sq in sub_questions)
    written: dict[str, dict[str, Any]] = {}
    stats = {"urls_stripped": 0, "unknown_refs": 0}
    title: str | None = None

    async def call(sections: list[tuple[str, str]], want_title: bool) -> WriterSections:
        specs = [{"key": k, "instruction": i.format(objectives=objectives)} for k, i in sections]
        prompt = deps.prompts.render(
            "writer.sections",
            {
                "topic": state["topic"],
                "sections": specs,
                "want_title": want_title,
                "prior": _prior_text(written),
                "findings": findings,
                "conflicts": conflicts,
                "thin": thin,
            },
        )
        ctx = CallContext(
            node="write_report",
            run_id=state["run_id"],
            prompt_name=prompt.name,
            prompt_version=prompt.version,
        )
        return (await deps.llm.complete("writer", prompt.messages, WriterSections, ctx=ctx)).output

    # Body sections in parallel (the client's per-model slots cap concurrency at 2), then the
    # conclusion and executive summary, which are written from the body.
    body, last = CALLS[:-1], CALLS[-1]
    outputs = await gather_or_cancel(call(sections, t) for sections, t in body)
    for output, (sections, _) in zip(outputs, body, strict=True):
        _keep(written, output, sections, refs, state["run_id"], stats)
    final = await call(*last)
    _keep(written, final, last[0], refs, state["run_id"], stats)
    if final.title:
        title = strip_urls(final.title)[0]
    draft = {
        "title": title or state["topic"][:200],
        "sections": [written[k] for k in REPORT_SECTIONS if k in written],
    }
    warnings = []
    if stats["urls_stripped"]:
        warnings.append({"code": "llm_urls_stripped", "count": stats["urls_stripped"]})
    return {
        "draft": draft,
        "warnings": warnings,
        "_details": {**stats, "sections": len(draft["sections"])},
    }

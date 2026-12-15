"""evaluate (spec §17, plan T6.4): score the stored report, after ``persist``.

Evidence and deterministic metrics come from the verifier's results and the stored report; the
judge adds relevance, coherence and part of completeness when the budget allows. The result is
one ``evaluations`` row and one ``evaluation_metrics`` row per metric; ``reports.overall_score``
and ``reports.cache_eligible`` are set from it. The run's status was decided by ``persist`` and
is not changed here: a failure while evaluating is stored as an evaluation that says so, never as
a failed run, because the report is already written.
"""

import uuid
from datetime import UTC, datetime
from typing import Any

import structlog
from sqlalchemy import select, update

from app.cache.semantic_cache import run_versions
from app.db.models import (
    Claim,
    Evaluation,
    EvaluationMetric,
    Finding,
    LlmCall,
    Report,
    ResearchRun,
    RunSource,
    Source,
    SubQuestion,
)
from app.evaluation.eligibility import cache_eligible
from app.evaluation.judge import JudgeOutcome, run_judge
from app.evaluation.metrics import (
    ClaimView,
    SourceView,
    citation_correctness,
    citation_markers,
    completeness,
    coverage,
    factual_consistency,
    grounding_score,
    hallucination_risk,
    readability_structure,
    source_quality,
)
from app.evaluation.scoring import MetricResult, apply_gates, overall_score
from app.research.quantities import matched_numbers
from app.workflows.deps import GraphDeps
from app.workflows.instrument import run_totals
from app.workflows.state import ResearchState, stable_id

log = structlog.get_logger(__name__)

EVALUATOR_VERSION = "1.0"
WRITING_NODES = ("write_report", "verify")
JUDGE_NOTICE = "A language model's assessment, not a check of the facts."


def _year(published: str | None) -> int | None:
    if published and published[:4].isdigit():
        return int(published[:4])
    return None


def _draft_claims(draft: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    return [
        (section["key"], claim)
        for section in draft.get("sections", [])
        for block in section.get("blocks", [])
        if block.get("type") == "paragraph"
        for claim in block.get("claims", [])
        if claim.get("kind") == "factual"
    ]


def claim_views(
    draft: dict[str, Any],
    verification: dict[str, Any],
    findings: dict[str, tuple[str, str, str]],
    kept: set[str],
) -> list[ClaimView]:
    """Every factual claim the verifier judged.

    ``findings`` maps a finding id to (sub-question id, source domain, quote)."""
    verdicts = verification.get("verdicts", {})
    results = verification.get("claims", {})
    views = []
    for section, claim in _draft_claims(draft):
        cid = claim["claim_id"]
        if cid not in verdicts:
            continue
        cited = [findings[f] for f in claim.get("finding_ids", []) if f in findings]
        quotes = tuple(q for _, _, q in cited)
        matched, total = matched_numbers(claim["text"], list(quotes))
        views.append(
            ClaimView(
                claim_id=cid,
                section=results.get(cid, {}).get("section", section),
                verdict=verdicts[cid],
                text=claim["text"],
                quotes=quotes,
                p_entail=results.get(cid, {}).get("p_entail"),
                numbers_ok=matched == total,
                in_report=cid in kept,
                sub_questions=frozenset(sq for sq, _, _ in cited),
                domains=frozenset(d for _, d, _ in cited),
            )
        )
    return views


def judge_metrics(judge: JudgeOutcome) -> list[MetricResult]:
    out = []
    for name, criterion, label in (
        ("R", "relevance", "Answer relevance"),
        ("H", "coherence", "Coherence"),
    ):
        score = judge.scores.get(criterion)
        explanation = (
            judge.reasons.get(criterion, "")
            if score is not None
            else f"Judge skipped: {judge.skipped_reason or 'no score returned'}."
        )
        out.append(MetricResult(name, label, "judge", score, explanation, {"notice": JUDGE_NOTICE}))
    return out


async def evaluate(state: ResearchState, deps: GraphDeps) -> dict[str, Any]:
    run_id = uuid.UUID(state["run_id"])
    report_id = uuid.UUID(state["report_id"])
    evaluation_id = stable_id(run_id, "evaluation", 1)
    async with deps.sessions() as session:
        if await session.get(Evaluation, evaluation_id) is not None:  # replay: already stored
            return {"_details": {"replayed": True}}
    try:
        return await _evaluate(state, deps, run_id, report_id, evaluation_id)
    except Exception as exc:  # the report exists: record why it has no score instead of failing
        log.exception("evaluation_failed", run_id=state["run_id"])
        await _store(
            deps,
            Evaluation(
                id=evaluation_id,
                run_id=run_id,
                report_id=report_id,
                user_id=uuid.UUID(state["user_id"]),
                labels=["Evaluation failed"],
                judge_alias=deps.evaluation.judge.alias,
                weights_version=deps.evaluation.version,
                evaluator_version=EVALUATOR_VERSION,
                notes={"error": type(exc).__name__},
            ),
            [],
        )
        return {
            "evaluation": {"id": str(evaluation_id), "overall": None},
            "_details": {"failed": True},
        }


async def _evaluate(
    state: ResearchState,
    deps: GraphDeps,
    run_id: uuid.UUID,
    report_id: uuid.UUID,
    evaluation_id: uuid.UUID,
) -> dict[str, Any]:
    cfg = deps.evaluation
    async with deps.sessions() as session:
        report = await session.get(Report, report_id)
        if report is None:
            raise LookupError("report not found")
        sub_questions = (
            await session.execute(
                select(SubQuestion.id, SubQuestion.question)
                .where(SubQuestion.run_id == run_id)
                .order_by(SubQuestion.ordinal)
            )
        ).all()
        findings = {
            str(fid): (str(sq), domain, quote)
            for fid, sq, domain, quote in (
                await session.execute(
                    select(Finding.id, Finding.sub_question_id, Source.domain, Finding.quote)
                    .join(Source, Source.id == Finding.source_id)
                    .where(Finding.run_id == run_id)
                )
            ).all()
        }
        cited = (
            await session.execute(
                select(
                    RunSource.citation_number,
                    Source.domain,
                    Source.credibility_score,
                    Source.published_at,
                )
                .join(Source, Source.id == RunSource.source_id)
                .where(RunSource.run_id == run_id, RunSource.citation_number.is_not(None))
            )
        ).all()
        kept = {
            str(c)
            for c in await session.scalars(select(Claim.id).where(Claim.report_id == report_id))
        }
        warnings = await session.scalar(
            select(ResearchRun.warnings).where(ResearchRun.id == run_id)
        )
        fallback_models = sorted(
            set(
                await session.scalars(
                    select(LlmCall.model).where(
                        LlmCall.run_id == run_id,
                        LlmCall.node.in_(WRITING_NODES),
                        LlmCall.status == "ok",
                        LlmCall.fallback_used.is_(True),
                    )
                )
            )
        )
    verification = state.get("verification") or {}
    claims = claim_views(state.get("draft") or {}, verification, findings, kept)
    sections = report.structured.get("sections", [])
    references = {int(n) for n, *_ in cited if n is not None}
    grounding = grounding_score(claims, cfg)
    citations, fabricated = citation_correctness(
        citation_markers(report.markdown), references, claims, cfg
    )
    cov, cov_details = coverage([str(sq) for sq, _ in sub_questions], claims, cfg)
    safety_passed = report.status != "blocked"
    if not deps.settings.EVALUATION_ENABLED:
        judge = JudgeOutcome(skipped_reason="judge disabled (EVALUATION_ENABLED=false)")
    elif safety_passed:
        judge = await run_judge(
            deps,
            state,
            cfg,
            sub_questions=[q for _, q in sub_questions],
            title=report.title,
            sections=sections,
        )
    else:
        judge = JudgeOutcome(skipped_reason="report blocked by the output rails")
    metrics = [
        grounding,
        citations,
        factual_consistency(claims),
        completeness(cov, cov_details, judge.scores.get("completeness"), cfg),
        source_quality(
            [SourceView(d, c, _year(p)) for _, d, c, p in cited], datetime.now(UTC).year, cfg
        ),
        *judge_metrics(judge),
        readability_structure(sections, report.markdown, len(references), cfg),
    ]
    scores = {m.name: m.score for m in metrics}
    judge_skipped = scores["R"] is None and scores["H"] is None
    result = apply_gates(
        overall_score(scores, cfg),
        scores,
        cfg,
        safety_passed=safety_passed,
        fabricated_citation=fabricated,
        judge_skipped=judge_skipped,
        fallback_models=fallback_models,
    )
    risk = hallucination_risk(claims, cfg)
    warning_codes = {w.get("code") for w in warnings or []}
    eligibility = cache_eligible(
        overall=result.overall,
        grounding=grounding.score,
        safety_passed=safety_passed,
        contradicted=sum(1 for c in claims if c.verdict == "contradicted"),
        # removed claims are listed under "Limitations & Unresolved Claims"; claims that stay
        # unverified carry a visible badge: both are disclosed by construction (persist)
        unresolved=sum(1 for c in claims if not c.in_report)
        + sum(
            1
            for cid in kept
            if verification.get("claims", {}).get(cid, {}).get("label") == "Unverified"
        ),
        unresolved_disclosed=True,
        budget_truncated="budget_warning" in warning_codes
        or bool((state.get("draft") or {}).get("degraded")),
        min_overall=deps.settings.CACHE_MIN_QUALITY,
        cfg=cfg,
    )
    evaluation = Evaluation(
        id=evaluation_id,
        run_id=run_id,
        report_id=report_id,
        user_id=uuid.UUID(state["user_id"]),
        overall_score=result.overall,
        band=result.band,
        labels=result.labels,
        gates=result.gates,
        hallucination_risk=risk.value,
        hallucination_band=risk.band,
        cache_eligible=eligibility.eligible,
        eligibility_reasons=eligibility.reasons,
        judge_alias=cfg.judge.alias,
        judge_models=sorted(set(judge.models)),
        judge_skipped_reason=judge.skipped_reason if judge_skipped else None,
        weights_version=cfg.version,
        evaluator_version=EVALUATOR_VERSION,
        notes={
            "judge_calls": judge.calls,
            "judge_report_truncated": judge.truncated,
            "hallucination": risk.details,
        },
    )
    rows = [
        EvaluationMetric(
            id=stable_id(evaluation_id, m.name),
            evaluation_id=evaluation_id,
            name=m.name,
            label=m.label,
            kind=m.kind,
            score=m.score,
            weight=cfg.weights[m.name],
            passed=None if m.score is None else m.score >= cfg.pass_at[m.name],
            explanation=m.explanation,
            details=m.details,
        )
        for m in metrics
    ]
    await _store(deps, evaluation, rows, judge_called=judge.calls > 0)
    if result.overall is not None:  # scores on the run's trace (no-op unless tracing is on)
        deps.tracer.score(state["run_id"], "overall", result.overall, comment=result.band)
    for m in metrics:
        if m.score is not None:
            deps.tracer.score(state["run_id"], f"metric_{m.name}", m.score, comment=m.label)
    if eligibility.eligible and deps.cache is not None:
        await _cache(deps, state, run_id, report_id, result.overall)
    await deps.events.append(
        state["run_id"],
        "evaluation_ready",
        {"overall": result.overall, "band": result.band, "labels": result.labels},
    )
    return {
        "evaluation": {
            "id": str(evaluation_id),
            "overall": result.overall,
            "band": result.band,
            "cache_eligible": eligibility.eligible,
        },
        "_details": {
            "overall": result.overall,
            "band": result.band,
            "judge_calls": judge.calls,
            "failed": [r.name for r in rows if r.passed is False],
        },
    }


async def _cache(
    deps: GraphDeps,
    state: ResearchState,
    run_id: uuid.UUID,
    report_id: uuid.UUID,
    quality: float,
) -> None:
    """Offer an eligible report to the semantic cache. A cache failure is logged, never raised."""
    if deps.cache is None:
        return
    try:
        async with deps.sessions() as session:
            run = await session.get(ResearchRun, run_id)
        if run is None:
            return
        await deps.cache.store(
            run_id=run_id,
            user_id=run.user_id,
            report_id=report_id,
            query=state["topic"],
            mode=state["mode"],
            versions=run_versions(run, deps.settings),
            quality=quality,
        )
    except Exception:
        log.exception("cache_store_failed", run_id=state["run_id"])


async def _store(
    deps: GraphDeps,
    evaluation: Evaluation,
    rows: list[EvaluationMetric],
    *,
    judge_called: bool = False,
) -> None:
    async with deps.sessions() as session:
        session.add(evaluation)
        session.add_all(rows)
        await session.flush()
        await session.execute(
            update(Report)
            .where(Report.id == evaluation.report_id)
            .values(
                overall_score=evaluation.overall_score,
                cache_eligible=bool(evaluation.cache_eligible),
            )
        )
        if judge_called:  # the judge's calls belong in the run's totals
            totals = await run_totals(session, evaluation.run_id)
            await session.execute(
                update(ResearchRun).where(ResearchRun.id == evaluation.run_id).values(**totals)
            )
        await session.commit()

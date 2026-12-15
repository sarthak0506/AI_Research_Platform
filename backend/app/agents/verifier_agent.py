"""verify (spec §5.4, plan T4.5): seven checks, in order.

1. structural: a factual claim cites findings of this run;
2. quote integrity: each cited quote matched its chunk (>= 0.92);
3. NLI: premise = the cited quote with a little surrounding text, hypothesis = the claim;
4. numbers: every number in the claim appears in a cited quote (units normalised);
5. the model, for claims in the ambiguous zone only, up to 10 claims per call;
6. cross-claim contradictions between claims that cite different evidence;
7. coverage: sub-questions the synthesizer marked as gaps.

Checks 1-2 remove claims at once (citation_invalid). The rest give each claim a verdict,
confidence and issue type; the router decides whether a loop can fix them, and ``persist``
removes what is still unsupported at the end. Results are cached per claim text, so a revision
loop re-checks only the sentences that changed.
"""

import copy
import hashlib
import uuid
from typing import Any

from sqlalchemy import select

from app.db.models import Finding, Source, SourceChunk
from app.llm.client import CallContext, NodeError
from app.research.claims import ClaimSignals, decide, issue_type
from app.research.confidence import LLM_CLAIMS_PER_CALL, needs_llm_check
from app.research.conflicts import FindingLite, numeric_conflicts
from app.research.credibility import domain_tier, normalize_domain
from app.research.quantities import numbers_consistent
from app.research.verify import remove_invalid, verify_draft
from app.schemas.research import ClaimChecks
from app.tools.extract import estimate_tokens
from app.workflows.budget import load_budget
from app.workflows.deps import GraphDeps
from app.workflows.state import ResearchState

CONTEXT_CHARS = 150  # premise = this much of the chunk before the quote, then the quote
MAX_PREMISES = 3  # cited findings scored by NLI per claim
VERIFIER_MAX_OUT = 1500  # config/llm.yaml verifier max_tokens
MAX_ISSUES = 50
UNSCORED_CREDIBILITY = 0.4


def _key(claim: dict[str, Any]) -> str:
    return f"{claim['claim_id']}:{hashlib.sha256(claim['text'].encode()).hexdigest()[:12]}"


def _context(quote: str, chunk: str | None) -> str:
    """The NLI premise: the quote, after up to ``CONTEXT_CHARS`` of the text before it (which can
    say what "it" or "the rate" refers to), starting at a word.

    Nothing after the quote: nli-deberta-v3-small rates a claim neutral when the premise goes on
    past it. Measured with the reference tokenizer: a verbatim claim followed by one more sentence
    scored 0.07 entailment instead of 0.99; the same sentence before the claim left it at 0.99.
    """
    if not chunk or (at := chunk.find(quote)) < 0:
        return quote
    start = max(0, at - CONTEXT_CHARS)
    if start > 0:
        space = chunk.find(" ", start, at)
        start = space + 1 if space >= 0 else at
    return chunk[start : at + len(quote)]


async def _evidence(deps: GraphDeps, run_id: uuid.UUID) -> dict[str, dict[str, Any]]:
    async with deps.sessions() as session:
        rows = (
            await session.execute(
                select(
                    Finding.id,
                    Finding.quote,
                    Finding.quote_match_score,
                    Finding.cluster_id,
                    Finding.sub_question_id,
                    SourceChunk.text,
                    Source.domain,
                    Source.credibility_score,
                )
                .join(Source, Source.id == Finding.source_id)
                .outerjoin(SourceChunk, SourceChunk.id == Finding.chunk_id)
                .where(Finding.run_id == run_id)
            )
        ).all()
    return {
        str(r.id): {
            "quote": r.quote,
            "score": float(r.quote_match_score or 0.0),
            "cluster": r.cluster_id or str(r.id),
            "sq": str(r.sub_question_id),
            "premise": _context(r.quote, r.text),
            "domain": normalize_domain(r.domain),
            "credibility": (
                float(r.credibility_score)
                if r.credibility_score is not None
                else UNSCORED_CREDIBILITY
            ),
        }
        for r in rows
    }


def _factual(draft: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    return [
        (section["key"], claim)
        for section in draft["sections"]
        for block in section["blocks"]
        if block.get("type") == "paragraph"
        for claim in block["claims"]
        if claim["kind"] == "factual"
    ]


async def _llm_checks(
    deps: GraphDeps,
    state: ResearchState,
    zone: list[dict[str, Any]],
    evidence: dict[str, dict[str, Any]],
    warnings: list[dict[str, Any]],
) -> dict[str, str]:
    verdicts: dict[str, str] = {}
    for start in range(0, len(zone), LLM_CLAIMS_PER_CALL):
        batch = {f"K{n + 1}": c for n, c in enumerate(zone[start : start + LLM_CLAIMS_PER_CALL])}
        prompt = deps.prompts.render(
            "verifier.claims",
            {
                "claims": [
                    {
                        "ref": ref,
                        "text": claim["text"],
                        "quotes": [
                            {"source": evidence[f]["domain"], "text": evidence[f]["quote"]}
                            for f in claim["finding_ids"][:MAX_PREMISES]
                            if f in evidence
                        ],
                    }
                    for ref, claim in batch.items()
                ]
            },
        )
        budget = await load_budget(deps, state["run_id"], state["mode"])
        need = estimate_tokens(" ".join(m["content"] for m in prompt.messages)) + VERIFIER_MAX_OUT
        if not budget.can_afford(1, need):
            warnings.append(
                budget.as_warning(
                    budget.exhausted() or "insufficient_for_check",
                    f"skipped_model_check:{len(zone) - start}_claims",
                )
            )
            break
        ctx = CallContext(
            node="verify",
            run_id=state["run_id"],
            prompt_name=prompt.name,
            prompt_version=prompt.version,
        )
        try:
            result = await deps.llm.complete("verifier", prompt.messages, ClaimChecks, ctx=ctx)
        except NodeError:
            warnings.append({"code": "model_check_failed", "claims": len(batch)})
            continue
        for check in result.output.checks:
            if check.claim_ref in batch:
                verdicts[_key(batch[check.claim_ref])] = check.verdict
    return verdicts


async def _cross_claim(
    deps: GraphDeps, claims: list[tuple[str, dict[str, Any]]], digest: dict[str, Any]
) -> list[tuple[str, str, str]]:
    """Pairs of claims that state different values or directions for the same thing, unless
    the synthesizer already recorded that conflict in the evidence (then it is reported)."""
    if len(claims) < 2:
        return []
    vectors = await deps.ml.embed([c["text"] for _, c in claims])
    lite = [
        FindingLite(c["claim_id"], key, c["claim_id"], "", c["text"], "", "claim", v, 0.0)
        for (key, c), v in zip(claims, vectors, strict=True)
    ]
    known = {frozenset((x["a"], x["b"])) for x in digest.get("conflicts", [])}
    by_id = {c["claim_id"]: c for _, c in claims}
    found = []
    for a, b, reason in numeric_conflicts(lite):
        pairs = {
            frozenset((x, y)) for x in by_id[a]["finding_ids"] for y in by_id[b]["finding_ids"]
        }
        if not pairs & known:
            found.append((a, b, reason))
    return found


async def verify(state: ResearchState, deps: GraphDeps) -> dict[str, Any]:
    run_id = uuid.UUID(state["run_id"])
    draft = copy.deepcopy(state["draft"])
    digest = state.get("digest") or {}
    previous = state.get("verification") or {}
    cache: dict[str, dict[str, Any]] = dict(previous.get("cache", {}))
    warnings: list[dict[str, Any]] = []
    evidence = await _evidence(deps, run_id)

    where = {
        c["claim_id"]: (sec["key"], c["text"])
        for sec in draft["sections"]
        for b in sec["blocks"]
        if b.get("type") == "paragraph"
        for c in b["claims"]
    }
    # 1-2. structural and quote integrity: such claims are removed now
    structural = verify_draft(draft, {f: e["score"] for f, e in evidence.items()})
    draft = remove_invalid(draft, structural)
    invalid = [cid for cid, v in structural.verdicts.items() if v == "citation_invalid"]
    claims = _factual(draft)

    # 3-4. NLI and numbers, for claims not checked before in this exact wording
    new = [c for _, c in claims if _key(c) not in cache]
    pairs: list[tuple[str, str]] = []
    owners: list[str] = []
    for claim in new:
        for fid in claim["finding_ids"][:MAX_PREMISES]:
            pairs.append((evidence[fid]["premise"], claim["text"]))
            owners.append(_key(claim))
    scores = await deps.ml.nli(pairs) if pairs else []
    for claim in new:
        cited = [evidence[f] for f in claim["finding_ids"]]
        members = [e for e in evidence.values() if e["cluster"] in {c["cluster"] for c in cited}]
        cache[_key(claim)] = {
            "p_entail": 0.0,
            "p_contradict": 0.0,
            "numbers_ok": numbers_consistent(claim["text"], [e["quote"] for e in members]),
            "llm_verdict": None,
        }
    for owner, score in zip(owners, scores, strict=True):
        entry = cache[owner]
        entry["p_entail"] = max(entry["p_entail"], round(score.p_entail, 4))
        entry["p_contradict"] = max(entry["p_contradict"], round(score.p_contradict, 4))

    # 5. the model, for ambiguous claims only
    zone = [
        c
        for c in new
        if needs_llm_check(cache[_key(c)]["p_entail"]) and cache[_key(c)]["numbers_ok"]
    ]
    for key, verdict in (await _llm_checks(deps, state, zone, evidence, warnings)).items():
        cache[key]["llm_verdict"] = verdict

    # verdicts, confidence, issues
    gaps = set(digest.get("gaps", []))
    results: dict[str, dict[str, Any]] = {}
    issues: list[dict[str, Any]] = [
        {
            "type": "citation_invalid",
            "claim_id": cid,
            "section": where[cid][0],
            "text": where[cid][1],
            "detail": "cites no valid finding",
        }
        for cid in invalid
    ]
    for section, claim in claims:
        cited = [evidence[f] for f in claim["finding_ids"]]
        clusters = {e["cluster"] for e in cited}
        members = [e for e in evidence.values() if e["cluster"] in clusters]
        signals = ClaimSignals(
            **{k: cache[_key(claim)][k] for k in ("p_entail", "p_contradict", "numbers_ok")},
            llm_verdict=cache[_key(claim)]["llm_verdict"],
            independent_sources=len({e["domain"] for e in members}),
            mean_credibility=sum(e["credibility"] for e in cited) / len(cited),
            has_tier1=any(
                domain_tier(e["domain"], deps.credibility).tier == "tier1" for e in cited
            ),
        )
        result = decide(signals)
        kind = issue_type(result.verdict)
        results[claim["claim_id"]] = {
            "section": section,
            "verdict": result.verdict,
            "p_entail": signals.p_entail,
            "llm_verdict": signals.llm_verdict,
            "confidence": result.confidence,
            "label": result.label,
            "independent_sources": signals.independent_sources,
            "tier1": signals.has_tier1,
            "issue_type": kind,
            "reason": result.reason,
        }
        if kind is not None:
            issues.append(
                {
                    "type": kind,
                    "claim_id": claim["claim_id"],
                    "section": section,
                    "detail": result.reason,
                }
            )

    # 6. cross-claim contradictions among claims that stand
    standing = [
        (s, c)
        for s, c in claims
        if results[c["claim_id"]]["verdict"] in ("supported", "partially_supported")
    ]
    for _a, b, reason in await _cross_claim(deps, standing, digest):
        results[b]["issue_type"] = "contradiction"
        issues.append(
            {
                "type": "contradiction",
                "claim_id": b,
                "section": results[b]["section"],
                "text": where[b][1],
                "detail": f"conflicts with another claim: {reason}",
            }
        )

    # 7. coverage gaps from the synthesizer
    for sq in sorted(gaps):
        issues.append({"type": "research_gap", "sub_question_id": sq, "detail": "thin evidence"})

    factual = len(claims) + len(invalid)
    supported = sum(1 for r in results.values() if r["verdict"] == "supported")
    budget = await load_budget(deps, state["run_id"], state["mode"])
    verdicts = dict(structural.verdicts) | {cid: r["verdict"] for cid, r in results.items()}
    verification = {
        "verdicts": verdicts,
        "claims": results,
        "support_rate": round(supported / factual, 4) if factual else 0.0,
        "factual_claims": factual,
        "issues": issues[:MAX_ISSUES],
        "issue_types": sorted({i["type"] for i in issues}),
        "budget_exhausted": budget.exhausted(),
        "cache": cache,
    }
    if invalid:
        warnings.append({"code": "claims_removed", "count": len(invalid)})
    return {
        "draft": draft,
        "verification": verification,
        "warnings": warnings,
        "_details": {
            "support_rate": verification["support_rate"],
            "removed": len(invalid),
            "nli_pairs": len(pairs),
            "model_checked": len(zone),
            "issues": len(issues),
        },
    }

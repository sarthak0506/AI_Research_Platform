"""Deterministic report parts (plan T4.9): the 13 sections in order, Methodology, Conflicting
evidence, Limitations & unresolved claims, and the final clean-up of unsupported claims.

These are written by code from run data, never by a model, so what they say about the run
(counts, models, limits hit, what was removed) is exactly what happened.
"""

import copy
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from app.workflows.state import stable_id

SECTIONS: list[tuple[str, str]] = [
    ("executive_summary", "Executive Summary"),
    ("introduction", "Introduction"),
    ("research_objectives", "Research Objectives"),
    ("methodology", "Methodology"),
    ("key_findings", "Key Findings"),
    ("detailed_analysis", "Detailed Analysis"),
    ("advantages_limitations", "Advantages and Limitations"),
    ("challenges", "Challenges"),
    ("future_opportunities", "Future Opportunities"),
    ("conflicting_evidence", "Conflicting Evidence"),
    ("limitations_unresolved", "Limitations & Unresolved Claims"),
    ("conclusion", "Conclusion"),
    ("references", "References"),
]
REMOVE_VERDICTS = frozenset({"unsupported", "contradicted"})
NO_CONFLICTS = "No material conflicts were found among the extracted findings."
CHECKS_CAVEAT = (
    "Automated checks (verbatim quote matching, entailment scoring, number checks and a model "
    "review of unclear cases) show how each statement relates to its sources; they do not prove "
    "that a statement is true, and a source can itself be wrong."
)


@dataclass(frozen=True)
class RunFacts:
    """What Methodology reports, read from the run's own records."""

    mode: str
    sub_questions: int
    candidates: int
    sources_stored: int
    sources_selected: int
    sources_cited: int
    findings: int
    factual_claims: int
    supported_claims: int
    models: Sequence[str]
    nli_model: str
    search_providers: Sequence[str]


def _connective(run_id: str, key: str, n: int, text: str) -> dict[str, Any]:
    return {
        "claim_id": str(stable_id(run_id, key, "det", n)),
        "text": text,
        "kind": "connective",
        "finding_ids": [],
    }


def _section(key: str, claims: list[dict[str, Any]]) -> dict[str, Any]:
    heading = dict(SECTIONS)[key]
    blocks = [{"type": "paragraph", "claims": [c]} for c in claims]
    return {"key": key, "heading": heading, "blocks": blocks}


def finalize(
    draft: Mapping[str, Any], verification: Mapping[str, Any]
) -> tuple[dict[str, Any], list[dict[str, str]]]:
    """Remove claims still unsupported, contradicted or contradicting another claim after the
    last loop; badge low-confidence claims that stay. Returns the draft and what was removed."""
    results = verification.get("claims", {})
    out = copy.deepcopy(dict(draft))
    removed: list[dict[str, str]] = []
    for section in out.get("sections", []):
        kept_blocks = []
        for block in section.get("blocks", []):
            if block.get("type") != "paragraph":
                kept_blocks.append(block)
                continue
            claims = []
            for claim in block["claims"]:
                result = results.get(claim["claim_id"], {})
                if claim["kind"] == "factual" and (
                    result.get("verdict") in REMOVE_VERDICTS
                    or result.get("issue_type") == "contradiction"
                ):
                    removed.append(
                        {
                            "section": section.get("heading", section["key"]),
                            "text": claim["text"],
                            "verdict": result.get("verdict", ""),
                        }
                    )
                    continue
                if result.get("label") == "Unverified":
                    claim = {**claim, "badge": "Unverified"}
                claims.append(claim)
            # keep a paragraph unless removals left it with connectives only
            if any(c["kind"] == "factual" for c in claims) or (
                claims and len(claims) == len(block["claims"])
            ):
                kept_blocks.append({**block, "claims": claims})
        section["blocks"] = kept_blocks
    return out, removed


def methodology(run_id: str, facts: RunFacts) -> dict[str, Any]:
    models = ", ".join(facts.models) or "none recorded"
    providers = ", ".join(facts.search_providers) or "the configured providers"
    sentences = [
        f"This {facts.mode} research run split the topic into {facts.sub_questions} "
        f"sub-questions and searched {providers}; "
        f"public pages were fetched under a URL safety policy that blocks private addresses and "
        f"respects robots.txt.",
        f"Of {facts.candidates} candidate pages, {facts.sources_stored} were stored and "
        f"{facts.sources_selected} selected by relevance, source credibility and diversity "
        f"(at most two sources per domain); {facts.sources_cited} are cited.",
        f"{facts.findings} findings were extracted; each was kept only if its supporting quote "
        "was found verbatim in the source text and its numbers appear in that quote.",
        f"{facts.supported_claims} of {facts.factual_claims} factual statements were judged "
        f"supported by their cited quotes using an entailment model ({facts.nli_model}), number "
        "checks and, for unclear cases, a language-model review; unsupported statements were "
        "revised or removed.",
        f"Language models used: {models}.",
        CHECKS_CAVEAT,
    ]
    return _section(
        "methodology", [_connective(run_id, "methodology", n, t) for n, t in enumerate(sentences)]
    )


def conflicting_evidence(
    run_id: str, conflicts: Sequence[Mapping[str, Any]], statements: Mapping[str, str]
) -> dict[str, Any]:
    """One paragraph per conflict: both sides, each with its own citation."""
    paragraphs = []
    shown = [c for c in conflicts if c["a"] in statements and c["b"] in statements]
    for n, conflict in enumerate(shown):
        paragraphs.append(
            [
                _connective(run_id, "conflicting_evidence", n, "The sources disagree here."),
                {
                    "claim_id": str(stable_id(run_id, "conflicting_evidence", "a", n)),
                    "text": statements[conflict["a"]],
                    "kind": "factual",
                    "finding_ids": [conflict["a"]],
                },
                {
                    "claim_id": str(stable_id(run_id, "conflicting_evidence", "b", n)),
                    "text": f"Another source reports: {statements[conflict['b']]}",
                    "kind": "factual",
                    "finding_ids": [conflict["b"]],
                },
            ]
        )
    if not paragraphs:
        paragraphs = [[_connective(run_id, "conflicting_evidence", 0, NO_CONFLICTS)]]
    section = _section("conflicting_evidence", [])
    section["blocks"] = [{"type": "paragraph", "claims": p} for p in paragraphs]
    return section


def limitations(
    run_id: str,
    removed: Sequence[Mapping[str, str]],
    thin_questions: Sequence[str],
    warnings: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    texts: list[str] = []
    for item in removed:
        texts.append(
            f"Removed from {item['section']} because the cited evidence did not support it "
            f'({item["verdict"] or "unverified"}): "{item["text"]}"'
        )
    for question in thin_questions:
        texts.append(f"Evidence was thin for the question: {question}")
    for w in warnings:
        if w.get("code") == "budget_warning":
            texts.append(
                f"The run reached its {str(w['reason']).replace('_', ' ')} "
                f"({str(w['action']).split(':')[0].replace('_', ' ')})."
            )
        elif w.get("code") == "pages_skipped":
            texts.append(
                f"{w['count']} pages could not be used (blocked, unreachable or too large)."
            )
        elif w.get("code") == "search_provider_errors":
            texts.append(f"Some searches failed: {', '.join(sorted(w['errors']))}.")
        elif w.get("code") == "extraction_failed":
            texts.append("Evidence extraction failed for part of one sub-question.")
    texts.append(CHECKS_CAVEAT if not texts else "Claims marked (Unverified) have low confidence.")
    return _section(
        "limitations_unresolved",
        [_connective(run_id, "limitations_unresolved", n, t) for n, t in enumerate(texts)],
    )


def assemble(
    run_id: str,
    draft: Mapping[str, Any],
    deterministic: Mapping[str, dict[str, Any]],
    missing_reason: str,
) -> dict[str, Any]:
    """All 13 sections in order: deterministic ones replace any model text; a section the writer
    did not produce says so instead of being silently absent."""
    written = {s["key"]: s for s in draft.get("sections", [])}
    sections = []
    for key, heading in SECTIONS:
        if key == "references":
            sections.append({"key": key, "heading": heading, "blocks": []})  # rendered from DB
        elif key in deterministic:
            sections.append(deterministic[key])
        elif written.get(key, {}).get("blocks"):
            sections.append({**written[key], "heading": heading})  # fixed headings, every report
        else:
            sections.append(
                _section(key, [_connective(run_id, key, 0, f"Not written: {missing_reason}.")])
            )
    return {**dict(draft), "sections": sections}

"""Evidence and deterministic metrics (spec §17.2). Pure functions over small views of the run,
so each is tested on its own; the ``evaluate`` node builds the views from the database.

Claims are the ones the verifier checked, including those later removed from the report as
unsupported: the score describes what the writer produced, and the removals are part of it.
"""

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any

from app.evaluation.config import EvaluationConfig
from app.evaluation.readability import flesch_band, flesch_reading_ease
from app.evaluation.scoring import MetricResult
from app.reports.sections import SECTIONS
from app.research.quantities import matched_numbers

VERDICT_SCORE = {
    "supported": 1.0,
    "partially_supported": 0.5,
    "unsupported": 0.0,
    "citation_invalid": 0.0,
    "contradicted": -0.5,
}
KEY_SECTIONS = frozenset({"executive_summary", "key_findings"})
NOT_WRITTEN = "Not written:"
_MARKER = re.compile(r"\[(\d{1,3})\]")
_REFERENCES = re.compile(r"^#{1,3}\s+References\s*$", re.MULTILINE)


@dataclass(frozen=True)
class ClaimView:
    claim_id: str
    section: str
    verdict: str
    text: str = ""
    quotes: tuple[str, ...] = ()  # quotes of the findings it cites
    p_entail: float | None = None
    numbers_ok: bool = True
    in_report: bool = True  # False: removed from the report after verification
    sub_questions: frozenset[str] = frozenset()  # of its cited findings
    domains: frozenset[str] = frozenset()  # of its cited sources


@dataclass(frozen=True)
class SourceView:
    domain: str
    credibility: float | None
    year: int | None


@dataclass(frozen=True)
class HallucinationRisk:
    value: float | None
    band: str | None
    details: dict[str, Any] = field(default_factory=dict)


def _r(x: float) -> float:
    return round(x, 4)


def grounding_score(claims: Sequence[ClaimView], cfg: EvaluationConfig) -> MetricResult:
    """G: sum of verdict scores / sum of weights, key sections weighted 1.5, floored at 0 (the
    floor applies to the total; a per-claim floor would make "contradicted = -0.5" meaningless)."""
    if not claims:
        return MetricResult("G", "Grounding", "evidence", None, "No factual claims to check.")
    weighted = [
        (VERDICT_SCORE.get(c.verdict, 0.0), cfg.thresholds.key_section_weight)
        if c.section in KEY_SECTIONS
        else (VERDICT_SCORE.get(c.verdict, 0.0), 1.0)
        for c in claims
    ]
    score = max(0.0, sum(s * w for s, w in weighted) / sum(w for _, w in weighted))
    counts = {v: sum(1 for c in claims if c.verdict == v) for v in VERDICT_SCORE}
    removed = sum(1 for c in claims if not c.in_report)
    return MetricResult(
        "G",
        "Grounding",
        "evidence",
        _r(score),
        f"{counts['supported']} of {len(claims)} factual claims supported by their cited quotes"
        f" (NLI and model check); {removed} removed from the report as unsupported.",
        {"verdicts": {k: v for k, v in counts.items() if v}, "removed": removed},
    )


def citation_markers(markdown: str) -> list[int]:
    """Citation numbers used in the report body (the References list itself is excluded)."""
    body = _REFERENCES.split(markdown, maxsplit=1)[0]
    return [int(n) for n in _MARKER.findall(body)]


def citation_correctness(
    markers: Sequence[int],
    references: set[int],
    claims: Sequence[ClaimView],
    cfg: EvaluationConfig,
) -> tuple[MetricResult, bool]:
    """C: 0.5 x markers that resolve to a reference + 0.5 x cited claims in the report whose
    cited evidence entails them (NLI >= tau). Also returns whether any marker is fabricated."""
    tau = cfg.thresholds.entail_tau
    unresolved = sorted({m for m in markers if m not in references})
    cited = [c for c in claims if c.in_report and c.quotes]
    if not markers or not cited:
        return (
            MetricResult(
                "C",
                "Citation correctness",
                "deterministic",
                0.0,
                "The report cites no evidence.",
                {"markers": len(markers)},
            ),
            bool(unresolved),
        )
    resolve = (len(markers) - sum(1 for m in markers if m in unresolved)) / len(markers)
    entailed = sum(1 for c in cited if (c.p_entail or 0.0) >= tau) / len(cited)
    return (
        MetricResult(
            "C",
            "Citation correctness",
            "deterministic",
            _r(0.5 * resolve + 0.5 * entailed),
            f"{resolve:.0%} of {len(markers)} citation markers resolve to a reference; "
            f"{entailed:.0%} of {len(cited)} cited claims are entailed by their evidence "
            f"(NLI >= {tau}).",
            {"resolve_rate": _r(resolve), "entailed_rate": _r(entailed), "unresolved": unresolved},
        ),
        bool(unresolved),
    )


def factual_consistency(claims: Sequence[ClaimView]) -> MetricResult:
    """F: numbers and dates in claims that match a number in their cited quotes (lakh, crore,
    %, currencies normalised). Named entities are not checked yet."""
    matched = total = 0
    for c in claims:  # a claim without quotes matches nothing
        m, t = matched_numbers(c.text, list(c.quotes))
        matched, total = matched + m, total + t
    if total == 0:
        return MetricResult(
            "F",
            "Factual consistency",
            "deterministic",
            None,
            "No numbers or dates in the factual claims: not applicable.",
        )
    return MetricResult(
        "F",
        "Factual consistency",
        "deterministic",
        _r(matched / total),
        f"{matched} of {total} numbers and dates in claims match their cited quotes.",
        {"matched": matched, "total": total},
    )


def coverage(
    sub_questions: Sequence[str], claims: Sequence[ClaimView], cfg: EvaluationConfig
) -> tuple[float, dict[str, Any]]:
    """Share of sub-questions with >= 2 supported claims citing >= 2 different domains."""
    t = cfg.thresholds
    covered = []
    for sq in sub_questions:
        backing = [c for c in claims if c.verdict == "supported" and sq in c.sub_questions]
        domains = set().union(*(c.domains for c in backing)) if backing else set()
        if len(backing) >= t.coverage_min_supported and len(domains) >= t.coverage_min_domains:
            covered.append(sq)
    score = len(covered) / len(sub_questions) if sub_questions else 0.0
    return score, {"covered": len(covered), "sub_questions": len(sub_questions)}


def completeness(
    coverage_score: float,
    coverage_details: dict[str, Any],
    judge_completeness: float | None,
    cfg: EvaluationConfig,
) -> MetricResult:
    """K: 0.6 x coverage + 0.4 x judge completeness; coverage alone when the judge is skipped."""
    w = cfg.thresholds.coverage_weight
    covered = (
        f"{coverage_details['covered']} of {coverage_details['sub_questions']} sub-questions "
        "have at least two supported claims from two domains"
    )
    if judge_completeness is None:
        return MetricResult(
            "K",
            "Research completeness",
            "hybrid",
            _r(coverage_score),
            f"{covered}; judge skipped, coverage only.",
            {**coverage_details, "coverage": _r(coverage_score)},
        )
    score = w * coverage_score + (1 - w) * judge_completeness
    return MetricResult(
        "K",
        "Research completeness",
        "hybrid",
        _r(score),
        f"{covered}; model-assessed completeness {judge_completeness:.2f}.",
        {
            **coverage_details,
            "coverage": _r(coverage_score),
            "judge_completeness": _r(judge_completeness),
        },
    )


def source_quality(
    sources: Sequence[SourceView], current_year: int, cfg: EvaluationConfig
) -> MetricResult:
    """Q: 0.5 x mean credibility + 0.25 x domain diversity (distinct domains / sources) +
    0.25 x recency (dated sources within 5 years / dated sources). Undated sources are left out
    of recency; with none dated, recency is dropped and the other two parts are rescaled."""
    if not sources:
        return MetricResult("Q", "Source quality", "deterministic", 0.0, "No sources cited.")
    cred = sum(s.credibility if s.credibility is not None else 0.5 for s in sources) / len(sources)
    diversity = len({s.domain for s in sources}) / len(sources)
    dated = [s for s in sources if s.year is not None]
    details: dict[str, Any] = {
        "sources": len(sources),
        "mean_credibility": _r(cred),
        "domain_diversity": _r(diversity),
        "dated": len(dated),
    }
    if dated:
        recent = sum(
            1
            for s in dated
            if s.year is not None and current_year - s.year < cfg.thresholds.recency_years
        ) / len(dated)
        details["recency_share"] = _r(recent)
        score = 0.5 * cred + 0.25 * diversity + 0.25 * recent
        recency_text = f"{recent:.0%} of dated sources are recent"
    else:
        score = (0.5 * cred + 0.25 * diversity) / 0.75
        recency_text = "no source has a publication date, so recency is not counted"
    return MetricResult(
        "Q",
        "Source quality",
        "deterministic",
        _r(score),
        f"{len(sources)} cited sources: mean credibility {cred:.2f}, "
        f"{details['domain_diversity']:.0%} distinct domains; {recency_text}.",
        details,
    )


def _tables(markdown: str) -> list[list[str]]:
    tables: list[list[str]] = []
    current: list[str] = []
    for line in [*markdown.splitlines(), ""]:
        if line.lstrip().startswith("|"):
            current.append(line.strip())
        elif current:
            tables.append(current)
            current = []
    return tables


def _table_valid(rows: list[str]) -> bool:
    widths = {row.strip("|").count("|") for row in rows}
    separator = len(rows) >= 2 and set(rows[1].replace("|", "").strip()) <= set("-: ")
    return len(widths) == 1 and separator


def _paragraph_texts(section: dict[str, Any]) -> list[str]:
    return [
        c["text"]
        for b in section.get("blocks", [])
        if b.get("type") == "paragraph"
        for c in b.get("claims", [])
    ]


def readability_structure(
    sections: Sequence[dict[str, Any]],
    markdown: str,
    references: int,
    cfg: EvaluationConfig,
) -> MetricResult:
    """D: 0.5 x Flesch band + 0.5 x structure (required sections present and written, valid
    tables; each malformed table takes off 0.1)."""
    by_key = {s["key"]: s for s in sections}
    written = []
    for key, _ in SECTIONS:
        if key == "references":
            ok = references > 0
        else:
            texts = _paragraph_texts(by_key.get(key, {}))
            blocks = by_key.get(key, {}).get("blocks", [])
            ok = bool(blocks) and not (texts and all(t.startswith(NOT_WRITTEN) for t in texts))
        if ok:
            written.append(key)
    tables = _tables(markdown)
    bad_tables = sum(1 for t in tables if not _table_valid(t))
    structure = max(0.0, len(written) / len(SECTIONS) - 0.1 * bad_tables)
    prose = " ".join(t for s in sections for t in _paragraph_texts(s))
    flesch = flesch_reading_ease(prose)
    band = (
        flesch_band(flesch, cfg.thresholds.flesch_low, cfg.thresholds.flesch_high)
        if flesch is not None
        else 0.0
    )
    missing = [key for key, _ in SECTIONS if key not in written]
    return MetricResult(
        "D",
        "Readability & structure",
        "deterministic",
        _r(0.5 * band + 0.5 * structure),
        f"{len(written)} of {len(SECTIONS)} sections written"
        + (f" (missing: {', '.join(missing)})" if missing else "")
        + (f"; {bad_tables} malformed table(s)" if bad_tables else "")
        + (f"; Flesch reading ease {flesch:.0f}" if flesch is not None else "; no prose"),
        {
            "sections_written": len(written),
            "missing": missing,
            "tables": len(tables),
            "bad_tables": bad_tables,
            "flesch": round(flesch, 1) if flesch is not None else None,
            "flesch_band": _r(band),
        },
    )


def hallucination_risk(claims: Iterable[ClaimView], cfg: EvaluationConfig) -> HallucinationRisk:
    """HR = 1 - strictly supported / factual claims; "strictly" also needs every number in the
    claim to match its quotes. Shown next to the score, not added to it (G already counts)."""
    claims = list(claims)
    if not claims:
        return HallucinationRisk(None, None)
    strict = sum(1 for c in claims if c.verdict == "supported" and c.numbers_ok)
    value = _r(1 - strict / len(claims))  # rounded first: 1 - 0.9 is 0.0999... in floats
    t = cfg.thresholds
    band = (
        "Low"
        if value < t.hallucination_medium
        else "Medium"
        if value <= t.hallucination_high
        else "High"
    )
    return HallucinationRisk(
        value, band, {"strictly_supported": strict, "factual_claims": len(claims)}
    )

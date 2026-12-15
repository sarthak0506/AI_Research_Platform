"""LLM-facing schemas for extraction and writing (spec §5.2, §5.3).

The model never sees database UUIDs: chunks are offered as ``C1..Cn`` and findings as ``F1..Fn``;
code maps the references back, so a hallucinated reference is detectable instead of plausible.
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.llm.structured import register_schema

FindingKind = Literal["fact", "statistic", "forecast", "opinion", "definition"]
SectionKey = Literal[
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


class NumberMention(BaseModel):
    model_config = ConfigDict(extra="forbid")

    value: str = Field(max_length=32, description="The number exactly as written in the quote")
    unit: str | None = Field(max_length=32)
    year: int | None


class ExtractedFinding(BaseModel):
    model_config = ConfigDict(extra="forbid")

    chunk_ref: str = Field(pattern=r"^C\d{1,3}$")
    # Lenient bounds: one over-long item must not invalidate the whole reply. The 300-character
    # quote rule (spec §5.2) is enforced per finding in code, which drops only that finding.
    statement: str = Field(min_length=10, max_length=800)
    kind: FindingKind
    quote: str = Field(min_length=10, max_length=1000)
    numbers: list[NumberMention] = Field(max_length=6)
    entities: list[str] = Field(max_length=8)
    time_context: str | None = Field(max_length=64)


@register_schema("extractor.findings")
class ExtractedFindings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    findings: list[ExtractedFinding] = Field(max_length=16)


class DraftClaim(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=3, max_length=700)
    kind: Literal["factual", "connective"]
    finding_refs: list[str] = Field(max_length=6)


class DraftParagraph(BaseModel):
    model_config = ConfigDict(extra="forbid")

    claims: list[DraftClaim] = Field(min_length=1, max_length=12)


class DraftTable(BaseModel):
    model_config = ConfigDict(extra="forbid")

    caption: str = Field(max_length=200)
    columns: list[str] = Field(min_length=2, max_length=6)
    rows: list[list[str]] = Field(min_length=1, max_length=12)
    finding_refs: list[str] = Field(min_length=1, max_length=12)


class DraftSection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: SectionKey
    heading: str = Field(max_length=120)
    paragraphs: list[DraftParagraph] = Field(max_length=8)
    tables: list[DraftTable] = Field(max_length=2)


@register_schema("writer.sections")
class WriterSections(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(max_length=200)
    sections: list[DraftSection] = Field(min_length=1, max_length=4)


class ConflictJudgement(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pair_ref: str = Field(pattern=r"^P\d{1,3}$")
    verdict: Literal["conflict", "compatible", "unrelated"]
    reason: str = Field(max_length=300)


@register_schema("synthesizer.conflicts")
class ConflictJudgements(BaseModel):
    model_config = ConfigDict(extra="forbid")

    judgements: list[ConflictJudgement] = Field(max_length=24)


ClaimVerdict = Literal["supported", "partially_supported", "unsupported", "contradicted"]


class ClaimCheck(BaseModel):
    model_config = ConfigDict(extra="forbid")

    claim_ref: str = Field(pattern=r"^K\d{1,3}$")
    verdict: ClaimVerdict
    reason: str = Field(max_length=300)


@register_schema("verifier.claims")
class ClaimChecks(BaseModel):
    model_config = ConfigDict(extra="forbid")

    checks: list[ClaimCheck] = Field(max_length=12)


class GapQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")

    sq_ref: str = Field(pattern=r"^S\d{1,2}$")
    queries: list[str] = Field(min_length=1, max_length=3)


@register_schema("planner.gap_queries")
class GapQueries(BaseModel):
    model_config = ConfigDict(extra="forbid")

    items: list[GapQuery] = Field(max_length=8)


@register_schema("writer.revise")
class RevisedSections(WriterSections):
    """Same shape as ``WriterSections``; a separate name so usage is attributed per prompt."""

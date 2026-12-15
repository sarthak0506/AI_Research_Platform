"""Basic verification (spec §5.4 checks 1-2; NLI support checks arrive in Phase 4).

1. Structural: every factual claim cites at least one finding that exists in this run.
2. Quote integrity: every cited finding's quote matched its chunk (score >= 0.92).
Claims failing either check get verdict ``citation_invalid`` and are removed from the report,
because a factual sentence without valid evidence must not be published as if it had some.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from app.research.quotes import QUOTE_MIN_SCORE


@dataclass
class VerificationResult:
    verdicts: dict[str, str] = field(default_factory=dict)  # claim_id -> verdict
    factual_claims: int = 0
    supported_claims: int = 0
    issues: list[str] = field(default_factory=list)

    @property
    def support_rate(self) -> float:
        return self.supported_claims / self.factual_claims if self.factual_claims else 0.0


def verify_draft(draft: Mapping[str, Any], quote_scores: Mapping[str, float]) -> VerificationResult:
    result = VerificationResult()
    for section in draft.get("sections", []):
        for block in section.get("blocks", []):
            for claim in block.get("claims", []) if block.get("type") == "paragraph" else []:
                if claim["kind"] != "factual":
                    result.verdicts[claim["claim_id"]] = "connective"
                    continue
                result.factual_claims += 1
                valid = [
                    f for f in claim["finding_ids"] if quote_scores.get(f, 0.0) >= QUOTE_MIN_SCORE
                ]
                if valid and len(valid) == len(claim["finding_ids"]):
                    result.verdicts[claim["claim_id"]] = "cited"
                    result.supported_claims += 1
                else:
                    result.verdicts[claim["claim_id"]] = "citation_invalid"
                    result.issues.append(f"{section['key']}: claim without valid evidence removed")
    return result


def remove_invalid(draft: dict[str, Any], result: VerificationResult) -> dict[str, Any]:
    """Drop citation_invalid claims, and paragraphs left empty or holding only connectives."""
    for section in draft["sections"]:
        kept = []
        for block in section["blocks"]:
            if block.get("type") != "paragraph":
                kept.append(block)
                continue
            claims = [
                c
                for c in block["claims"]
                if result.verdicts.get(c["claim_id"]) != "citation_invalid"
            ]
            if any(c["kind"] == "factual" for c in claims) or (
                claims and len(claims) == len(block["claims"])
            ):
                kept.append({**block, "claims": claims})
        section["blocks"] = kept
    return draft

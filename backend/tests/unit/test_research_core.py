import json

import pytest
from app.llm.structured import REGISTERED_SCHEMAS, strict_json_schema
from app.reports.renderer import ReferenceEntry, build_citation_map, render_markdown, strip_urls
from app.research.quotes import numbers_in_quote, quote_match_score
from app.research.verify import remove_invalid, verify_draft
from app.schemas.research import ExtractedFindings, WriterSections
from app.workflows.config import load_modes

CHUNK = (
    "India's electric two-wheeler sales rose to 1.14 million units in FY2025, according to "
    "VAHAN data. Adoption remains concentrated in a few states."
)


def test_verbatim_quote_scores_1() -> None:
    quote = "electric two-wheeler sales rose to 1.14 million units in FY2025"
    assert quote_match_score(quote, CHUNK) == 1.0
    assert quote_match_score("Adoption remains concentrated in a few states.", CHUNK) == 1.0


def test_paraphrase_below_092_dropped() -> None:
    assert (
        quote_match_score("Sales of electric scooters in India grew strongly last year", CHUNK)
        < 0.92
    )


def test_small_ocr_style_difference_still_matches() -> None:
    assert quote_match_score("sales rose to 1.14 million units in FY 2025", CHUNK) >= 0.92


def test_statistic_without_number_dropped() -> None:
    quote = "sales rose to 1.14 million units in FY2025"
    assert numbers_in_quote(["1.14"], quote)
    assert not numbers_in_quote(["2.5"], quote)
    assert not numbers_in_quote(["million"], quote)  # a value with no digits is not a number
    assert numbers_in_quote(["1,234"], "about 1234 firms")


def _draft() -> dict[str, object]:
    return {
        "title": "T",
        "sections": [
            {
                "key": "key_findings",
                "heading": "Key findings",
                "blocks": [
                    {
                        "type": "paragraph",
                        "claims": [
                            {
                                "claim_id": "c1",
                                "text": "Sales grew.",
                                "kind": "factual",
                                "finding_ids": ["f2"],
                            },
                            {
                                "claim_id": "c2",
                                "text": "Also,",
                                "kind": "connective",
                                "finding_ids": [],
                            },
                            {
                                "claim_id": "c3",
                                "text": "Invented.",
                                "kind": "factual",
                                "finding_ids": ["nope"],
                            },
                        ],
                    },
                ],
            },
            {
                "key": "detailed_analysis",
                "heading": "Analysis",
                "blocks": [
                    {
                        "type": "paragraph",
                        "claims": [
                            {
                                "claim_id": "c4",
                                "text": "Policy.",
                                "kind": "factual",
                                "finding_ids": ["f1", "f2"],
                            },
                        ],
                    },
                ],
            },
        ],
    }


def test_citation_numbers_follow_first_appearance() -> None:
    numbers = build_citation_map(_draft(), {"f1": "s1", "f2": "s2"})
    assert numbers == {"s2": 1, "s1": 2}


def test_unknown_finding_id_is_citation_invalid() -> None:
    result = verify_draft(_draft(), {"f1": 1.0, "f2": 0.95})
    assert result.verdicts == {
        "c1": "cited",
        "c2": "connective",
        "c3": "citation_invalid",
        "c4": "cited",
    }
    assert result.support_rate == pytest.approx(2 / 3)


def test_factual_claim_without_citation_is_citation_invalid() -> None:
    draft = {
        "sections": [
            {
                "key": "k",
                "heading": "h",
                "blocks": [
                    {
                        "type": "paragraph",
                        "claims": [
                            {
                                "claim_id": "x",
                                "text": "A fact.",
                                "kind": "factual",
                                "finding_ids": [],
                            }
                        ],
                    }
                ],
            }
        ]
    }
    assert verify_draft(draft, {}).verdicts == {"x": "citation_invalid"}


def test_low_quote_score_is_citation_invalid() -> None:
    assert verify_draft(_draft(), {"f1": 0.5, "f2": 1.0}).verdicts["c4"] == "citation_invalid"


def test_invalid_claims_removed_from_report() -> None:
    draft = _draft()
    cleaned = remove_invalid(draft, verify_draft(draft, {"f1": 1.0, "f2": 1.0}))
    texts = [c["text"] for s in cleaned["sections"] for b in s["blocks"] for c in b["claims"]]
    assert texts == ["Sales grew.", "Also,", "Policy."]


def test_urls_stripped_from_llm_text() -> None:
    text, n = strip_urls("See https://evil.example/x?a=1 and [this](http://a.b) or www.c.d now.")
    assert "http" not in text
    assert "www." not in text
    assert "this" in text
    assert n == 3


def test_markdown_has_markers_and_references_from_db_rows() -> None:
    draft = _draft()
    refs = {
        "s1": ReferenceEntry(
            "s1", "Policy paper", "Gov", "gov.in", "https://gov.in/p", "2025-01-02", "web"
        ),
        "s2": ReferenceEntry(
            "s2", None, None, "news.example", "https://news.example/a", None, "web"
        ),
    }
    numbers = build_citation_map(draft, {"f1": "s1", "f2": "s2"})
    md = render_markdown(draft, {"f1": "s1", "f2": "s2"}, numbers, refs, "2026-12-15")
    assert "Sales grew. [1]" in md
    assert "Policy. [1][2]" in md
    assert "1. news.example. news.example. <https://news.example/a> (accessed 2026-12-15)" in md
    assert "2. Policy paper. Gov. 2025-01-02. <https://gov.in/p>" in md
    assert md.index("## References") > md.index("## Analysis")


@pytest.mark.parametrize("name", ["extractor.findings", "writer.sections"])
def test_research_schemas_are_registered_and_strict(name: str) -> None:
    schema = strict_json_schema(REGISTERED_SCHEMAS[name])
    text = json.dumps(schema)
    assert '"additionalProperties": false' in text
    assert REGISTERED_SCHEMAS[name] in (ExtractedFindings, WriterSections)


def test_mode_limits_load() -> None:
    modes = load_modes("../config/research_modes.yaml")
    assert modes["quick"].sources.initial_cap == 6
    assert modes["quick"].max_pages_fetched == 12
    assert modes["deep"].llm_calls.hard_cap == 60

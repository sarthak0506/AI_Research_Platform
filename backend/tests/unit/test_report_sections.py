from app.reports.renderer import ReferenceEntry, render_markdown
from app.reports.sections import (
    NO_CONFLICTS,
    SECTIONS,
    RunFacts,
    assemble,
    conflicting_evidence,
    finalize,
    limitations,
    methodology,
)

RUN = "00000000-0000-0000-0000-000000000001"


def claim(cid: str, text: str, kind: str = "factual", refs: list[str] | None = None) -> dict:
    return {"claim_id": cid, "text": text, "kind": kind, "finding_ids": refs or ["f1"]}


DRAFT = {
    "title": "T",
    "sections": [
        {
            "key": "key_findings",
            "heading": "Whatever The Model Wrote",
            "blocks": [
                {
                    "type": "paragraph",
                    "claims": [
                        claim("c1", "Supported claim."),
                        claim("c2", "Weak claim."),
                        claim("c3", "Wrong claim."),
                    ],
                }
            ],
        }
    ],
}
VERIFICATION = {
    "claims": {
        "c1": {"verdict": "supported", "label": "High"},
        "c2": {"verdict": "partially_supported", "label": "Unverified"},
        "c3": {"verdict": "unsupported", "label": "Unverified"},
    }
}


def test_all_13_sections_present_in_order() -> None:
    out = assemble(RUN, DRAFT, {}, "the writer did not produce this section")
    assert [s["key"] for s in out["sections"]] == [k for k, _ in SECTIONS]
    assert out["sections"][4]["heading"] == "Key Findings"  # fixed headings
    missing = out["sections"][0]["blocks"][0]["claims"][0]
    assert missing["text"] == "Not written: the writer did not produce this section."


def test_finalize_removes_unsupported_and_badges_unverified() -> None:
    out, removed = finalize(DRAFT, VERIFICATION)
    kept = out["sections"][0]["blocks"][0]["claims"]
    assert [c["claim_id"] for c in kept] == ["c1", "c2"]
    assert kept[1]["badge"] == "Unverified"
    assert removed == [
        {"section": "Whatever The Model Wrote", "text": "Wrong claim.", "verdict": "unsupported"}
    ]
    assert DRAFT["sections"][0]["blocks"][0]["claims"][2]["claim_id"] == "c3"  # input untouched


def test_unverified_badge_rendered() -> None:
    out, _ = finalize(DRAFT, VERIFICATION)
    ref = ReferenceEntry(
        "s1", "Title", "Pub", "pub.example.org", "https://pub.example.org/a", None, "web"
    )
    md = render_markdown(out, {"f1": "s1"}, {"s1": 1}, {"s1": ref}, "2026-12-15")
    assert "Weak claim. [1] *(Unverified)*" in md
    assert "Wrong claim." not in md


def test_no_conflicts_sentence() -> None:
    section = conflicting_evidence(RUN, [], {})
    assert section["blocks"][0]["claims"][0]["text"] == NO_CONFLICTS


def test_conflict_shows_both_sides_with_citations() -> None:
    section = conflicting_evidence(
        RUN, [{"a": "f1", "b": "f2", "reason": "x", "by": "numbers"}], {"f1": "A.", "f2": "B."}
    )
    claims = section["blocks"][0]["claims"]
    assert [c["finding_ids"] for c in claims] == [[], ["f1"], ["f2"]]
    assert claims[2]["text"] == "Another source reports: B."


def test_methodology_lists_models_and_counts() -> None:
    facts = RunFacts(
        mode="standard",
        sub_questions=5,
        candidates=30,
        sources_stored=22,
        sources_selected=12,
        sources_cited=9,
        findings=41,
        factual_claims=38,
        supported_claims=33,
        models=["groq/openai/gpt-oss-120b", "groq/openai/gpt-oss-20b"],
        nli_model="cross-encoder/nli-deberta-v3-small",
        search_providers=["searxng", "arxiv"],
    )
    text = " ".join(c["text"] for b in methodology(RUN, facts)["blocks"] for c in b["claims"])
    for expected in (
        "5 sub-questions",
        "Of 30 candidate pages, 22 were stored and 12 selected",
        "9 are cited",
        "41 findings",
        "33 of 38 factual statements",
        "groq/openai/gpt-oss-120b, groq/openai/gpt-oss-20b",
        "cross-encoder/nli-deberta-v3-small",
        "searxng, arxiv",
        "do not prove",
    ):
        assert expected in text


def test_limitations_lists_removed_gaps_and_limits() -> None:
    section = limitations(
        RUN,
        [{"section": "Challenges", "text": "X.", "verdict": "unsupported"}],
        ["What about Y?"],
        [
            {
                "code": "budget_warning",
                "reason": "wall_clock_limit",
                "action": "skipped_extraction:sq2",
            }
        ],
    )
    texts = [c["text"] for b in section["blocks"] for c in b["claims"]]
    assert texts[0].startswith("Removed from Challenges because the cited evidence did not")
    assert "Evidence was thin for the question: What about Y?" in texts
    assert "The run reached its wall clock limit (skipped extraction)." in texts

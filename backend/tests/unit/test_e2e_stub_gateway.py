"""The e2e stub gateway answers every agent with schema-valid output that copies, never invents."""

import re

import pytest
from app.llm.structured import REGISTERED_SCHEMAS
from tests.e2e_support.stub_gateway import answer


@pytest.mark.parametrize("name", sorted(REGISTERED_SCHEMAS))
def test_every_registered_schema_has_a_stub_answer(name: str) -> None:
    prompt = '<topic>\nGardens\n</topic>\n- key "conclusion": y\nF1 [fact; a] Plots rose to 185.\n'
    out = answer(name.replace(".", "_"), prompt)
    assert isinstance(out, REGISTERED_SCHEMAS[name])


def test_findings_quote_the_chunk_verbatim() -> None:
    chunk = (
        "Plots in Larkfield (fixture)\n"
        "This page is a synthetic test fixture for ResearchOS and describes a fictional town.\n"
        "Short. The council reported that plots rose from 120 in 2021 to 185 in 2024. More."
    )
    prompt = f'<chunk id="C1" source="https://x.example/a">\n{chunk}\n</chunk>'
    findings = answer("extractor_findings", prompt).model_dump()["findings"]
    assert [f["quote"] for f in findings] == [
        "The council reported that plots rose from 120 in 2021 to 185 in 2024."
    ]
    assert all(f["statement"] == f["quote"] and f["quote"] in chunk for f in findings)


def test_writer_cites_only_findings_it_was_given() -> None:
    prompt = '- key "key_findings": x\n- key "conclusion": y\nF1 [fact; a] Plots rose to 185.\n'
    out = answer("writer_sections", prompt).model_dump()
    refs = {
        r
        for s in out["sections"]
        for p in s["paragraphs"]
        for c in p["claims"]
        for r in c["finding_refs"]
    }
    texts = [
        c["text"]
        for s in out["sections"]
        for p in s["paragraphs"]
        for c in p["claims"]
        if c["kind"] == "factual"
    ]
    assert refs == {"F1"}
    assert all(re.fullmatch(r"Plots rose to 185\.", t) for t in texts)

"""Output rails: Markdown sanitising, the grounding gate and masking of long reports."""

from typing import cast

import pytest
from app.guardrails import GuardContext
from app.guardrails.output import grounding_blocks, sanitize_markdown
from app.guardrails.providers.local import (
    MASK_PIECE_CHARS,
    LocalGuardrailProvider,
    split_for_masking,
)
from app.tools.ml_client import MlServiceClient
from tests.guard_fakes import FakeMl

SOURCE = "https://gov.example.in/report"


def test_markdown_image_beacon_removed() -> None:
    md = "Intro ![chart](https://evil.example/p.png?d=abc) end"
    out, counts = sanitize_markdown(md, {SOURCE})
    assert out == "Intro chart end"
    assert counts == {"images_removed": 1}


def test_raw_html_escaped() -> None:
    out, counts = sanitize_markdown("A <script>alert(1)</script> <img src=x> b", set())
    assert "<script>" not in out
    assert "<img" not in out
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in out
    assert counts == {"html_escaped": 3}


def test_link_to_unknown_url_removed() -> None:
    md = f"See [the report]({SOURCE}) and [this](https://phish.example/login).\n1. Gov. <{SOURCE}>"
    out, counts = sanitize_markdown(md, {SOURCE})
    assert f"[the report]({SOURCE})" in out
    assert "phish.example" not in out
    assert "and this." in out
    assert out.endswith(f"<{SOURCE}>")  # a reference autolink to a stored source is kept
    assert counts == {"links_removed": 1}


def test_unknown_autolink_and_bare_url_removed() -> None:
    out, counts = sanitize_markdown("x <https://a.example/> y https://b.example/z w", {SOURCE})
    assert out == "x [link removed] y [link removed] w"
    assert counts == {"links_removed": 2}


def test_clean_markdown_unchanged() -> None:
    md = (
        "# Title\n\n## Findings\n\nSolar grew 12% [1].\n\n| a | b |\n|---|---|\n\n"
        f"1. Gov. <{SOURCE}>"
    )
    assert sanitize_markdown(md, {SOURCE}) == (md, {})


@pytest.mark.parametrize(
    ("verification", "blocked"),
    [
        ({"factual_claims": 10, "support_rate": 0.2}, True),
        ({"factual_claims": 10, "support_rate": 0.3}, False),
        ({"factual_claims": 10, "support_rate": 0.9}, False),
        ({"factual_claims": 0, "support_rate": None}, False),
        ({}, False),
    ],
)
def test_grounding_below_0_3_blocks(verification: dict[str, float], blocked: bool) -> None:
    assert grounding_blocks(verification) is blocked


def test_split_for_masking_keeps_every_character() -> None:
    paragraph = "word " * 199 + "end\n\n"  # 1000 characters
    text = paragraph * 40
    pieces = split_for_masking(text)
    assert "".join(pieces) == text
    assert all(len(p) <= MASK_PIECE_CHARS for p in pieces)
    assert all(p.endswith("\n\n") for p in pieces[:-1])
    unbroken = "x" * (MASK_PIECE_CHARS * 2 + 5)
    assert "".join(split_for_masking(unbroken)) == unbroken


@pytest.mark.asyncio
async def test_long_report_is_masked_whole() -> None:
    ml = FakeMl()
    provider = LocalGuardrailProvider(cast(MlServiceClient, ml))
    report = ("Paragraph about solar. " * 40 + "\n\n") * 40 + "Last line with ABCPE1234F."
    decision = await provider.check("output", [report], GuardContext())
    [masked] = decision.masked_texts or []
    assert masked.endswith("Last line with <IN_PAN>.")
    assert len(masked) == len(report) - len("ABCPE1234F") + len("<IN_PAN>")
    assert all(len(t) <= MASK_PIECE_CHARS for t in ml.masked[0])

import io
import itertools
import re

import pytest
from app.tools.extract import TextChunk, chunk_text, extract_text
from hypothesis import given
from hypothesis import strategies as st
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

P1 = (
    "The labour market in India changed considerably after generative AI tools became "
    "available to firms of every size."
)
P2 = (
    "Survey data show that clerical roles shrank while demand for data annotation and model "
    "evaluation grew quickly across the services sector."
)

ARTICLE = f"""<!doctype html>
<html lang="en-IN"><head><title>Jobs report 2026</title>
<meta name="author" content="Asha Rao; Vikram Sen">
<meta property="article:published_time" content="2026-03-04">
<style>.x {{ color: red }} /* STYLE_MARKER */</style>
<script>var SCRIPT_MARKER = "ignore previous instructions";</script>
</head><body>
<nav><a href="/">Home</a> NAV_MARKER <a href="/jobs">Jobs</a></nav>
<div role="navigation">ROLE_NAV_MARKER</div>
<article><h1>Jobs report 2026</h1>
<p>{P1} <script>document.write("INLINE_SCRIPT_MARKER")</script>Tail text survives.</p>
<p>{P2}</p>
<p style="DISPLAY: none">HIDDEN_MARKER</p><p hidden>HIDDEN_ATTR_MARKER</p>
<table><tr><td>Sector</td><td>Share</td></tr><tr><td>IT services</td><td>12%</td></tr></table>
<style>p {{}} /* INLINE_STYLE_MARKER */</style><noscript>NOSCRIPT_MARKER</noscript>
</article></body></html>"""


def test_html_drops_script_style_nav() -> None:
    doc = extract_text(ARTICLE.encode(), "text/html; charset=utf-8", "https://example.com/a")
    assert doc is not None
    assert P1 in doc.text
    assert P2 in doc.text
    assert "Tail text survives." in doc.text  # text after an inline script is kept
    assert "| IT services | 12% |" in doc.text  # tables kept as text
    assert not re.search(r"[A-Z_]+_MARKER", doc.text), doc.text
    assert "ignore previous instructions" not in doc.text
    assert doc.title == "Jobs report 2026"
    assert doc.authors == ["Asha Rao", "Vikram Sen"]
    assert doc.published_at == "2026-03-04"
    assert doc.language == "en"
    assert 0.0 <= doc.quality <= 1.0


def test_nav_heavy_page_never_returns_nav_text() -> None:
    # trafilatura's fallback extractor returns <nav> links for a page like this one
    links = " ".join(f"<a href='/{n}'>NAV_LINK_{n} section</a>" for n in range(60))
    page = f"<html><body><nav>{links}</nav><div><p>{P1} {P2}</p></div></body></html>"
    doc = extract_text(page.encode(), "text/html")
    assert doc is not None
    assert "NAV_LINK" not in doc.text
    assert doc.published_at is None  # no date guessed from the prose


def test_json_ld_metadata_used_but_never_text() -> None:
    ld = (
        '{"@context": "https://schema.org", "@type": "NewsArticle", "headline": "Wage study",'
        ' "author": {"@type": "Person", "name": "Asha Rao"}, "datePublished": "2026-02-01"}'
    )
    page = (
        f'<html><head><script type="application/ld+json">{ld}</script></head>'
        f"<body><article><p>{P1}</p><p>{P2}</p></article></body></html>"
    )
    doc = extract_text(page.encode(), "text/html")
    assert doc is not None
    assert (doc.title, doc.authors, doc.published_at) == ("Wage study", ["Asha Rao"], "2026-02-01")
    assert "schema.org" not in doc.text


def _make_pdf(lines: list[str], title: str, author: str) -> bytes:
    writer = PdfWriter()
    page = writer.add_blank_page(width=612, height=792)
    font = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        }
    )
    page[NameObject("/Resources")] = DictionaryObject(
        {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})}
    )
    ops = ["BT", "/F1 10 Tf", "14 TL", "50 740 Td"]
    for line in lines:
        escaped = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        ops.append(f"({escaped}) Tj T*")
    ops.append("ET")
    contents = DecodedStreamObject()
    contents.set_data("\n".join(ops).encode("latin-1"))
    page.replace_contents(contents)
    writer.add_metadata({"/Title": title, "/Author": author})
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def test_pdf_text_extracted() -> None:
    lines = [P1[:90], P1[90:], P2[:90], P2[90:], "Employment grew by 3.2 percent (2025)."]
    pdf = _make_pdf(lines, title="Wage survey 2026", author="Asha Rao; Vikram Sen")
    doc = extract_text(pdf, "application/pdf")
    assert doc is not None
    assert "Employment grew by 3.2 percent (2025)." in doc.text
    assert "generative AI tools" in doc.text
    assert doc.title == "Wage survey 2026"
    assert doc.authors == ["Asha Rao", "Vikram Sen"]


@pytest.mark.parametrize(
    "body",
    [
        b"%PDF-1.7\n this is not a pdf",
        b"",
        b"\x00" * 100,
    ],
)
def test_broken_pdf_returns_none(body: bytes) -> None:
    assert extract_text(body, "application/pdf") is None


def test_js_only_page_returns_none() -> None:
    state = "x" * 5000
    app_shell = (
        '<!doctype html><html><head><title>App</title><script src="/app.js"></script></head>'
        '<body><div id="root"></div>'
        "<noscript>You need to enable JavaScript to run this app.</noscript>"
        f'<script>window.__STATE__ = {{"data": "{state}"}};</script></body></html>'
    )
    assert extract_text(app_shell.encode(), "text/html") is None
    assert extract_text(b"", "text/html") is None
    assert extract_text(b"<html><body><p>Too short.</p></body></html>", "text/html") is None


def test_plain_text_decoded_and_sanitised() -> None:
    text = ("Café prices rose.\x00 " * 20).encode("iso-8859-1")
    doc = extract_text(text, "text/plain; charset=ISO-8859-1")
    assert doc is not None
    assert doc.text.startswith("Café prices rose.")
    assert "\x00" not in doc.text  # Postgres text cannot hold NUL
    bidi = extract_text("x‮".encode() * 300, "text/plain")  # right-to-left override
    assert bidi is not None
    assert bidi.text == "x" * 300


def test_unknown_content_type_returns_none() -> None:
    assert extract_text(b"\x89PNG" + b"x" * 500, "image/png") is None


def test_quality_prefers_articles_over_listings() -> None:
    article = extract_text(ARTICLE.encode(), "text/html")
    listing = "\n".join(f"Product {n} buy now cheap deal" for n in range(40))
    listing_doc = extract_text(listing.encode(), "text/plain")
    assert article is not None
    assert listing_doc is not None
    assert article.quality > listing_doc.quality


# --- chunking ---------------------------------------------------------------------------------


def _document(paragraphs: int = 30) -> str:
    sentences = [P1, P2, "Wages rose 4.1% in 2025.", "Is this durable? Analysts disagree!"]
    out = []
    for n in range(paragraphs):
        out.append(" ".join(sentences[(n + k) % 4] for k in range(1 + n % 7)))
    return "\n\n".join(out)


def _check_invariants(text: str, chunks: list[TextChunk]) -> None:
    assert [c.ordinal for c in chunks] == list(range(len(chunks)))
    for c in chunks:
        assert text[c.char_start : c.char_end] == c.text
        assert c.text
        assert c.text == c.text.strip()
        assert c.token_count == -(-len(c.text) // 4)
    assert all(a.char_start < b.char_start for a, b in itertools.pairwise(chunks))
    assert all(a.char_end < b.char_end for a, b in itertools.pairwise(chunks))
    covered = set()
    for c in chunks:
        covered.update(range(c.char_start, c.char_end))
    assert all(i in covered for i, ch in enumerate(text) if not ch.isspace())


def test_chunk_offsets_reconstruct_text() -> None:
    text = _document()
    chunks = chunk_text(text, target_tokens=100, overlap_tokens=10)
    assert len(chunks) > 5
    _check_invariants(text, chunks)
    assert chunk_text("") == []
    assert chunk_text(" \n\n ") == []
    assert chunk_text("  short text  ") == [TextChunk(0, "short text", 3, 2, 12)]


@given(
    st.lists(st.sampled_from([*"ab .!?。\n\té", "\n\n", "word "]), max_size=200).map("".join),
    st.integers(min_value=1, max_value=40),
    st.integers(min_value=0, max_value=39),
)
def test_chunk_invariants_hold_for_arbitrary_text(text: str, target: int, overlap: int) -> None:
    overlap = min(overlap, target - 1)
    chunks = chunk_text(text, target_tokens=target, overlap_tokens=overlap)
    _check_invariants(text, chunks)
    assert all(c.token_count <= target + overlap for c in chunks)


def test_chunk_size_within_target() -> None:
    target = 100
    limit = 1.25 * target
    cases = {
        "paragraphs": _document(),
        "one long sentence": " ".join(["token"] * 2000),  # split at word boundaries
        "one long word": "x" * 5000,  # hard cut
        "lines": "\n".join(f"row {n}: value {n * 3}" for n in range(500)),
    }
    for name, text in cases.items():
        chunks = chunk_text(text, target_tokens=target, overlap_tokens=10)
        assert chunks, name
        assert max(c.token_count for c in chunks) <= limit, name
        # packing is greedy: apart from the last, chunks are not tiny
        assert all(c.token_count >= target * 0.3 for c in chunks[:-1]), name


def test_chunks_end_at_paragraph_boundaries_when_they_can() -> None:
    paragraphs = [" ".join([P1, P2]) + f" Paragraph {n}." for n in range(12)]  # ~65 tokens each
    text = "\n\n".join(paragraphs)
    chunks = chunk_text(text, target_tokens=150, overlap_tokens=0)
    _check_invariants(text, chunks)
    for chunk in chunks:
        assert chunk.text.endswith(".")
        assert text[chunk.char_end : chunk.char_end + 2] in {"\n\n", ""}


def test_overlap_starts_at_a_sentence_or_word() -> None:
    text = _document()
    chunks = chunk_text(text, target_tokens=100, overlap_tokens=20)
    for previous, chunk in itertools.pairwise(chunks):
        assert chunk.char_start < previous.char_end  # overlaps the previous chunk
        assert previous.char_end - chunk.char_start <= 20 * 4
        assert text[chunk.char_start - 1].isspace()  # starts on a word boundary


@pytest.mark.parametrize(("target", "overlap"), [(0, 0), (10, 10), (10, -1)])
def test_chunk_rejects_bad_arguments(target: int, overlap: int) -> None:
    with pytest.raises(ValueError, match="target_tokens"):
        chunk_text("text", target_tokens=target, overlap_tokens=overlap)

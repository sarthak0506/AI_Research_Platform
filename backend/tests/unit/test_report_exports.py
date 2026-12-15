"""PDF and DOCX downloads rendered from the stored Markdown (plan T8.7)."""

import io
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from app.reports.exports import markdown_to_html, render_docx, render_pdf
from docx import Document
from pypdf import PdfReader

SECTIONS = [
    "Executive Summary",
    "Introduction",
    "Research Objectives",
    "Methodology",
    "Key Findings",
    "Detailed Analysis",
    "Advantages and Limitations",
    "Challenges",
    "Future Opportunities",
    "Conflicting Evidence",
    "Limitations & Unresolved Claims",
    "Conclusion",
    "References",
]
REFERENCE = "India and the Future of Jobs. indiaemployerforum.org. 2025-06-17."


def _report(extra: str = "") -> str:
    parts = ["# Impact of Generative AI on Employment in India", ""]
    for name in SECTIONS[:-1]:
        parts += [f"## {name}", "", f"Text of {name} with **bold** and a claim. [1][2]", ""]
    parts += [
        "| Metric | Value |",
        "|---|---|",
        "| AI jobs | ₹ 12 lakh crore |",
        "",
        "## References",
        "",
        f"1. {REFERENCE} <https://indiaemployerforum.org/x> (accessed 2026-12-15)",
        "2. Second source. example.org. <https://example.org/a>",
        "",
        extra,
    ]
    return "\n".join(parts)


def _pdf_text(data: bytes) -> str:
    return "\n".join(page.extract_text() for page in PdfReader(io.BytesIO(data)).pages)


def test_pdf_has_citations_and_references() -> None:
    data = render_pdf(_report(), "t")
    assert data.startswith(b"%PDF")
    text = _pdf_text(data)
    assert "[1]" in text
    assert "References" in text
    assert "India and the Future of Jobs" in text
    assert "₹" in text  # the bundled font has the rupee sign


def test_docx_has_13_headings_and_references() -> None:
    doc = Document(io.BytesIO(render_docx(_report(), "Impact")))
    headings = [
        p.text for p in doc.paragraphs if p.style is not None and p.style.name == "Heading 1"
    ]
    assert headings == SECTIONS
    assert [p.text for p in doc.paragraphs if p.style is not None and p.style.name == "Title"] == [
        "Impact of Generative AI on Employment in India"
    ]
    numbered = [
        p.text for p in doc.paragraphs if p.style is not None and p.style.name == "List Number"
    ]
    assert numbered[0].startswith(REFERENCE)
    assert "https://indiaemployerforum.org/x" in numbered[0]
    assert any("[1][2]" in p.text for p in doc.paragraphs)
    assert doc.tables[0].cell(1, 1).text == "₹ 12 lakh crore"
    bold = [r.text for p in doc.paragraphs for r in p.runs if r.bold]
    assert "bold" in bold


def test_raw_html_in_markdown_is_not_rendered() -> None:
    page = markdown_to_html(_report("<script>alert(1)</script> <b>x</b>"), "<t>")
    assert "<script>" not in page
    assert "&lt;script&gt;" in page
    assert "<title>&lt;t&gt;</title>" in page
    assert "<script>alert(1)</script>" in _pdf_text(
        render_pdf(_report("<script>alert(1)</script>"), "t")
    )


@pytest.fixture
def server() -> object:
    hits: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            hits.append(self.path)
            self.send_response(200)
            self.send_header("Content-Type", "text/css")
            self.end_headers()

        def log_message(self, *args: object) -> None: ...

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield httpd.server_address[1], hits
    httpd.shutdown()


def test_pdf_renderer_fetches_nothing(server: tuple[int, list[str]]) -> None:
    port, hits = server
    base = f"http://127.0.0.1:{port}"
    md = _report(f"![chart]({base}/chart.png) [link]({base}/page) ![local](file:///etc/hostname)")
    text = _pdf_text(render_pdf(md, "t"))
    assert hits == []
    assert "link" in text

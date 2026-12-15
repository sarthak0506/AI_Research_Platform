"""Report exports (plan T8.7): PDF and DOCX rendered from the stored Markdown.

The stored Markdown is the text that passed the output rails. Rendering every format from it
means the three downloads carry the same claims, the same [n] citations and the same References;
there is no second renderer to keep in step. Report text comes from untrusted web pages, so raw
HTML is never rendered and the PDF renderer fetches nothing: no image, stylesheet, font or file
named by the content.
"""

import html
import io
from typing import Any, Literal

from markdown_it import MarkdownIt
from markdown_it.token import Token

ExportFormat = Literal["md", "pdf", "docx"]
MEDIA_TYPES: dict[str, str] = {
    "md": "text/markdown; charset=utf-8",
    "pdf": "application/pdf",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}

PDF_CSS = """
@page { size: A4; margin: 2cm 2cm 2.2cm;
  @bottom-center { content: counter(page) " / " counter(pages);
    font-family: "DejaVu Sans", sans-serif; font-size: 8.5pt; color: #555 } }
body { font-family: "DejaVu Sans", sans-serif; font-size: 10.5pt; line-height: 1.45; color: #111 }
h1 { font-size: 19pt; margin: 0 0 .6em }
h2 { font-size: 13.5pt; margin: 1.4em 0 .4em; padding-bottom: 2pt; border-bottom: 1px solid #bbb;
  break-after: avoid }
h3 { font-size: 11.5pt; break-after: avoid }
p, li { orphans: 2; widows: 2 }
table { border-collapse: collapse; width: 100%; font-size: 8.8pt; margin: .6em 0 }
th, td { border: 1px solid #999; padding: 3pt 5pt; vertical-align: top; text-align: left }
th { background: #eee }
a { color: #1a4fa0; text-decoration: none; overflow-wrap: anywhere }
code, pre { font-family: "DejaVu Sans Mono", monospace; font-size: 9pt }
blockquote { margin: .5em 0; padding-left: .8em; border-left: 3px solid #bbb; color: #333 }
"""


def _parser() -> MarkdownIt:
    # commonmark with html disabled: "<script>" in a report is shown as text, never as markup
    return MarkdownIt("commonmark", {"html": False}).enable("table")


def markdown_to_html(markdown: str, title: str) -> str:
    body = _parser().render(markdown)
    return (
        '<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">'
        f"<title>{html.escape(title)}</title></head><body>{body}</body></html>"
    )


def render_pdf(markdown: str, title: str) -> bytes:
    from weasyprint import CSS, HTML  # needs Pango: present in the api/worker image
    from weasyprint.urls import URLFetcher, URLFetchingError

    class NoFetch(URLFetcher):  # type: ignore[misc]  # untyped base class
        def fetch(self, url: str, headers: Any = None) -> Any:
            raise URLFetchingError(f"exports fetch nothing: {url[:80]}")

    document = HTML(string=markdown_to_html(markdown, title), url_fetcher=NoFetch())
    pdf: bytes = document.write_pdf(stylesheets=[CSS(string=PDF_CSS)])
    return pdf


def _plain(children: list[Token] | None) -> str:
    out: list[str] = []
    for c in children or []:
        if c.type in ("text", "code_inline"):
            out.append(c.content)
        elif c.type in ("softbreak", "hardbreak"):
            out.append(" ")
    return "".join(out)


def _add_inline(paragraph: Any, children: list[Token] | None) -> None:
    bold = italic = False
    href: str | None = None
    link_text: list[str] = []
    for c in children or []:
        if c.type in ("text", "code_inline"):
            run = paragraph.add_run(c.content)
            run.bold, run.italic = bold or None, italic or None
            if c.type == "code_inline":
                run.font.name = "Courier New"
            if href is not None:
                link_text.append(c.content)
        elif c.type == "strong_open":
            bold = True
        elif c.type == "strong_close":
            bold = False
        elif c.type == "em_open":
            italic = True
        elif c.type == "em_close":
            italic = False
        elif c.type == "softbreak":
            paragraph.add_run(" ")
        elif c.type == "hardbreak":
            paragraph.add_run().add_break()
        elif c.type == "link_open":
            href, link_text = str(c.attrGet("href") or ""), []
        elif c.type == "link_close":
            if href and "".join(link_text) != href:  # keep the address when the text hides it
                paragraph.add_run(f" <{href}>")
            href = None


def render_docx(markdown: str, title: str) -> bytes:
    from docx import Document

    doc = Document()
    doc.core_properties.title = title[:255]
    tokens = _parser().parse(markdown)
    lists: list[str] = []
    rows: list[list[str]] = []
    i = 0
    while i < len(tokens):
        t = tokens[i]
        if t.type == "heading_open":
            level = int(t.tag[1]) - 1  # "# Title" -> Title style; "## Section" -> Heading 1
            _add_inline(doc.add_heading(level=min(level, 9)), tokens[i + 1].children)
            i += 3
            continue
        if t.type == "paragraph_open":
            style = None
            if lists:
                style = "List Bullet" if lists[-1] == "bullet" else "List Number"
            _add_inline(doc.add_paragraph(style=style), tokens[i + 1].children)
            i += 3
            continue
        if t.type in ("th_open", "td_open"):
            rows[-1].append(_plain(tokens[i + 1].children))
            i += 3
            continue
        if t.type == "bullet_list_open":
            lists.append("bullet")
        elif t.type == "ordered_list_open":
            lists.append("ordered")
        elif t.type in ("bullet_list_close", "ordered_list_close"):
            lists.pop()
        elif t.type == "table_open":
            rows = []
        elif t.type == "tr_open":
            rows.append([])
        elif t.type == "table_close" and rows:
            width = max(len(r) for r in rows)
            table = doc.add_table(rows=len(rows), cols=width)
            table.style = "Table Grid"
            for r, row in enumerate(rows):
                for col, text in enumerate(row):
                    table.cell(r, col).text = text
        elif t.type in ("fence", "code_block"):
            para = doc.add_paragraph()
            para.add_run(t.content.rstrip("\n")).font.name = "Courier New"
        i += 1
    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()

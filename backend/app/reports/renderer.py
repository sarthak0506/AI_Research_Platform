"""Deterministic citations and Markdown (spec §5.3). The LLM never writes URLs or references.

``draft`` is the structured report stored in ``reports.structured``::

    {"title": str, "sections": [{"key", "heading", "blocks": [
        {"type": "paragraph", "claims": [{"claim_id", "text", "kind", "finding_ids": [uuid]}]},
        {"type": "table", "caption", "columns", "rows", "finding_ids": [uuid]}]}]}
"""

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

_URL = re.compile(r"(?:https?://|www\.)\S+", re.IGNORECASE)
_MD_LINK = re.compile(r"\[([^\]]*)\]\((?:[^)]*)\)")


@dataclass(frozen=True)
class ReferenceEntry:
    source_id: str
    title: str | None
    publisher: str | None
    domain: str
    url: str
    published_at: str | None
    source_type: str


def strip_urls(text: str) -> tuple[str, int]:
    """Remove URLs and Markdown links from LLM text; return the text and how many were removed."""
    text, links = _MD_LINK.subn(r"\1", text)
    text, urls = _URL.subn("", text)
    return re.sub(r"\s{2,}", " ", text).strip(), links + urls


def _blocks(draft: Mapping[str, Any]) -> Iterable[Mapping[str, Any]]:
    for section in draft.get("sections", []):
        yield from section.get("blocks", [])


def build_citation_map(
    draft: Mapping[str, Any], finding_source: Mapping[str, str]
) -> dict[str, int]:
    """Source id -> citation number, numbered by first appearance in reading order."""
    numbers: dict[str, int] = {}
    for block in _blocks(draft):
        groups = (
            [c.get("finding_ids", []) for c in block.get("claims", [])]
            if block.get("type") == "paragraph"
            else [block.get("finding_ids", [])]
        )
        for finding_ids in groups:
            for fid in finding_ids:
                source_id = finding_source.get(fid)
                if source_id is not None and source_id not in numbers:
                    numbers[source_id] = len(numbers) + 1
    return numbers


def _markers(
    finding_ids: Iterable[str], finding_source: Mapping[str, str], numbers: Mapping[str, int]
) -> str:
    cited = sorted(
        {
            numbers[finding_source[f]]
            for f in finding_ids
            if f in finding_source and finding_source[f] in numbers
        }
    )
    return "".join(f"[{n}]" for n in cited)


def _cell(text: str) -> str:
    return text.replace("|", "\\|").replace("\n", " ")


def render_markdown(
    draft: Mapping[str, Any],
    finding_source: Mapping[str, str],
    numbers: Mapping[str, int],
    references: Mapping[str, ReferenceEntry],
    accessed: str,
) -> str:
    lines = [f"# {draft.get('title') or 'Research report'}", ""]
    for section in draft.get("sections", []):
        if section.get("key") == "references":
            continue
        lines += [f"## {section['heading']}", ""]
        for block in section.get("blocks", []):
            if block.get("type") == "paragraph":
                sentences = []
                for claim in block.get("claims", []):
                    marker = _markers(claim.get("finding_ids", []), finding_source, numbers)
                    badge = f" *({claim['badge']})*" if claim.get("badge") else ""
                    sentences.append(claim["text"] + (f" {marker}" if marker else "") + badge)
                lines += [" ".join(sentences), ""]
            elif block.get("type") == "table":
                marker = _markers(block.get("finding_ids", []), finding_source, numbers)
                lines.append(f"*{block.get('caption', '')}* {marker}".strip())
                lines.append("")
                lines.append("| " + " | ".join(_cell(c) for c in block["columns"]) + " |")
                lines.append("|" + "---|" * len(block["columns"]))
                for row in block["rows"]:
                    lines.append("| " + " | ".join(_cell(c) for c in row) + " |")
                lines.append("")
    lines += ["## References", ""]
    for source_id, n in sorted(numbers.items(), key=lambda kv: kv[1]):
        ref = references[source_id]
        parts = [ref.title or ref.domain, ref.publisher or ref.domain]
        if ref.published_at:
            parts.append(ref.published_at)
        lines.append(
            f"{n}. {'. '.join(p.strip().rstrip('.') for p in parts if p)}. "
            f"<{ref.url}> (accessed {accessed})"
        )
    if not numbers:
        lines.append("No sources were cited.")
    return "\n".join(lines).rstrip() + "\n"

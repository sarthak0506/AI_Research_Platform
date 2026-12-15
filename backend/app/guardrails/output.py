"""Output rails (spec §16.1 L4, plan T5.8): what may appear in a finished report.

- ``sanitize_markdown``: no raw HTML, no images (a remote image is a tracking beacon), and links
  only to the run's stored source URLs; anything else keeps its text and loses its link.
- ``grounding_blocks``: a report whose checked factual claims are mostly unsupported (support
  below ``MIN_GROUNDING``) is withheld rather than shown with warnings.
- PII and secrets are masked through the guardrail provider's ``output`` stage (persist).
"""

import re
from collections import Counter
from collections.abc import Collection, Mapping
from typing import Any

MIN_GROUNDING = 0.3
"""Below this support rate a report is blocked (spec §16.1); between it and the acceptance bar
(0.8) unresolved claims are removed or badged and the run completes with warnings."""

_IMAGE = re.compile(r"!\[([^\]]*)\]\(([^)\s]*)(?:\s+\"[^\"]*\")?\)")
_LINK = re.compile(r"(?<!!)\[([^\]]+)\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
_AUTOLINK = re.compile(r"<(https?://[^>\s]+)>")
_TAG = re.compile(r"<(/?[A-Za-z!?][^>]*)>")
_BARE_URL = re.compile(r"(?<![<(\w])https?://[^\s<>()\]]+")


def sanitize_markdown(md: str, allowed_urls: Collection[str]) -> tuple[str, dict[str, int]]:
    """The Markdown with images removed, foreign links unlinked and raw HTML escaped."""
    allowed = set(allowed_urls)
    counts: Counter[str] = Counter()

    def image(m: re.Match[str]) -> str:
        counts["images_removed"] += 1
        return m.group(1)

    def link(m: re.Match[str]) -> str:
        if m.group(2) in allowed:
            return m.group(0)
        counts["links_removed"] += 1
        return m.group(1)

    autolinks: list[str] = []

    def autolink(m: re.Match[str]) -> str:
        if m.group(1) in allowed:
            autolinks.append(m.group(0))
            return f"\x00{len(autolinks) - 1}\x00"  # kept aside while HTML is escaped
        counts["links_removed"] += 1
        return "[link removed]"

    def tag(m: re.Match[str]) -> str:
        counts["html_escaped"] += 1
        return f"&lt;{m.group(1)}&gt;"

    def bare(m: re.Match[str]) -> str:
        if m.group(0) in allowed:
            return m.group(0)
        counts["links_removed"] += 1
        return "[link removed]"

    out = _IMAGE.sub(image, md)
    out = _LINK.sub(link, out)
    out = _AUTOLINK.sub(autolink, out)
    out = _TAG.sub(tag, out)
    out = _BARE_URL.sub(bare, out)
    out = re.sub(r"\x00(\d+)\x00", lambda m: autolinks[int(m.group(1))], out)
    return out, dict(counts)


def grounding_blocks(verification: Mapping[str, Any]) -> bool:
    factual = verification.get("factual_claims") or 0
    rate = verification.get("support_rate")
    return factual > 0 and rate is not None and rate < MIN_GROUNDING

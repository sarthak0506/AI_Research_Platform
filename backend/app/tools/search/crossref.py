"""Scholarly metadata search through the Crossref REST API ``/works``.

``GET https://api.crossref.org/works?query=<q>&rows=N&select=DOI,title,URL,...``
(https://api.crossref.org/swagger-docs). ``select`` limits the fields returned; ``rows`` goes up
to 1000, but a free-text query only needs a few (Crossref's tips page suggests 2-5).

Pools and limits (https://www.crossref.org/documentation/retrieve-metadata/rest-api/
access-and-authentication/, and the rate-limit change effective 1 Dec 2025): anonymous requests
use the public pool, limited to 1 list/query request per second with concurrency 1; identifying
yourself with a contact address moves you to the polite pool, 3 per second with concurrency 3.
Crossref accepts the address in the ``mailto`` query parameter or in the User-Agent header. This
client uses the header (``ResearchOS/0.1 (mailto:<address>)``; a live check in Dec 2026 answered
``x-api-pool: polite-array``) so the address never appears in a URL, and so never in httpx's
request log line, a proxy access log or an error message. One
``CrossrefSearch`` serialises its requests and spaces their starts by 1 s (public) or 1/3 s
(polite), so build it once per process.

``abstract`` is JATS XML (``<jats:p>...</jats:p>``); tags are stripped. ``issued.date-parts``
may carry only a year or a year and month, and sometimes ``[[null]]``. Works of type
``component`` (a figure, table or supplement registered under its own DOI) are skipped: they are
parts of an article, not works to cite.
"""

import asyncio
import html
import json
import re
import time
from collections.abc import Awaitable, Callable
from datetime import date
from typing import Any

import httpx

from app.tools.search.base import (
    RequestSpacer,
    SearchError,
    SearchHit,
    as_int,
    bare_doi,
    clean_text,
    fetch_bytes,
    is_http_url,
    truncate,
)

API_URL = "https://api.crossref.org/works"
USER_AGENT = "ResearchOS/0.1"
MAX_RESPONSE_BYTES = 5 * 1024 * 1024
MAX_ROWS = 100
SNIPPET_CHARS = 600
PUBLIC_INTERVAL_S = 1.0  # public pool: 1 query/s, concurrency 1
POLITE_INTERVAL_S = 1 / 3  # polite pool: 3 queries/s, concurrency 3
SELECT_FIELDS = ("DOI", "title", "URL", "issued", "abstract", "is-referenced-by-count", "type")
SKIPPED_TYPES = frozenset({"component"})

# A plain address: no spaces, CR/LF or parentheses, so it cannot break out of the header value.
_MAILTO = re.compile(r"[A-Za-z0-9._%+-]+@(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,24}")
_TAG = re.compile(r"<[^<>]*>")
# Tags that separate blocks of text; any other tag (italics, sub/superscript, MathML) is inline.
_BLOCK_TAG = re.compile(
    r"</?(?:jats:)?(?:p|title|sec|list|list-item|label|caption|break|disp-quote)\b[^<>]*>"
)
_LEADING_HEADING = re.compile(
    r"^\s*<(?:jats:)?title\b[^<>]*>\s*(?:abstract|summary)\s*[.:]?\s*</(?:jats:)?title>", re.I
)


class CrossrefSearch:
    name = "crossref"

    def __init__(
        self,
        http: httpx.AsyncClient,
        mailto: str | None = None,
        *,
        timeout_s: float = 15,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        mailto = (mailto or "").strip() or None
        if mailto is not None and not _MAILTO.fullmatch(mailto):
            raise ValueError("crossref mailto is not a valid email address")  # never echo it
        self.http = http
        self._mailto = mailto
        self.timeout_s = timeout_s
        interval = POLITE_INTERVAL_S if mailto else PUBLIC_INTERVAL_S
        self._spacer = RequestSpacer(interval, clock=clock, sleep=sleep)

    def __repr__(self) -> str:
        return f"CrossrefSearch(mailto={'set' if self._mailto else 'unset'})"

    async def search(self, query: str, limit: int) -> list[SearchHit]:
        if limit <= 0:
            return []
        agent = f"{USER_AGENT} (mailto:{self._mailto})" if self._mailto else USER_AGENT
        params: dict[str, str | int] = {
            "query": query,
            "rows": min(limit, MAX_ROWS),
            "select": ",".join(SELECT_FIELDS),
        }
        async with self._spacer.turn():
            body = await fetch_bytes(
                self.http,
                self.name,
                API_URL,
                params=params,
                headers={"User-Agent": agent},
                timeout_s=self.timeout_s,
                max_bytes=MAX_RESPONSE_BYTES,
            )
        return parse_works(body)[:limit]


def parse_works(body: bytes) -> list[SearchHit]:
    try:
        payload: Any = json.loads(body)
    except ValueError:
        raise SearchError(CrossrefSearch.name, "invalid_json", transient=False) from None
    ok = isinstance(payload, dict) and payload.get("status") == "ok"
    message = payload.get("message") if ok else None
    items = message.get("items") if isinstance(message, dict) else None
    if not isinstance(items, list):
        raise SearchError(CrossrefSearch.name, "unexpected_payload", transient=False)
    hits: list[SearchHit] = []
    for work in items:
        if not isinstance(work, dict) or work.get("type") in SKIPPED_TYPES:
            continue
        doi = bare_doi(work.get("DOI"))
        url = work.get("URL")
        if not is_http_url(url):
            if doi is None:
                continue
            url = f"https://doi.org/{doi}"
        hits.append(
            SearchHit(
                url=url.strip(),
                title=_title(work.get("title")),
                snippet=truncate(strip_jats(work.get("abstract")), SNIPPET_CHARS),
                source_type="academic",
                provider=CrossrefSearch.name,
                published_at=date_parts(work.get("issued")),
                doi=doi,
                citation_count=as_int(work.get("is-referenced-by-count")),
            )
        )
    return hits


def strip_jats(value: object) -> str:
    """Plain text from a JATS (or HTML) fragment: tags removed, entities decoded, spaces collapsed.

    Block tags become spaces and inline tags vanish, so ``H<sub>2</sub>O`` stays ``H2O``. A
    leading "Abstract" heading is dropped. Entities are decoded twice because some deposits
    escape them twice (``&amp;nbsp;``).
    """
    if not isinstance(value, str):
        return ""
    text = _LEADING_HEADING.sub("", value)
    text = _TAG.sub("", _BLOCK_TAG.sub(" ", text))
    return clean_text(html.unescape(html.unescape(text)))


def _title(value: object) -> str:
    """Crossref titles are a list of strings; the first non-empty one, tags stripped."""
    titles = value if isinstance(value, list) else [value]
    for title in titles:
        if text := strip_jats(title):
            return text
    return ""


def date_parts(value: object) -> str | None:
    """``YYYY-MM-DD``, ``YYYY-MM`` or ``YYYY`` from ``{"date-parts": [[y, m, d]]}``, as precise as
    the source; ``None`` when missing or invalid (``[[null]]`` happens)."""
    parts = value.get("date-parts") if isinstance(value, dict) else None
    first = parts[0] if isinstance(parts, list) and parts else None
    if not isinstance(first, list) or not first:
        return None
    numbers = [as_int(p) for p in first[:3]]
    if any(n is None for n in numbers):
        return None
    year, month, day = [*numbers, None, None][:3]
    if year is None or not 1000 <= year <= 9999:
        return None
    try:
        if day is not None and month is not None:
            return date(year, month, day).isoformat()
        if month is not None:
            return date(year, month, 1).isoformat()[:7]
    except ValueError:
        return None
    return f"{year:04d}"

"""Preprint search through the arXiv export API (Atom 1.0 feed).

``GET https://export.arxiv.org/api/query?search_query=all:<q>&start=0&max_results=N&sortBy=relevance``
(https://info.arxiv.org/help/api/user-manual.html). arXiv's terms of use ask for "no more than one
request every three seconds" and a single connection at a time
(https://info.arxiv.org/help/api/tou.html): one ``ArxivSearch`` instance serialises its requests
behind an ``asyncio.Lock`` and spaces their starts by ``min_interval_s`` on a monotonic clock, so
build it once per process and share it.

Bad requests come back as HTTP 400 with a one-entry error feed whose ``id`` points at
``https://arxiv.org/api/errors#...``; an error entry inside a 200 is treated the same way.
The feed is parsed with stdlib ElementTree: Python 3.12's bundled expat (>= 2.4) refuses
entity-expansion bombs, ElementTree never fetches external entities, and a body carrying a
DOCTYPE is rejected outright (the arXiv feed never has one). Bodies over ~2 MB are refused.
"""

import asyncio
import time
import xml.etree.ElementTree as ET
from collections.abc import Awaitable, Callable

import httpx

from app.tools.search.base import SearchError, SearchHit, clean_text, fetch_bytes, iso_date

API_URL = "https://export.arxiv.org/api/query"
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
MAX_RESULTS = 100  # one request per 3 s: keep pages small and the 2 MB cap comfortably out of reach

ATOM = "{http://www.w3.org/2005/Atom}"
ARXIV = "{http://arxiv.org/schemas/atom}"


class ArxivSearch:
    name = "arxiv"

    def __init__(
        self,
        http: httpx.AsyncClient,
        min_interval_s: float = 3.0,
        *,
        timeout_s: float = 20,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self.http = http
        self.min_interval_s = min_interval_s
        self.timeout_s = timeout_s
        self._clock = clock
        self._sleep = sleep
        self._lock = asyncio.Lock()
        self._last_start: float | None = None

    async def search(self, query: str, limit: int) -> list[SearchHit]:
        if limit <= 0:
            return []
        params: dict[str, str | int] = {
            "search_query": f"all:{' '.join(query.split())}",
            "start": 0,
            "max_results": min(limit, MAX_RESULTS),
            "sortBy": "relevance",
        }
        # Held for the whole request: one connection at a time, starts >= min_interval_s apart.
        async with self._lock:
            if self._last_start is not None:
                wait = self._last_start + self.min_interval_s - self._clock()
                if wait > 0:
                    await self._sleep(wait)
            self._last_start = self._clock()
            body = await fetch_bytes(
                self.http,
                self.name,
                API_URL,
                params=params,
                timeout_s=self.timeout_s,
                max_bytes=MAX_RESPONSE_BYTES,
            )
        return parse_feed(body)[:limit]


def parse_feed(body: bytes) -> list[SearchHit]:
    if b"<!DOCTYPE" in body or b"<!ENTITY" in body:
        raise SearchError(ArxivSearch.name, "invalid_xml", transient=False)
    try:
        # Safe on this untrusted input: DTDs rejected above, expat >= 2.4 (module docstring).
        root = ET.fromstring(body)  # noqa: S314
    except ET.ParseError:
        raise SearchError(ArxivSearch.name, "invalid_xml", transient=False) from None
    if root.tag != f"{ATOM}feed":
        raise SearchError(ArxivSearch.name, "unexpected_payload", transient=False)
    hits: list[SearchHit] = []
    for entry in root.iterfind(f"{ATOM}entry"):
        entry_id = (entry.findtext(f"{ATOM}id") or "").strip()
        if "/api/errors" in entry_id:
            raise SearchError(ArxivSearch.name, "api_error", transient=False)
        url = _abs_url(entry, entry_id)
        if url is None:
            continue
        doi = clean_text(entry.findtext(f"{ARXIV}doi")) or None
        hits.append(
            SearchHit(
                url=url,
                title=clean_text(entry.findtext(f"{ATOM}title")),
                snippet=clean_text(entry.findtext(f"{ATOM}summary")),
                source_type="preprint",
                provider=ArxivSearch.name,
                published_at=iso_date(entry.findtext(f"{ATOM}published")),
                doi=doi,
            )
        )
    return hits


def _abs_url(entry: ET.Element, entry_id: str) -> str | None:
    """The abstract page: the ``rel="alternate"`` HTML link, else the entry id, on https."""
    for link in entry.iterfind(f"{ATOM}link"):
        if link.get("rel") == "alternate" and link.get("type", "text/html") == "text/html":
            href = (link.get("href") or "").strip()
            if href.startswith(("https://arxiv.org/abs/", "http://arxiv.org/abs/")):
                return _https(href)
    if entry_id.startswith(("https://arxiv.org/abs/", "http://arxiv.org/abs/")):
        return _https(entry_id)
    return None


def _https(url: str) -> str:
    return "https://" + url.removeprefix("http://").removeprefix("https://")

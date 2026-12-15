"""Scholarly search through the Semantic Scholar Academic Graph API (paper relevance search).

``GET https://api.semanticscholar.org/graph/v1/paper/search?query=<q>&limit=N&fields=...``
(https://api.semanticscholar.org/api-docs/graph). ``limit`` is at most 100; only ``paperId`` and
``title`` come back unless ``fields`` asks for more. The query is plain text with no special
syntax, and hyphenated terms match nothing, so hyphens are sent as spaces.

Rate limits (https://www.semanticscholar.org/product/api, checked Dec 2026): requests without a
key share one pool of 1000 requests/s among all unauthenticated users and are throttled further
under load (all three keyless shape checks in Dec 2026 were answered 429, so set a key); an API
key, sent in the ``x-api-key`` header, starts at 1 request/s on all endpoints.
Either way one ``SemanticScholarSearch`` serialises its requests and spaces their starts by
``min_interval_s`` (1 s), so build it once per process. The key goes in the header only, never
in a URL, a log line or an error message.

Terms: use is governed by the Semantic Scholar API License Agreement
(https://www.semanticscholar.org/product/api/license), which asks for attribution to
"Semantic Scholar" and forbids circumventing rate limits.
"""

import asyncio
import json
import re
import time
from collections.abc import Awaitable, Callable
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
    iso_date,
    truncate,
)

API_URL = "https://api.semanticscholar.org/graph/v1/paper/search"
PAPER_PAGE = "https://www.semanticscholar.org/paper/"
MAX_RESPONSE_BYTES = 5 * 1024 * 1024  # the API caps responses at 10 MB; 100 abstracts fit easily
MAX_LIMIT = 100
SNIPPET_CHARS = 600
FIELDS = (
    "paperId",
    "url",
    "title",
    "abstract",
    "tldr",
    "year",
    "publicationDate",
    "externalIds",
    "citationCount",
    "openAccessPdf",
)
_PAPER_ID = re.compile(r"[0-9A-Za-z]{1,64}")


class SemanticScholarSearch:
    name = "semantic_scholar"

    def __init__(
        self,
        http: httpx.AsyncClient,
        api_key: str | None = None,
        *,
        timeout_s: float = 15,
        min_interval_s: float = 1.0,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self.http = http
        self._api_key = api_key or None
        self.timeout_s = timeout_s
        self._spacer = RequestSpacer(min_interval_s, clock=clock, sleep=sleep)

    def __repr__(self) -> str:
        return f"SemanticScholarSearch(api_key={'set' if self._api_key else 'unset'})"

    async def search(self, query: str, limit: int) -> list[SearchHit]:
        if limit <= 0:
            return []
        headers = {"x-api-key": self._api_key} if self._api_key else None
        params: dict[str, str | int] = {
            "query": " ".join(query.replace("-", " ").split()),
            "limit": min(limit, MAX_LIMIT),
            "fields": ",".join(FIELDS),
        }
        async with self._spacer.turn():
            body = await fetch_bytes(
                self.http,
                self.name,
                API_URL,
                params=params,
                headers=headers,
                timeout_s=self.timeout_s,
                max_bytes=MAX_RESPONSE_BYTES,
            )
        return parse_papers(body)[:limit]


def parse_papers(body: bytes) -> list[SearchHit]:
    try:
        payload: Any = json.loads(body)
    except ValueError:
        raise SearchError(SemanticScholarSearch.name, "invalid_json", transient=False) from None
    if not isinstance(payload, dict):
        raise SearchError(SemanticScholarSearch.name, "unexpected_payload", transient=False)
    # A search with no matches may answer ``{"total": 0, "offset": 0}`` without ``data``.
    papers = payload.get("data", [] if "total" in payload else None)
    if not isinstance(papers, list):
        raise SearchError(SemanticScholarSearch.name, "unexpected_payload", transient=False)
    hits: list[SearchHit] = []
    for paper in papers:
        if not isinstance(paper, dict):
            continue
        url = _paper_url(paper)
        if url is None:
            continue
        external = paper.get("externalIds")
        hits.append(
            SearchHit(
                url=url,
                title=clean_text(paper.get("title")),
                snippet=truncate(_summary(paper), SNIPPET_CHARS),
                source_type="academic",
                provider=SemanticScholarSearch.name,
                published_at=_published(paper),
                doi=bare_doi(external.get("DOI")) if isinstance(external, dict) else None,
                citation_count=as_int(paper.get("citationCount")),
            )
        )
    return hits


def _paper_url(paper: dict[str, Any]) -> str | None:
    """Open-access PDF, else the paper's Semantic Scholar page (``url``, else built from its id)."""
    pdf = paper.get("openAccessPdf")
    pdf_url = pdf.get("url") if isinstance(pdf, dict) else None
    if is_http_url(pdf_url):
        return pdf_url.strip()
    page = paper.get("url")
    if is_http_url(page):
        return page.strip()
    paper_id = paper.get("paperId")
    if isinstance(paper_id, str) and _PAPER_ID.fullmatch(paper_id):
        return PAPER_PAGE + paper_id
    return None


def _summary(paper: dict[str, Any]) -> str:
    """The abstract, else the TLDR (abstracts are withheld for some papers for legal reasons)."""
    abstract = clean_text(paper.get("abstract"))
    if abstract:
        return abstract
    tldr = paper.get("tldr")
    return clean_text(tldr.get("text")) if isinstance(tldr, dict) else ""


def _published(paper: dict[str, Any]) -> str | None:
    """``publicationDate`` (YYYY-MM-DD), else ``year`` alone: no month or day is made up."""
    if (date := iso_date(paper.get("publicationDate"))) is not None:
        return date
    year = as_int(paper.get("year"))
    return f"{year:04d}" if year is not None and 1000 <= year <= 9999 else None

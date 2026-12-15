"""Scholarly search through OpenAlex ``/works`` (https://help.openalex.org/api-reference/).

``GET https://api.openalex.org/works?search=<q>&per_page=N&select=...``. ``select`` takes root-level
fields only (https://help.openalex.org/api/selecting-fields/). ``per_page`` is at most 100.

Authentication (since Feb 2026, https://help.openalex.org/api-reference/authentication): a free API
key goes either in the ``api_key`` query parameter or as ``Authorization: Bearer <key>``; both work
identically. This client uses the header so the key never appears in a URL, and therefore never in
httpx's request log line or in an error message. Without a key, requests share a small per-IP daily
budget. The old ``mailto`` parameter and the polite pool were retired with the key rollout, so
``mailto`` is accepted for configuration compatibility but is not sent.
"""

import json
from typing import Any

import httpx

from app.tools.search.base import (
    SearchError,
    SearchHit,
    clean_text,
    fetch_bytes,
    is_http_url,
    iso_date,
)

API_URL = "https://api.openalex.org/works"
MAX_RESPONSE_BYTES = 5 * 1024 * 1024
MAX_PER_PAGE = 100
SNIPPET_CHARS = 600
MAX_ABSTRACT_POSITION = 5000  # ignore absurd positions in a malformed inverted index
SELECT_FIELDS = (
    "id",
    "doi",
    "display_name",
    "publication_date",
    "cited_by_count",
    "primary_location",
    "abstract_inverted_index",
)


class OpenAlexSearch:
    name = "openalex"

    def __init__(
        self,
        http: httpx.AsyncClient,
        api_key: str | None = None,
        mailto: str | None = None,
        *,
        timeout_s: float = 15,
    ) -> None:
        self.http = http
        self._api_key = api_key or None
        self.mailto = mailto or None  # retired by OpenAlex in 2026; kept, never sent
        self.timeout_s = timeout_s

    def __repr__(self) -> str:
        return f"OpenAlexSearch(api_key={'set' if self._api_key else 'unset'})"

    async def search(self, query: str, limit: int) -> list[SearchHit]:
        if limit <= 0:
            return []
        headers = {"Authorization": f"Bearer {self._api_key}"} if self._api_key else None
        body = await fetch_bytes(
            self.http,
            self.name,
            API_URL,
            params={
                "search": query,
                "per_page": min(limit, MAX_PER_PAGE),
                "select": ",".join(SELECT_FIELDS),
            },
            headers=headers,
            timeout_s=self.timeout_s,
            max_bytes=MAX_RESPONSE_BYTES,
        )
        return parse_works(body)[:limit]


def parse_works(body: bytes) -> list[SearchHit]:
    try:
        payload: Any = json.loads(body)
    except ValueError:
        raise SearchError(OpenAlexSearch.name, "invalid_json", transient=False) from None
    results = payload.get("results") if isinstance(payload, dict) else None
    if not isinstance(results, list):
        raise SearchError(OpenAlexSearch.name, "unexpected_payload", transient=False)
    hits: list[SearchHit] = []
    for work in results:
        if not isinstance(work, dict):
            continue
        doi = bare_doi(work.get("doi"))
        url = _work_url(work, doi)
        if url is None:
            continue
        hits.append(
            SearchHit(
                url=url,
                title=clean_text(work.get("display_name")),
                snippet=rebuild_abstract(work.get("abstract_inverted_index")),
                source_type="academic",
                provider=OpenAlexSearch.name,
                published_at=iso_date(work.get("publication_date")),
                doi=doi,
                citation_count=_as_int(work.get("cited_by_count")),
            )
        )
    return hits


def _as_int(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def bare_doi(value: object) -> str | None:
    """``10.x/y`` from ``https://doi.org/10.x/y`` (OpenAlex's form), ``doi:10.x/y`` or bare."""
    if not isinstance(value, str):
        return None
    doi = value.strip()
    for prefix in ("https://doi.org/", "http://doi.org/", "https://dx.doi.org/", "doi:"):
        if doi.lower().startswith(prefix):
            doi = doi[len(prefix) :]
            break
    return doi if doi.startswith("10.") else None


def _work_url(work: dict[str, Any], doi: str | None) -> str | None:
    location = work.get("primary_location")
    landing = location.get("landing_page_url") if isinstance(location, dict) else None
    if is_http_url(landing):
        return landing.strip()
    if doi is not None:
        return f"https://doi.org/{doi}"
    work_id = work.get("id")
    return work_id.strip() if is_http_url(work_id) else None


def rebuild_abstract(index: object, max_chars: int = SNIPPET_CHARS) -> str:
    """Rebuild the abstract text from OpenAlex's ``{word: [positions]}`` inverted index.

    Truncated at a word boundary to about ``max_chars`` characters, with an ellipsis when cut.
    """
    if not isinstance(index, dict):
        return ""
    by_position: dict[int, str] = {}
    for word, positions in index.items():
        if not isinstance(word, str) or not isinstance(positions, list):
            continue
        for raw in positions:
            pos = _as_int(raw)
            if pos is not None and 0 <= pos <= MAX_ABSTRACT_POSITION:
                by_position[pos] = word
    text = clean_text(" ".join(by_position[p] for p in sorted(by_position)))
    if len(text) <= max_chars:
        return text
    cut = text[:max_chars]
    if " " in cut:
        cut = cut.rsplit(" ", 1)[0]
    return cut.rstrip(" ,;:") + "…"

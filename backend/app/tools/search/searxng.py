"""Web search through the self-hosted SearXNG instance (JSON API).

``GET {base_url}/search?q=...&format=json&pageno=1`` (https://docs.searxng.org/dev/search_api.html).
The ``json`` format must be enabled under ``search.formats`` in the instance's ``settings.yml``;
otherwise SearXNG answers 403, which surfaces here as a non-transient ``SearchError``.
Each result is a ``MainResult`` dict with ``url``, ``title``, ``content`` and ``publishedDate``
(an ISO datetime string or null).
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

MAX_RESPONSE_BYTES = 2 * 1024 * 1024


class SearxngSearch:
    name = "searxng"

    def __init__(self, base_url: str, http: httpx.AsyncClient, timeout_s: float = 10) -> None:
        self.base_url = base_url.rstrip("/")
        self.http = http
        self.timeout_s = timeout_s

    async def search(self, query: str, limit: int) -> list[SearchHit]:
        if limit <= 0:
            return []
        body = await fetch_bytes(
            self.http,
            self.name,
            f"{self.base_url}/search",
            params={"q": query, "format": "json", "pageno": 1},
            timeout_s=self.timeout_s,
            max_bytes=MAX_RESPONSE_BYTES,
        )
        return parse_results(body, limit)


def parse_results(body: bytes, limit: int) -> list[SearchHit]:
    try:
        payload: Any = json.loads(body)
    except ValueError:
        raise SearchError(SearxngSearch.name, "invalid_json", transient=False) from None
    results = payload.get("results") if isinstance(payload, dict) else None
    if not isinstance(results, list):
        raise SearchError(SearxngSearch.name, "unexpected_payload", transient=False)
    unresponsive = payload.get("unresponsive_engines") or []
    if not results and unresponsive:
        # every engine that could answer refused (CAPTCHA, 429, suspended): report it instead of
        # looking like a query with no results
        raise SearchError(SearxngSearch.name, "engines_unavailable", transient=False)
    hits: list[SearchHit] = []
    for item in results:
        if not isinstance(item, dict) or not is_http_url(item.get("url")):
            continue
        hits.append(
            SearchHit(
                url=item["url"].strip(),
                title=clean_text(item.get("title")),
                snippet=clean_text(item.get("content")),
                source_type="web",
                provider=SearxngSearch.name,
                published_at=iso_date(item.get("publishedDate")),
            )
        )
        if len(hits) == limit:
            break
    return hits

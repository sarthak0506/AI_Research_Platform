"""Search providers: SearXNG (web), arXiv (preprints), and OpenAlex, Semantic Scholar and Crossref
(scholarly works).

The enabled set comes from ``.env``: ``SEARCH_PROVIDER`` names the web provider and
``ACADEMIC_SOURCES`` (comma-separated) the academic ones; the caller joins both lists and hands
them to ``build_providers``. Build the providers once per process and reuse them: ``ArxivSearch``,
``SemanticScholarSearch`` and ``CrossrefSearch`` space their own requests, so a fresh instance per
run would defeat the APIs' rate limits (arXiv 1 request / 3 s, Semantic Scholar 1 / s, Crossref
1 / s, or 3 / s with a contact address).
"""

from collections.abc import Sequence

import httpx

from app.tools.search.arxiv import ArxivSearch
from app.tools.search.base import SearchError, SearchHit, SearchProvider, search_all
from app.tools.search.crossref import CrossrefSearch
from app.tools.search.openalex import OpenAlexSearch
from app.tools.search.searxng import SearxngSearch
from app.tools.search.semantic_scholar import SemanticScholarSearch

PROVIDER_NAMES = ("searxng", "arxiv", "openalex", "semantic_scholar", "crossref")

__all__ = [
    "PROVIDER_NAMES",
    "ArxivSearch",
    "CrossrefSearch",
    "OpenAlexSearch",
    "SearchError",
    "SearchHit",
    "SearchProvider",
    "SearxngSearch",
    "SemanticScholarSearch",
    "build_providers",
    "search_all",
]


def build_providers(
    names: Sequence[str],
    http: httpx.AsyncClient,
    *,
    searxng_url: str,
    openalex_api_key: str | None = None,
    mailto: str | None = None,
    semantic_scholar_api_key: str | None = None,
) -> list[SearchProvider]:
    """Providers for ``names`` in order. Names are trimmed and case-insensitive; blanks (from a
    trailing comma) and repeats are skipped. An unknown name raises ``ValueError``.

    ``mailto`` is the Crossref contact address (polite pool); OpenAlex accepts it but no longer
    uses it. A malformed address raises ``ValueError`` when crossref is enabled."""
    providers: list[SearchProvider] = []
    seen: set[str] = set()
    for raw in names:
        name = raw.strip().lower()
        if not name or name in seen:
            continue
        seen.add(name)
        if name == "searxng":
            if not searxng_url.strip():
                raise ValueError("searxng is enabled but searxng_url is empty")
            providers.append(SearxngSearch(searxng_url, http))
        elif name == "arxiv":
            providers.append(ArxivSearch(http))
        elif name == "openalex":
            providers.append(OpenAlexSearch(http, api_key=openalex_api_key, mailto=mailto))
        elif name == "semantic_scholar":
            providers.append(SemanticScholarSearch(http, api_key=semantic_scholar_api_key))
        elif name == "crossref":
            providers.append(CrossrefSearch(http, mailto=mailto))
        else:
            expected = ", ".join(PROVIDER_NAMES)
            raise ValueError(f"unknown search provider {raw.strip()!r}; expected one of {expected}")
    return providers

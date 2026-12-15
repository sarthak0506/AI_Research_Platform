import asyncio
import itertools
import json
import logging
import traceback
from collections.abc import Callable

import httpx
import pytest
import respx
from app.tools.search import (
    PROVIDER_NAMES,
    ArxivSearch,
    CrossrefSearch,
    OpenAlexSearch,
    SearchError,
    SearchHit,
    SearchProvider,
    SearxngSearch,
    SemanticScholarSearch,
    build_providers,
    search_all,
)
from app.tools.search.arxiv import API_URL as ARXIV_URL
from app.tools.search.arxiv import arxiv_query
from app.tools.search.crossref import API_URL as CROSSREF_URL
from app.tools.search.crossref import date_parts, strip_jats
from app.tools.search.openalex import API_URL as OPENALEX_URL
from app.tools.search.openalex import rebuild_abstract
from app.tools.search.semantic_scholar import API_URL as S2_URL

SEARXNG = "http://searxng:8080"
OPENALEX_KEY = "oa-test-key-7f3c9e"  # pragma: allowlist secret
S2_KEY = "s2-test-key-4b1d8a"  # pragma: allowlist secret
MAILTO = "contact-7d2e@research.example"
MAILTO_MARK = "contact-7d2e"  # survives URL encoding ("@" becomes "%40"), so leak checks use it

# Shape copied from a live export.arxiv.org response (Dec 2026); titles and abstracts are made up.
ARXIV_FEED = """<?xml version='1.0' encoding='UTF-8'?>
<feed xmlns:opensearch="http://a9.com/-/spec/opensearch/1.1/"
      xmlns:arxiv="http://arxiv.org/schemas/atom" xmlns="http://www.w3.org/2005/Atom">
  <id>https://arxiv.org/api/qbQ8m3j5q5Gj1ci38mPicAWYXZo</id>
  <title>arXiv Query: search_query=all:graph OR all:attention&amp;id_list=&amp;start=0
    &amp;max_results=2</title>
  <updated>2026-12-15T07:33:54Z</updated>
  <link
    href="https://arxiv.org/api/query?search_query=all:graph+OR+all:attention&amp;start=0&amp;max_results=2"
    type="application/atom+xml"/>
  <opensearch:itemsPerPage>2</opensearch:itemsPerPage>
  <opensearch:totalResults>48211</opensearch:totalResults>
  <opensearch:startIndex>0</opensearch:startIndex>
  <entry>
    <id>http://arxiv.org/abs/2401.01234v2</id>
    <title>Sparse Attention for Large
      Graph Neural Networks</title>
    <updated>2024-02-03T10:00:00Z</updated>
    <link href="https://arxiv.org/abs/2401.01234v2" rel="alternate" type="text/html"/>
    <link href="https://arxiv.org/pdf/2401.01234v2" rel="related" type="application/pdf"
          title="pdf"/>
    <summary>We study sparse attention on graphs with
  millions of nodes &amp; edges, and show that x &lt; y holds.</summary>
    <category term="cs.LG" scheme="http://arxiv.org/schemas/atom"/>
    <published>2024-01-04T18:59:59Z</published>
    <arxiv:comment>12 pages, 4 figures</arxiv:comment>
    <arxiv:primary_category term="cs.LG"/>
    <arxiv:journal_ref>J. Graph Learn. 3 (2024) 1-12</arxiv:journal_ref>
    <author>
      <name>A. Researcher</name>
    </author>
    <arxiv:doi>10.1234/jgl.2024.001</arxiv:doi>
    <link rel="related" href="https://doi.org/10.1234/jgl.2024.001" title="doi"/>
  </entry>
  <entry>
    <id>http://arxiv.org/abs/2312.09876v1</id>
    <title>Message Passing Without Messages</title>
    <updated>2023-12-15T09:30:00Z</updated>
    <summary>A short abstract.</summary>
    <category term="cs.LG" scheme="http://arxiv.org/schemas/atom"/>
    <published>2023-12-15T09:30:00Z</published>
    <arxiv:primary_category term="cs.LG"/>
    <author>
      <name>B. Scientist</name>
    </author>
  </entry>
</feed>
"""

ARXIV_ERROR_FEED = """<?xml version='1.0' encoding='UTF-8'?>
<feed xmlns:opensearch="http://a9.com/-/spec/opensearch/1.1/"
      xmlns:arxiv="http://arxiv.org/schemas/atom" xmlns="http://www.w3.org/2005/Atom">
  <id>https://arxiv.org/</id>
  <title>arXiv Search Results</title>
  <updated>2026-12-15T07:34:06Z</updated>
  <entry>
    <id>https://arxiv.org/api/errors#start_must_be_non-negative</id>
    <title>Error</title>
    <summary>start must be non-negative</summary>
  </entry>
</feed>
"""


def openalex_work(**overrides: object) -> dict[str, object]:
    work: dict[str, object] = {
        "id": "https://openalex.org/W2116341502",
        "doi": "https://doi.org/10.1109/tnn.2008.2005605",
        "display_name": "The Graph Neural Network Model",
        "publication_date": "2008-12-10",
        "cited_by_count": 13110,
        "primary_location": {
            "landing_page_url": "https://ieeexplore.ieee.org/document/4700287",
            "pdf_url": None,
        },
        "abstract_inverted_index": {"Many": [0], "underlying": [1], "relationships": [2]},
    }
    work.update(overrides)
    return work


class FakeClock:
    """Monotonic fake time. ``sleep`` yields to the loop, then wakes at ``now + seconds``, so
    concurrent sleepers overlap like real ones instead of adding up."""

    def __init__(self) -> None:
        self.now = 1000.0
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        wake_at = self.now + seconds
        await asyncio.sleep(0)
        self.now = max(self.now, wake_at)


def arxiv(http: httpx.AsyncClient) -> ArxivSearch:
    clock = FakeClock()
    return ArxivSearch(http, clock=clock, sleep=clock.sleep)


def semantic_scholar(http: httpx.AsyncClient, api_key: str | None = None) -> SemanticScholarSearch:
    clock = FakeClock()
    return SemanticScholarSearch(http, api_key, clock=clock, sleep=clock.sleep)


def crossref(http: httpx.AsyncClient, mailto: str | None = None) -> CrossrefSearch:
    clock = FakeClock()
    return CrossrefSearch(http, mailto, clock=clock, sleep=clock.sleep)


# Shape from the Graph API reference (api.semanticscholar.org/graph/v1/swagger.json, Dec 2026):
# the three live shape checks were answered 429 by the shared unauthenticated pool. Values made up.
def s2_paper(**overrides: object) -> dict[str, object]:
    paper: dict[str, object] = {
        "paperId": "649def34f8be52c8b66281af98ae884c09aef38b",  # pragma: allowlist secret
        "externalIds": {"MAG": "2116341502", "DOI": "10.1109/TNN.2008.2005605", "CorpusId": 2061},
        "url": "https://www.semanticscholar.org/paper/649def34f8be52c8b66281af98ae884c09aef38b",
        "title": "The Graph  Neural Network\nModel",
        "abstract": "Many underlying relationships among data can be represented as graphs.",
        "year": 2009,
        "citationCount": 6120,
        "publicationDate": "2009-01-01",
        "openAccessPdf": {
            "url": "https://repository.example.edu/gnn.pdf",
            "status": "GREEN",
            "license": None,
            "disclaimer": "Notice: Paper or abstract available at https://repository.example.edu.",
        },
        "tldr": {"model": "tldr@v2.0.0", "text": "A neural model that works on graphs."},
    }
    paper.update(overrides)
    return paper


# Shape copied from a live api.crossref.org /works?query=...&select=... response (Dec 2026);
# titles and abstracts are made up.
def crossref_work(**overrides: object) -> dict[str, object]:
    work: dict[str, object] = {
        "DOI": "10.2139/ssrn.4993784",
        "title": ["Attention Is All You Need: A Valuation Study"],
        "URL": "https://doi.org/10.2139/ssrn.4993784",
        "issued": {"date-parts": [[2024, 3, 7]]},
        "abstract": "<jats:p>We value tokens.</jats:p>",
        "is-referenced-by-count": 4,
        "type": "posted-content",
    }
    work.update(overrides)
    return work


def crossref_payload(*items: dict[str, object]) -> dict[str, object]:
    return {
        "status": "ok",
        "message-type": "work-list",
        "message-version": "1.0.0",
        "message": {
            "facets": {},
            "total-results": 1415388,
            "items": list(items),
            "items-per-page": len(items),
            "query": {"start-index": 0, "search-terms": "attention"},
        },
    }


@pytest.mark.asyncio
async def test_searxng_parses_json() -> None:
    payload = {
        "query": "graph neural networks",
        "results": [
            {
                "url": "https://example.org/gnn",
                "title": "  Graph   neural networks ",
                "content": "An overview\nof GNNs.",
                "publishedDate": "2024-05-01T12:30:00",
                "engine": "duckduckgo",
            },
            {"url": "http://example.com/b", "title": "B", "content": None, "publishedDate": None},
        ],
        "answers": [],
        "suggestions": [],
    }
    async with httpx.AsyncClient() as http:
        with respx.mock(assert_all_called=True) as router:
            route = router.get(f"{SEARXNG}/search").mock(
                return_value=httpx.Response(200, json=payload)
            )
            hits = await SearxngSearch(f"{SEARXNG}/", http).search("graph neural networks", 10)

    params = route.calls.last.request.url.params
    assert (params["q"], params["format"], params["pageno"]) == (
        "graph neural networks",
        "json",
        "1",
    )
    assert hits == [
        SearchHit(
            url="https://example.org/gnn",
            title="Graph neural networks",
            snippet="An overview of GNNs.",
            source_type="web",
            provider="searxng",
            published_at="2024-05-01",
        ),
        SearchHit(
            url="http://example.com/b", title="B", snippet="", source_type="web", provider="searxng"
        ),
    ]


@pytest.mark.asyncio
async def test_searxng_skips_non_http_urls() -> None:
    results = [
        {"url": "javascript:alert(1)", "title": "x"},
        {"url": "ftp://files.example.org/paper.pdf", "title": "x"},
        {"url": "data:text/html,<p>hi</p>", "title": "x"},
        {"url": "https://", "title": "no host"},
        {"title": "no url"},
        {"url": None, "title": "null url"},
        {"url": "https://a.example/1", "title": "1"},
        {"url": "http://b.example/2", "title": "2"},
        {"url": "https://c.example/3", "title": "3"},
    ]
    async with httpx.AsyncClient() as http:
        with respx.mock(assert_all_called=True) as router:
            router.get(f"{SEARXNG}/search").respond(200, json={"results": results})
            hits = await SearxngSearch(SEARXNG, http).search("q", 2)
    assert [h.url for h in hits] == ["https://a.example/1", "http://b.example/2"]


@pytest.mark.asyncio
async def test_searxng_engines_refusing_is_an_error_not_an_empty_result() -> None:
    body = {"results": [], "unresponsive_engines": [["duckduckgo", "CAPTCHA"]]}
    async with httpx.AsyncClient() as http:
        with respx.mock(assert_all_called=True) as router:
            router.get(f"{SEARXNG}/search").respond(200, json=body)
            with pytest.raises(SearchError) as caught:
                await SearxngSearch(SEARXNG, http).search("q", 5)
    assert caught.value.reason == "engines_unavailable"


@pytest.mark.asyncio
async def test_searxng_no_results_without_refusals_is_empty() -> None:
    async with httpx.AsyncClient() as http:
        with respx.mock(assert_all_called=True) as router:
            router.get(f"{SEARXNG}/search").respond(200, json={"results": []})
            assert await SearxngSearch(SEARXNG, http).search("q", 5) == []


def test_arxiv_query_requires_every_term() -> None:
    q = "What is the impact of generative AI on jobs in India 2020-2024?"
    assert arxiv_query(q) == ("all:impact AND all:generative AND all:AI AND all:jobs AND all:India")
    assert arxiv_query(q, 3) == "all:impact AND all:generative AND all:AI"
    assert arxiv_query("2024") == "all:2024"


@pytest.mark.asyncio
async def test_arxiv_retries_with_fewer_terms_when_nothing_matches() -> None:
    empty = ARXIV_FEED.split("<entry>")[0] + "</feed>"
    async with httpx.AsyncClient() as http:
        with respx.mock(assert_all_called=True) as router:
            route = router.get(ARXIV_URL).mock(
                side_effect=[httpx.Response(200, text=empty), httpx.Response(200, text=ARXIV_FEED)]
            )
            hits = await arxiv(http).search("sparse graph attention million nodes", 5)
    queries = [c.request.url.params["search_query"] for c in route.calls]
    assert queries == [
        "all:sparse AND all:graph AND all:attention AND all:million AND all:nodes",
        "all:sparse AND all:graph AND all:attention",
    ]
    assert len(hits) == 2


@pytest.mark.asyncio
async def test_arxiv_parses_atom() -> None:
    async with httpx.AsyncClient() as http:
        with respx.mock(assert_all_called=True) as router:
            route = router.get(ARXIV_URL).respond(
                200, text=ARXIV_FEED, headers={"content-type": "application/atom+xml"}
            )
            hits = await arxiv(http).search("graph  attention", 5)

    params = route.calls.last.request.url.params
    assert params["search_query"] == "all:graph AND all:attention"
    assert (params["max_results"], params["sortBy"], params["start"]) == ("5", "relevance", "0")
    assert hits == [
        SearchHit(
            url="https://arxiv.org/abs/2401.01234v2",
            title="Sparse Attention for Large Graph Neural Networks",
            snippet="We study sparse attention on graphs with millions of nodes & edges, "
            "and show that x < y holds.",
            source_type="preprint",
            provider="arxiv",
            published_at="2024-01-04",
            doi="10.1234/jgl.2024.001",
        ),
        SearchHit(
            url="https://arxiv.org/abs/2312.09876v1",  # no alternate link: the id, on https
            title="Message Passing Without Messages",
            snippet="A short abstract.",
            source_type="preprint",
            provider="arxiv",
            published_at="2023-12-15",
        ),
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status", "body", "reason"),
    [
        (400, ARXIV_ERROR_FEED, "http_400"),
        (200, ARXIV_ERROR_FEED, "api_error"),  # an error entry is never returned as a hit
        (200, "<feed><entry>", "invalid_xml"),
        (200, '<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aa">]><x>&a;</x>', "invalid_xml"),
        (200, "<feed>" + " " * (2 * 1024 * 1024) + "</feed>", "response_too_large"),
    ],
    ids=["400_error_feed", "error_entry_in_200", "truncated", "doctype_entity", "over_2mb"],
)
async def test_arxiv_rejects_bad_feeds(status: int, body: str, reason: str) -> None:
    async with httpx.AsyncClient() as http:
        with respx.mock(assert_all_called=True) as router:
            router.get(ARXIV_URL).respond(status, text=body)
            with pytest.raises(SearchError) as caught:
                await arxiv(http).search("q", 5)
    assert (caught.value.reason, caught.value.transient) == (reason, False)


@pytest.mark.asyncio
async def test_arxiv_respects_3s_interval() -> None:
    clock = FakeClock()
    started: list[float] = []
    in_flight = 0

    async def respond(request: httpx.Request) -> httpx.Response:
        nonlocal in_flight
        in_flight += 1
        assert in_flight == 1, "arXiv allows a single connection at a time"
        started.append(clock.now)
        await clock.sleep(1.0)  # the request itself takes a second and yields to the others
        in_flight -= 1
        return httpx.Response(200, text=ARXIV_FEED)

    async with httpx.AsyncClient() as http:
        search = ArxivSearch(http, clock=clock, sleep=clock.sleep)
        with respx.mock(assert_all_called=True) as router:
            router.get(ARXIV_URL).mock(side_effect=respond)
            await asyncio.gather(
                search.search("a", 1), search.search("b", 1), search.search("c", 1)
            )

    assert len(started) == 3
    assert all(later - earlier >= 3.0 for earlier, later in itertools.pairwise(started))
    # The first call never waits; the next ones wait out the rest of the 3 s after the 1 s call.
    assert [s for s in clock.sleeps if s != 1.0] == [pytest.approx(2.0), pytest.approx(2.0)]


@pytest.mark.asyncio
async def test_openalex_sends_api_key() -> None:
    async with httpx.AsyncClient() as http:
        with respx.mock(assert_all_called=True) as router:
            route = router.get(OPENALEX_URL).respond(200, json={"results": [openalex_work()]})
            hits = await OpenAlexSearch(http, api_key=OPENALEX_KEY).search("gnn", 5)
            keyed = route.calls.last.request
            await OpenAlexSearch(http, api_key="", mailto="me@example.org").search("gnn", 5)
            keyless = route.calls.last.request

    assert keyed.headers["Authorization"] == f"Bearer {OPENALEX_KEY}"
    assert OPENALEX_KEY not in str(keyed.url)  # header, never the query string
    assert keyed.url.params["search"] == "gnn"
    assert keyed.url.params["per_page"] == "5"
    assert keyed.url.params["select"] == (
        "id,doi,display_name,publication_date,cited_by_count,primary_location,"
        "abstract_inverted_index"
    )
    assert "Authorization" not in keyless.headers
    assert "mailto" not in keyless.url.params  # retired by OpenAlex in 2026
    assert hits == [
        SearchHit(
            url="https://ieeexplore.ieee.org/document/4700287",
            title="The Graph Neural Network Model",
            snippet="Many underlying relationships",
            source_type="academic",
            provider="openalex",
            published_at="2008-12-10",
            doi="10.1109/tnn.2008.2005605",
            citation_count=13110,
        )
    ]


@pytest.mark.asyncio
async def test_openalex_rebuilds_abstract() -> None:
    index = {
        "growing": [1],
        "Despite": [0],
        "in": [3, 6],
        "interest": [2],
        "GNNs,": [4],
        "progress": [5],
        "graphs.": [7],
    }
    assert rebuild_abstract(index) == "Despite growing interest in GNNs, progress in graphs."
    assert rebuild_abstract(None) == ""

    words = {f"word{i:03d}": [i] for i in range(300)}  # ~2,400 characters of abstract
    short = rebuild_abstract(words)
    assert 550 <= len(short) <= 601
    assert short.endswith("…")
    assert short.startswith("word000 word001 ")
    assert " ".join(short[:-1].split()) == short[:-1]  # cut on a word boundary

    works = [
        openalex_work(abstract_inverted_index=words),
        openalex_work(primary_location=None, abstract_inverted_index=None),
        openalex_work(primary_location={"landing_page_url": None}, doi=None, cited_by_count=None),
    ]
    async with httpx.AsyncClient() as http:
        with respx.mock(assert_all_called=True) as router:
            router.get(OPENALEX_URL).respond(200, json={"results": works})
            hits = await OpenAlexSearch(http).search("gnn", 5)
    assert hits[0].snippet == short
    assert (hits[1].url, hits[1].snippet) == ("https://doi.org/10.1109/tnn.2008.2005605", "")
    assert (hits[2].url, hits[2].doi, hits[2].citation_count) == (
        "https://openalex.org/W2116341502",
        None,
        None,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "failure",
    [
        httpx.Response(401, json={"error": f"invalid api_key {OPENALEX_KEY}"}),
        httpx.Response(403, json={"error": "key_not_activated", "key": OPENALEX_KEY}),
        httpx.Response(500, text=f"upstream failed for Bearer {OPENALEX_KEY}"),
        httpx.ReadTimeout("timed out"),
        httpx.ConnectError("connection refused"),
    ],
    ids=["401_echoes_key", "403_echoes_key", "500_echoes_key", "read_timeout", "connect_error"],
)
async def test_api_key_not_in_error_message(
    failure: httpx.Response | Exception, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    async with httpx.AsyncClient() as http:
        provider = OpenAlexSearch(http, api_key=OPENALEX_KEY)
        with respx.mock(assert_all_called=True) as router:
            route = router.get(OPENALEX_URL)
            if isinstance(failure, Exception):
                route.mock(side_effect=failure)
            else:
                route.mock(return_value=failure)
            with pytest.raises(SearchError) as caught:
                await provider.search("gnn", 5)
            _hits, failures = await search_all([provider], "gnn", 5)

    error = caught.value
    rendered = "".join(traceback.format_exception(error))
    for text in (str(error), repr(error), error.reason, rendered, caplog.text, repr(provider)):
        assert OPENALEX_KEY not in text
    assert error.__cause__ is None
    assert OPENALEX_KEY not in json.dumps(failures)


Factory = Callable[[httpx.AsyncClient], SearchProvider]

PROVIDERS: dict[str, tuple[str, Factory]] = {
    "searxng": (f"{SEARXNG}/search", lambda http: SearxngSearch(SEARXNG, http)),
    "arxiv": (ARXIV_URL, arxiv),
    "openalex": (OPENALEX_URL, lambda http: OpenAlexSearch(http, api_key=OPENALEX_KEY)),
}

NEW_PROVIDERS: dict[str, tuple[str, Factory]] = {
    "semantic_scholar": (S2_URL, lambda http: semantic_scholar(http, S2_KEY)),
    "crossref": (CROSSREF_URL, lambda http: crossref(http, MAILTO)),
}

FAILURES = [
    pytest.param(httpx.Response(429), True, id="429"),
    pytest.param(httpx.Response(503), True, id="503"),
    pytest.param(httpx.Response(500), True, id="500"),
    pytest.param(httpx.ConnectTimeout("connect timed out"), True, id="connect_timeout"),
    pytest.param(httpx.ReadTimeout("read timed out"), True, id="read_timeout"),
    pytest.param(httpx.ConnectError("refused"), True, id="connect_error"),
    pytest.param(httpx.Response(400), False, id="400"),
    pytest.param(httpx.Response(403), False, id="403"),
    pytest.param(httpx.Response(404), False, id="404"),
    pytest.param(httpx.Response(200, text="not json, not xml <"), False, id="unparseable_200"),
]


@pytest.mark.asyncio
@pytest.mark.parametrize("provider_name", list(PROVIDERS))
@pytest.mark.parametrize(("failure", "transient"), FAILURES)
async def test_provider_errors_are_transient(
    provider_name: str, failure: httpx.Response | Exception, transient: bool
) -> None:
    url, factory = PROVIDERS[provider_name]
    async with httpx.AsyncClient() as http:
        with respx.mock(assert_all_called=True) as router:
            route = router.get(url)
            if isinstance(failure, Exception):
                route.mock(side_effect=failure)
            else:
                route.mock(return_value=failure)
            with pytest.raises(SearchError) as caught:
                await factory(http).search("q", 3)
    assert caught.value.transient is transient
    assert caught.value.provider == provider_name


class CrashingProvider:
    name = "crashy"

    async def search(self, query: str, limit: int) -> list[SearchHit]:
        raise RuntimeError("bug")


@pytest.mark.asyncio
async def test_search_all_isolates_failures_and_dedupes() -> None:
    searx_results = [
        {"url": "https://arxiv.org/abs/2401.01234v2#S2", "title": "web copy of the preprint"},
        {"url": "https://Example.org/Page", "title": "first"},
        {"url": "https://example.org/page#comments", "title": "same page, other anchor"},
        {"url": "https://example.org/other", "title": "other"},
    ]
    async with httpx.AsyncClient() as http:
        providers: list[SearchProvider] = [
            SearxngSearch(SEARXNG, http),
            OpenAlexSearch(http),
            CrashingProvider(),
            arxiv(http),
        ]
        with respx.mock(assert_all_called=True) as router:
            router.get(f"{SEARXNG}/search").respond(200, json={"results": searx_results})
            router.get(OPENALEX_URL).respond(503)
            router.get(ARXIV_URL).respond(200, text=ARXIV_FEED)
            hits, failures = await search_all(providers, "graph attention", 10)

    assert [(h.provider, h.url) for h in hits] == [
        ("searxng", "https://arxiv.org/abs/2401.01234v2#S2"),
        ("searxng", "https://Example.org/Page"),
        ("searxng", "https://example.org/other"),
        ("arxiv", "https://arxiv.org/abs/2312.09876v1"),
    ]
    assert failures == [("openalex", "http_503"), ("crashy", "unexpected_error:RuntimeError")]


@pytest.mark.asyncio
async def test_build_providers() -> None:
    async with httpx.AsyncClient() as http:
        providers = build_providers(
            [" SearXNG", "arxiv", "", "openalex", "arxiv"],
            http,
            searxng_url=SEARXNG,
            openalex_api_key=OPENALEX_KEY,
        )
        assert [p.name for p in providers] == ["searxng", "arxiv", "openalex"]
        assert [type(p) for p in providers] == [SearxngSearch, ArxivSearch, OpenAlexSearch]
        assert build_providers([], http, searxng_url="") == []
        with pytest.raises(ValueError, match="scopus"):
            build_providers(["arxiv", "scopus"], http, searxng_url=SEARXNG)
        with pytest.raises(ValueError, match="searxng_url"):
            build_providers(["searxng"], http, searxng_url=" ")


@pytest.mark.asyncio
async def test_semantic_scholar_parses_and_sends_key_header() -> None:
    long_abstract = " ".join(f"word{i:03d}" for i in range(300))  # ~2,400 characters
    papers = [
        s2_paper(),
        s2_paper(  # no PDF (the API sends url ""), abstract withheld: S2 page and the TLDR
            paperId="0a1b2c3d4e5f60718293a4b5c6d7e8f901234567",  # pragma: allowlist secret
            url="https://www.semanticscholar.org/paper/0a1b2c3d4e5f60718293a4b5c6d7e8f901234567",
            openAccessPdf={"url": "", "status": None, "license": None, "disclaimer": "..."},
            abstract=None,
            publicationDate=None,
            year=2017,
            externalIds={"ArXiv": "1706.03762", "CorpusId": 13756489},
        ),
        s2_paper(  # no url at all: the page is built from paperId; long abstract truncated
            paperId="ffeeddccbbaa99887766554433221100ffeeddcc",  # pragma: allowlist secret
            url=None,
            openAccessPdf=None,
            abstract=long_abstract,
            tldr=None,
            publicationDate="not a date",
            year=None,
            externalIds=None,
            citationCount=None,
        ),
        s2_paper(paperId=None, url=None, openAccessPdf=None),  # nothing to link to: skipped
        s2_paper(openAccessPdf={"url": "javascript:alert(1)"}, url="ftp://x", paperId="../x"),
        "not a paper",
    ]
    async with httpx.AsyncClient() as http:
        with respx.mock(assert_all_called=True) as router:
            route = router.get(S2_URL).respond(
                200, json={"total": 4182, "offset": 0, "next": 6, "data": papers}
            )
            keyed = semantic_scholar(http, S2_KEY)
            hits = await keyed.search("self-supervised  graph learning", 6)
            keyed_request = route.calls.last.request
            await semantic_scholar(http, "").search("gnn", 200)
            keyless_request = route.calls.last.request
            route.respond(200, json={"total": 0, "offset": 0})  # no matches: no "data" key
            assert await semantic_scholar(http).search("zzzz qqqq", 5) == []

    assert keyed_request.headers["x-api-key"] == S2_KEY
    assert S2_KEY not in str(keyed_request.url)  # header, never the query string
    assert S2_KEY not in repr(keyed)
    params = keyed_request.url.params
    assert params["query"] == "self supervised graph learning"  # hyphenated terms match nothing
    assert params["limit"] == "6"
    assert params["fields"] == (
        "paperId,url,title,abstract,tldr,year,publicationDate,externalIds,citationCount,"
        "openAccessPdf"
    )
    assert "x-api-key" not in keyless_request.headers
    assert keyless_request.url.params["limit"] == "100"  # the API's maximum page

    snippet = hits[2].snippet
    assert 550 <= len(snippet) <= 601
    assert snippet.startswith("word000 word001 ")
    assert snippet.endswith("…")
    assert hits == [
        SearchHit(
            url="https://repository.example.edu/gnn.pdf",
            title="The Graph Neural Network Model",
            snippet="Many underlying relationships among data can be represented as graphs.",
            source_type="academic",
            provider="semantic_scholar",
            published_at="2009-01-01",
            doi="10.1109/TNN.2008.2005605",
            citation_count=6120,
        ),
        SearchHit(
            url="https://www.semanticscholar.org/paper/0a1b2c3d4e5f60718293a4b5c6d7e8f901234567",
            title="The Graph Neural Network Model",
            snippet="A neural model that works on graphs.",
            source_type="academic",
            provider="semantic_scholar",
            published_at="2017",  # year only: no month or day is invented
            doi=None,
            citation_count=6120,
        ),
        SearchHit(
            url="https://www.semanticscholar.org/paper/ffeeddccbbaa99887766554433221100ffeeddcc",
            title="The Graph Neural Network Model",
            snippet=snippet,
            source_type="academic",
            provider="semantic_scholar",
        ),
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "failure",
    [
        httpx.Response(403, json={"message": f"Forbidden for key {S2_KEY}"}),
        httpx.Response(429, json={"message": "Too Many Requests.", "code": "429"}),
        httpx.Response(500, text=f"upstream failed for x-api-key: {S2_KEY}"),
        httpx.ReadTimeout("timed out"),
    ],
    ids=["403_echoes_key", "429", "500_echoes_key", "read_timeout"],
)
async def test_semantic_scholar_key_not_in_errors(
    failure: httpx.Response | Exception, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    async with httpx.AsyncClient() as http:
        provider = semantic_scholar(http, S2_KEY)
        with respx.mock(assert_all_called=True) as router:
            route = router.get(S2_URL)
            if isinstance(failure, Exception):
                route.mock(side_effect=failure)
            else:
                route.mock(return_value=failure)
            with pytest.raises(SearchError) as caught:
                await provider.search("gnn", 5)
            _hits, failures = await search_all([provider], "gnn", 5)

    error = caught.value
    rendered = "".join(traceback.format_exception(error))
    for text in (str(error), repr(error), error.reason, rendered, caplog.text, repr(provider)):
        assert S2_KEY not in text
    assert error.__cause__ is None
    assert S2_KEY not in json.dumps(failures)


@pytest.mark.asyncio
async def test_semantic_scholar_unauthenticated_rate_spacing() -> None:
    clock = FakeClock()
    started: list[float] = []
    in_flight = 0

    async def respond(request: httpx.Request) -> httpx.Response:
        nonlocal in_flight
        in_flight += 1
        assert in_flight == 1, "requests are serialised"
        assert "x-api-key" not in request.headers
        started.append(clock.now)
        await clock.sleep(0.25)  # the request itself takes a quarter second
        in_flight -= 1
        return httpx.Response(200, json={"total": 1, "offset": 0, "data": [s2_paper()]})

    async with httpx.AsyncClient() as http:
        search = SemanticScholarSearch(http, clock=clock, sleep=clock.sleep)
        with respx.mock(assert_all_called=True) as router:
            router.get(S2_URL).mock(side_effect=respond)
            await asyncio.gather(*(search.search(q, 1) for q in ("a", "b", "c", "d")))

    assert len(started) == 4
    assert all(later - earlier >= 1.0 for earlier, later in itertools.pairwise(started))
    # The first call never waits; the next ones wait out the rest of the second.
    assert [s for s in clock.sleeps if s != 0.25] == [pytest.approx(0.75)] * 3


@pytest.mark.asyncio
async def test_crossref_parses_and_strips_jats() -> None:
    long_abstract = "<jats:p>" + " ".join(f"word{i:03d}" for i in range(300)) + "</jats:p>"
    works = [
        crossref_work(
            title=["", "Splitting <i>H</i><sub>2</sub>O &amp; CO<sub>2</sub> at Scale"],
            abstract=(
                '<jats:title content-type="abstract">Abstract</jats:title>'
                "<jats:sec><jats:title>Background</jats:title><jats:p>We split "
                "H<jats:sub>2</jats:sub>O <jats:italic>in vivo</jats:italic>, with x &lt; y."
                "</jats:p></jats:sec><jats:p>Second paragraph.&amp;nbsp;</jats:p>"
            ),
        ),
        crossref_work(  # a figure registered under its own DOI: part of an article, skipped
            DOI="10.7717/peerj-cs.3366/fig-3",
            title=["Figure 3: Graph neural network."],
            URL="https://doi.org/10.7717/peerj-cs.3366/fig-3",
            issued={"date-parts": [[None]]},
            type="component",
        ),
        crossref_work(  # no abstract, year-and-month precision, no URL: the DOI link
            DOI="10.1007/978-3-031-84300-6_13",
            title=["Is Attention All You Need?"],
            URL=None,
            issued={"date-parts": [[2025, 6]]},
            type="book-chapter",
            **{"is-referenced-by-count": 58},
        ),
        crossref_work(  # undated, long abstract, no count
            DOI="10.5555/undated",
            URL="https://doi.org/10.5555/undated",
            title="not a list",
            issued={"date-parts": [[None]]},
            abstract=long_abstract,
            type="journal-article",
            **{"is-referenced-by-count": None},
        ),
        crossref_work(DOI=None, URL=None),  # nothing to link to: skipped
        crossref_work(DOI="not-a-doi", URL="javascript:alert(1)"),  # no usable link: skipped
        "not a work",
    ]
    async with httpx.AsyncClient() as http:
        with respx.mock(assert_all_called=True) as router:
            route = router.get(CROSSREF_URL).respond(200, json=crossref_payload(*works))
            hits = await crossref(http, MAILTO).search("water splitting", 7)
            polite = route.calls.last.request
            await crossref(http).search("water splitting", 500)
            public = route.calls.last.request

    params = polite.url.params
    assert (params["query"], params["rows"]) == ("water splitting", "7")
    assert params["select"] == "DOI,title,URL,issued,abstract,is-referenced-by-count,type"
    assert polite.headers["User-Agent"] == f"ResearchOS/0.1 (mailto:{MAILTO})"  # polite pool
    assert "mailto" not in polite.url.params
    assert MAILTO_MARK not in str(polite.url)
    assert public.headers["User-Agent"] == "ResearchOS/0.1"
    assert "mailto" not in str(public.url)
    assert public.url.params["rows"] == "100"

    assert [h.url for h in hits] == [
        "https://doi.org/10.2139/ssrn.4993784",
        "https://doi.org/10.1007/978-3-031-84300-6_13",
        "https://doi.org/10.5555/undated",
    ]
    assert hits[0] == SearchHit(
        url="https://doi.org/10.2139/ssrn.4993784",
        title="Splitting H2O & CO2 at Scale",
        snippet="Background We split H2O in vivo, with x < y. Second paragraph.",
        source_type="academic",
        provider="crossref",
        published_at="2024-03-07",
        doi="10.2139/ssrn.4993784",
        citation_count=4,
    )
    assert (hits[1].title, hits[1].snippet, hits[1].published_at, hits[1].citation_count) == (
        "Is Attention All You Need?",
        "We value tokens.",
        "2025-06",
        58,
    )
    assert (hits[2].title, hits[2].published_at, hits[2].citation_count) == (
        "not a list",
        None,
        None,
    )
    assert 550 <= len(hits[2].snippet) <= 601
    assert hits[2].snippet.endswith("…")
    assert all(h.source_type == "academic" and h.provider == "crossref" for h in hits)

    assert strip_jats(None) == ""
    assert strip_jats("<jats:p>Summary statistics matter.</jats:p>") == "Summary statistics matter."
    assert date_parts({"date-parts": [[2021]]}) == "2021"
    assert date_parts({"date-parts": [[2021, 2, 30]]}) is None  # no such day
    assert date_parts({"date-parts": [[2021, 13]]}) is None
    assert date_parts({"date-parts": [[True]]}) is None
    assert date_parts({"date-parts": []}) is None
    assert date_parts(None) is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "failure",
    [
        httpx.Response(
            400,
            json={
                "status": "failed",
                "message-type": "validation-failure",
                "message": [{"type": "mailto", "value": MAILTO, "message": "bad mailto"}],
            },
        ),
        httpx.Response(429, text=f"slow down, {MAILTO}"),
        httpx.Response(500, text=f"upstream failed for {MAILTO}"),
        httpx.Response(200, text=f"<html>{MAILTO}"),
        httpx.ReadTimeout("timed out"),
        httpx.ConnectError("connection refused"),
    ],
    ids=["400_echoes", "429_echoes", "500_echoes", "unparseable_echoes", "timeout", "connect"],
)
async def test_crossref_mailto_not_in_errors(
    failure: httpx.Response | Exception, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    async with httpx.AsyncClient() as http:
        provider = crossref(http, MAILTO)
        with respx.mock(assert_all_called=True) as router:
            route = router.get(CROSSREF_URL)
            if isinstance(failure, Exception):
                route.mock(side_effect=failure)
            else:
                route.mock(return_value=failure)
            with pytest.raises(SearchError) as caught:
                await provider.search("gnn", 5)
            _hits, failures = await search_all([provider], "gnn", 5)
        with pytest.raises(ValueError, match="not a valid email") as invalid:
            CrossrefSearch(http, "me@example.org)\r\nX-Evil: 1")

    error = caught.value
    rendered = "".join(traceback.format_exception(error))
    for text in (str(error), repr(error), error.reason, rendered, caplog.text, repr(provider)):
        assert MAILTO_MARK not in text
    assert error.__cause__ is None
    assert MAILTO_MARK not in json.dumps(failures)
    if isinstance(failure, httpx.Response):
        assert "api.crossref.org/works" in caplog.text  # httpx's request line was logged
    assert "X-Evil" not in str(invalid.value)  # a malformed address is never echoed either


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("mailto", "interval"),
    [(None, 1.0), (MAILTO, 1 / 3)],
    ids=["public_1_per_s", "polite_3_per_s"],  # the polite pool needs a contact address
)
async def test_crossref_spacing_follows_pool(mailto: str | None, interval: float) -> None:
    clock = FakeClock()
    started: list[float] = []

    async def respond(request: httpx.Request) -> httpx.Response:
        started.append(clock.now)
        return httpx.Response(200, json=crossref_payload(crossref_work()))

    async with httpx.AsyncClient() as http:
        search = CrossrefSearch(http, mailto, clock=clock, sleep=clock.sleep)
        with respx.mock(assert_all_called=True) as router:
            router.get(CROSSREF_URL).mock(side_effect=respond)
            await asyncio.gather(*(search.search(q, 1) for q in ("a", "b", "c")))

    gaps = [later - earlier for earlier, later in itertools.pairwise(started)]
    assert gaps == [pytest.approx(interval)] * 2


@pytest.mark.asyncio
@pytest.mark.parametrize("provider_name", list(NEW_PROVIDERS))
@pytest.mark.parametrize(
    ("failure", "transient"),
    [
        *FAILURES,
        pytest.param(httpx.Response(401), False, id="401"),
        pytest.param(httpx.Response(200, json=[1, 2]), False, id="json_list"),
        pytest.param(
            httpx.Response(200, json={"message": "Internal error", "status": "failed"}),
            False,
            id="error_object_200",
        ),
        pytest.param(
            httpx.Response(200, text='{"data": [' + " " * (5 * 1024 * 1024) + "]}"),
            False,
            id="over_5mb",
        ),
    ],
)
async def test_new_providers_errors_transient_classification(
    provider_name: str, failure: httpx.Response | Exception, transient: bool
) -> None:
    url, factory = NEW_PROVIDERS[provider_name]
    async with httpx.AsyncClient() as http:
        with respx.mock(assert_all_called=True) as router:
            route = router.get(url)
            if isinstance(failure, Exception):
                route.mock(side_effect=failure)
            else:
                route.mock(return_value=failure)
            with pytest.raises(SearchError) as caught:
                await factory(http).search("q", 3)
    assert caught.value.transient is transient
    assert caught.value.provider == provider_name
    assert caught.value.__cause__ is None


@pytest.mark.asyncio
async def test_build_providers_knows_all_five() -> None:
    async with httpx.AsyncClient() as http:
        providers = build_providers(
            ["searxng", "arxiv", "openalex", "Semantic_Scholar ", " crossref", "crossref"],
            http,
            searxng_url=SEARXNG,
            openalex_api_key=OPENALEX_KEY,
            mailto=MAILTO,
            semantic_scholar_api_key=S2_KEY,
        )
        assert [p.name for p in providers] == list(PROVIDER_NAMES)
        assert PROVIDER_NAMES == ("searxng", "arxiv", "openalex", "semantic_scholar", "crossref")
        assert [type(p) for p in providers] == [
            SearxngSearch,
            ArxivSearch,
            OpenAlexSearch,
            SemanticScholarSearch,
            CrossrefSearch,
        ]
        for provider in providers:
            assert S2_KEY not in repr(provider)
            assert MAILTO_MARK not in repr(provider)

        with respx.mock(assert_all_called=True) as router:
            s2_route = router.get(S2_URL).respond(200, json={"total": 0, "offset": 0, "data": []})
            cr_route = router.get(CROSSREF_URL).respond(200, json=crossref_payload())
            await providers[3].search("q", 1)
            await providers[4].search("q", 1)
        assert s2_route.calls.last.request.headers["x-api-key"] == S2_KEY
        assert MAILTO in cr_route.calls.last.request.headers["User-Agent"]

        keyless = build_providers(["semantic_scholar", "crossref"], http, searxng_url="")
        assert [repr(p) for p in keyless] == [
            "SemanticScholarSearch(api_key=unset)",
            "CrossrefSearch(mailto=unset)",
        ]
        with pytest.raises(ValueError, match="mailto"):
            build_providers(["crossref"], http, searxng_url="", mailto="not an address")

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
    ArxivSearch,
    OpenAlexSearch,
    SearchError,
    SearchHit,
    SearchProvider,
    SearxngSearch,
    build_providers,
    search_all,
)
from app.tools.search.arxiv import API_URL as ARXIV_URL
from app.tools.search.openalex import API_URL as OPENALEX_URL
from app.tools.search.openalex import rebuild_abstract

SEARXNG = "http://searxng:8080"
OPENALEX_KEY = "oa-test-key-7f3c9e"  # pragma: allowlist secret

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
async def test_arxiv_parses_atom() -> None:
    async with httpx.AsyncClient() as http:
        with respx.mock(assert_all_called=True) as router:
            route = router.get(ARXIV_URL).respond(
                200, text=ARXIV_FEED, headers={"content-type": "application/atom+xml"}
            )
            hits = await arxiv(http).search("graph  attention", 5)

    params = route.calls.last.request.url.params
    assert params["search_query"] == "all:graph attention"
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


PROVIDERS: dict[str, tuple[str, Callable[[httpx.AsyncClient], SearchProvider]]] = {
    "searxng": (f"{SEARXNG}/search", lambda http: SearxngSearch(SEARXNG, http)),
    "arxiv": (ARXIV_URL, arxiv),
    "openalex": (OPENALEX_URL, lambda http: OpenAlexSearch(http, api_key=OPENALEX_KEY)),
}


@pytest.mark.asyncio
@pytest.mark.parametrize("provider_name", list(PROVIDERS))
@pytest.mark.parametrize(
    ("failure", "transient"),
    [
        (httpx.Response(429), True),
        (httpx.Response(503), True),
        (httpx.Response(500), True),
        (httpx.ConnectTimeout("connect timed out"), True),
        (httpx.ReadTimeout("read timed out"), True),
        (httpx.ConnectError("refused"), True),
        (httpx.Response(400), False),
        (httpx.Response(403), False),
        (httpx.Response(404), False),
        (httpx.Response(200, text="not json, not xml <"), False),
    ],
    ids=[
        "429",
        "503",
        "500",
        "connect_timeout",
        "read_timeout",
        "connect_error",
        "400",
        "403",
        "404",
        "unparseable_200",
    ],
)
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
        with pytest.raises(ValueError, match="semantic_scholar"):
            build_providers(["arxiv", "semantic_scholar"], http, searxng_url=SEARXNG)
        with pytest.raises(ValueError, match="searxng_url"):
            build_providers(["searxng"], http, searxng_url=" ")

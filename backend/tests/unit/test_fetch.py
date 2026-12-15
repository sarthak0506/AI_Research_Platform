import asyncio
import contextlib
import gzip
import hashlib
import shutil
import ssl
import subprocess
import tracemalloc
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx
import pytest
import respx
from app.tools import fetch as fetch_module
from app.tools.fetch import (
    FetchConfig,
    FetchRefused,
    SafeFetcher,
    cache_key,
    decode_cached,
    encode_cached,
)
from app.tools.url_policy import UrlPolicy

PUBLIC_IP = "93.184.216.34"
OTHER_PUBLIC_IP = "93.184.216.35"
HTML = b"<html><body><p>hello</p></body></html>"
HTML_HEADERS = {"content-type": "text/html; charset=utf-8"}


class FakeResolver:
    def __init__(self, table: dict[str, list[str]]) -> None:
        self.table = table
        self.calls: list[str] = []

    async def __call__(self, host: str) -> list[str]:
        self.calls.append(host)
        return self.table[host]  # KeyError plays NXDOMAIN


class FakeClock:
    def __init__(self, *, advance: bool = True) -> None:
        self.now = 1000.0
        self.advance = advance
        self.sleeps: list[float] = []

    def __call__(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        if self.advance:
            self.now += seconds


class FakeCache:
    def __init__(self) -> None:
        self.store: dict[str, Any] = {}
        self.sets: list[tuple[str, int | None]] = []

    async def get(self, key: str) -> Any:
        return self.store.get(key)

    async def set(self, key: str, value: Any, ex: int | None = None) -> None:
        self.store[key] = value
        self.sets.append((key, ex))


def make_fetcher(
    table: dict[str, list[str]] | None = None,
    *,
    cache: Any = None,
    clock: FakeClock | None = None,
    **overrides: Any,
) -> tuple[SafeFetcher, FakeResolver]:
    settings: dict[str, Any] = {"respect_robots": False, "per_domain_delay_s": 0.0} | overrides
    resolver = FakeResolver(table if table is not None else {"example.com": [PUBLIC_IP]})
    clock = clock or FakeClock()
    fetcher = SafeFetcher(
        FetchConfig(**settings), cache=cache, resolver=resolver, clock=clock, sleep=clock.sleep
    )
    return fetcher, resolver


async def refused(fetcher: SafeFetcher, url: str) -> FetchRefused:
    with pytest.raises(FetchRefused) as info:
        await fetcher.fetch(url)
    return info.value


# --- connection pinning -----------------------------------------------------------------------


@pytest.mark.asyncio
@respx.mock
async def test_dns_rebinding_uses_pinned_ip() -> None:
    answers = iter([[PUBLIC_IP], ["127.0.0.1"]])  # a rebinding DNS server: public, then loopback
    lookups: list[str] = []

    async def rebinding_resolver(host: str) -> list[str]:
        lookups.append(host)
        return next(answers)

    route = respx.get(f"https://{PUBLIC_IP}/page").respond(200, headers=HTML_HEADERS, content=HTML)
    fetcher = SafeFetcher(
        FetchConfig(respect_robots=False, per_domain_delay_s=0), resolver=rebinding_resolver
    )

    result = await fetcher.fetch("https://example.com/page")

    assert (result.status, result.body, result.final_url) == (200, HTML, "https://example.com/page")
    assert lookups == ["example.com"]  # resolved once; nothing left for a rebinding answer
    request = route.calls.last.request
    assert request.url.host == PUBLIC_IP  # connected to the vetted address
    assert request.headers["host"] == "example.com"
    assert request.extensions["sni_hostname"] == "example.com"  # TLS verifies the hostname


@pytest.mark.asyncio
@respx.mock
async def test_plain_http_pins_ip_without_sni() -> None:
    route = respx.get(f"http://{PUBLIC_IP}/").respond(200, headers=HTML_HEADERS, content=HTML)
    fetcher, _ = make_fetcher()
    await fetcher.fetch("http://example.com")
    request = route.calls.last.request
    assert request.headers["host"] == "example.com"
    assert "sni_hostname" not in request.extensions


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "addresses",
    [
        [PUBLIC_IP, "10.0.0.7"],  # ANY non-public answer refuses
        ["127.0.0.1"],
        ["::1"],
        ["169.254.169.254"],
        ["::ffff:10.0.0.1"],
        ["100.64.1.1"],
    ],
)
@respx.mock
async def test_hostname_resolving_to_private_refused(addresses: list[str]) -> None:
    fetcher, resolver = make_fetcher({"example.com": addresses})
    error = await refused(fetcher, "https://example.com/")
    assert error.reason == "private_address"
    assert resolver.calls == ["example.com"]
    assert respx.calls.call_count == 0


@pytest.mark.asyncio
@respx.mock
async def test_dns_failure_refused() -> None:
    fetcher, _ = make_fetcher({"example.com": []})
    assert (await refused(fetcher, "https://example.com/")).reason == "dns"
    assert (await refused(fetcher, "https://nxdomain.example/")).reason == "dns"


@pytest.mark.asyncio
@respx.mock
async def test_static_policy_checked_before_dns() -> None:
    fetcher, resolver = make_fetcher()
    assert (await refused(fetcher, "http://example.com:8080/")).reason == "port"
    assert (await refused(fetcher, "file:///etc/passwd")).reason == "scheme"
    assert (await refused(fetcher, "http://169.254.169.254/latest/")).reason == "private_address"
    assert resolver.calls == []


@pytest.mark.asyncio
@respx.mock
async def test_connect_failure_falls_back_to_next_vetted_address() -> None:
    respx.get(f"https://{PUBLIC_IP}/").mock(side_effect=httpx.ConnectError("refused"))
    route = respx.get(f"https://{OTHER_PUBLIC_IP}/").respond(
        200, headers=HTML_HEADERS, content=HTML
    )
    fetcher, _ = make_fetcher({"example.com": [PUBLIC_IP, OTHER_PUBLIC_IP]})
    assert (await fetcher.fetch("https://example.com/")).body == HTML
    assert route.call_count == 1


# --- redirects --------------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "location",
    [
        "http://internal.example.com/admin",  # resolves to 10.1.2.3
        "http://127.0.0.1/",
        "http://169.254.169.254/latest/meta-data/",
        "http://[::ffff:127.0.0.1]/",
        "http://localhost/",
    ],
)
@respx.mock
async def test_redirect_to_private_refused(location: str) -> None:
    respx.get(f"https://{PUBLIC_IP}/start").respond(302, headers={"location": location})
    fetcher, _ = make_fetcher({"example.com": [PUBLIC_IP], "internal.example.com": ["10.1.2.3"]})
    error = await refused(fetcher, "https://example.com/start")
    assert error.reason in {"private_address", "internal_host"}
    assert respx.calls.call_count == 1  # nothing was sent to the internal target


@pytest.mark.asyncio
@respx.mock
async def test_redirect_to_disallowed_port_refused() -> None:
    respx.get(f"https://{PUBLIC_IP}/start").respond(
        301, headers={"location": "https://example.com:6379/"}
    )
    fetcher, _ = make_fetcher()
    assert (await refused(fetcher, "https://example.com/start")).reason == "port"


def _redirect_chain(hops: int) -> None:
    for n in range(hops):
        respx.get(f"https://{PUBLIC_IP}/r{n}").respond(302, headers={"location": f"/r{n + 1}"})


@pytest.mark.asyncio
@respx.mock
async def test_three_redirects_followed() -> None:
    _redirect_chain(3)
    respx.get(f"https://{PUBLIC_IP}/r3").respond(200, headers=HTML_HEADERS, content=HTML)
    fetcher, resolver = make_fetcher()
    result = await fetcher.fetch("https://example.com/r0")
    assert result.url == "https://example.com/r0"
    assert result.final_url == "https://example.com/r3"
    assert len(resolver.calls) == 4  # every hop is resolved and vetted again


@pytest.mark.asyncio
@respx.mock
async def test_fourth_redirect_refused() -> None:
    _redirect_chain(4)
    final = respx.get(f"https://{PUBLIC_IP}/r4").respond(200, headers=HTML_HEADERS, content=HTML)
    fetcher, _ = make_fetcher()
    error = await refused(fetcher, "https://example.com/r0")
    assert error.reason == "too_many_redirects"
    assert not final.called


@pytest.mark.asyncio
@respx.mock
async def test_no_cookie_header_sent() -> None:
    login = respx.get(f"https://{PUBLIC_IP}/login").respond(
        302,
        headers=[
            ("location", "/home"),
            ("set-cookie", "session=abc123; Path=/"),
            ("set-cookie", "tracker=xyz; Domain=example.com; Path=/"),
        ],
    )
    home = respx.get(f"https://{PUBLIC_IP}/home").respond(
        200, headers={**HTML_HEADERS, "set-cookie": "late=1; Path=/"}, content=HTML
    )
    fetcher, _ = make_fetcher()
    await fetcher.fetch("https://example.com/login")
    await fetcher.fetch("https://example.com/home")
    requests = [call.request for call in [*login.calls, *home.calls]]
    assert len(requests) == 3
    for request in requests:
        assert "cookie" not in request.headers
        assert "authorization" not in request.headers
        assert "referer" not in request.headers


# --- body, content type, status -------------------------------------------------------------


@pytest.mark.asyncio
@respx.mock
async def test_body_over_limit_truncated_html() -> None:
    respx.get(f"https://{PUBLIC_IP}/big").respond(200, headers=HTML_HEADERS, content=b"a" * 5000)
    fetcher, _ = make_fetcher(max_bytes=1000)
    result = await fetcher.fetch("https://example.com/big")
    assert result.truncated
    assert result.body == b"a" * 1000


@pytest.mark.asyncio
@respx.mock
async def test_body_at_limit_not_truncated() -> None:
    respx.get(f"https://{PUBLIC_IP}/exact").respond(
        200, headers={"content-type": "text/plain"}, content=b"a" * 1000
    )
    fetcher, _ = make_fetcher(max_bytes=1000)
    result = await fetcher.fetch("https://example.com/exact")
    assert (len(result.body), result.truncated) == (1000, False)


@pytest.mark.asyncio
async def test_gzip_bomb_is_bounded(allow_loopback: None) -> None:
    """Real socket, no respx: respx pre-reads mocked bodies with httpx's unbounded decoder."""
    bomb = gzip.compress(b"\0" * 20_000_000)  # 20 MB of zeros in ~20 kB
    head = (
        b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nContent-Encoding: gzip\r\n"
        b"Content-Length: %d\r\nConnection: close\r\n\r\n" % len(bomb)
    )
    async with serve(head + bomb) as (port, _):
        fetcher, _ = make_fetcher(
            {"bomb.test": [LOOPBACK]}, max_bytes=1000, policy=UrlPolicy(allowed_ports=(port,))
        )
        tracemalloc.start()
        try:
            result = await fetcher.fetch(f"http://bomb.test:{port}/")
            _, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
    assert result.truncated
    assert result.body == b"\0" * 1000
    assert peak < 2_000_000  # the 20 MB never materialise


@pytest.mark.asyncio
@respx.mock
async def test_gzip_body_decoded() -> None:
    respx.get(f"https://{PUBLIC_IP}/gz").respond(
        200, headers={**HTML_HEADERS, "content-encoding": "gzip"}, content=gzip.compress(HTML)
    )
    fetcher, _ = make_fetcher()
    assert (await fetcher.fetch("https://example.com/gz")).body == HTML


@pytest.mark.asyncio
@respx.mock
async def test_unknown_content_encoding_refused() -> None:
    respx.get(f"https://{PUBLIC_IP}/br").respond(
        200, headers={**HTML_HEADERS, "content-encoding": "br"}, content=b"\x00\x01"
    )
    fetcher, _ = make_fetcher()
    assert (await refused(fetcher, "https://example.com/br")).reason == "content_encoding"


async def _stream(total: int) -> AsyncIterator[bytes]:
    for _ in range(total // 1000):
        yield b"%PDF" + b"x" * 996


@pytest.mark.asyncio
@respx.mock
async def test_pdf_over_limit_refused() -> None:
    pdf_headers = {"content-type": "application/pdf"}
    respx.get(f"https://{PUBLIC_IP}/declared.pdf").respond(
        200, headers=pdf_headers, content=b"%PDF" + b"x" * 5000
    )
    respx.get(f"https://{PUBLIC_IP}/streamed.pdf").mock(
        return_value=httpx.Response(200, headers=pdf_headers, content=_stream(5000))
    )
    fetcher, _ = make_fetcher(max_bytes=1000)
    assert (await refused(fetcher, "https://example.com/declared.pdf")).reason == "too_large"
    assert (await refused(fetcher, "https://example.com/streamed.pdf")).reason == "too_large"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "headers",
    [
        {"content-type": "application/octet-stream"},
        {"content-type": "image/svg+xml"},
        {"content-type": "application/javascript"},
        {},
    ],
)
@respx.mock
async def test_octet_stream_refused(headers: dict[str, str]) -> None:
    respx.get(f"https://{PUBLIC_IP}/file").respond(200, headers=headers, content=b"\x7fELF")
    fetcher, _ = make_fetcher()
    assert (await refused(fetcher, "https://example.com/file")).reason == "content_type"


@pytest.mark.asyncio
@respx.mock
async def test_content_type_parameters_kept() -> None:
    respx.get(f"https://{PUBLIC_IP}/").respond(
        200, headers={"content-type": "Text/HTML; charset=ISO-8859-1"}, content=HTML
    )
    fetcher, _ = make_fetcher()
    result = await fetcher.fetch("https://example.com/")
    assert result.content_type == "Text/HTML; charset=ISO-8859-1"
    assert result.media_type == "text/html"


@pytest.mark.asyncio
@respx.mock
async def test_http_error_carries_status() -> None:
    respx.get(f"https://{PUBLIC_IP}/missing").respond(404, headers=HTML_HEADERS, content=HTML)
    fetcher, _ = make_fetcher()
    error = await refused(fetcher, "https://example.com/missing")
    assert (error.reason, error.status) == ("http_error", 404)


# --- politeness -------------------------------------------------------------------------------


@pytest.mark.asyncio
@respx.mock
async def test_robots_disallow_skips() -> None:
    robots = respx.get(f"https://{PUBLIC_IP}/robots.txt").respond(
        200,
        headers={"content-type": "text/plain"},
        content=b"User-agent: *\nDisallow: /private\n",
    )
    private = respx.get(f"https://{PUBLIC_IP}/private/page").respond(
        200, headers=HTML_HEADERS, content=HTML
    )
    public = respx.get(f"https://{PUBLIC_IP}/public").respond(
        200, headers=HTML_HEADERS, content=HTML
    )
    fetcher, _ = make_fetcher(respect_robots=True)

    assert (await refused(fetcher, "https://example.com/private/page")).reason == "robots"
    assert (await fetcher.fetch("https://example.com/public")).body == HTML
    assert not private.called
    assert public.call_count == 1
    assert robots.call_count == 1  # cached per origin
    assert robots.calls.last.request.headers["host"] == "example.com"  # same pinned path


@pytest.mark.asyncio
@respx.mock
async def test_missing_robots_allows() -> None:
    respx.get(f"https://{PUBLIC_IP}/robots.txt").respond(404)
    page = respx.get(f"https://{PUBLIC_IP}/page").respond(200, headers=HTML_HEADERS, content=HTML)
    fetcher, _ = make_fetcher(respect_robots=True)
    await fetcher.fetch("https://example.com/page")
    assert page.called


@pytest.mark.asyncio
@respx.mock
async def test_per_domain_delay() -> None:
    respx.get(url__regex=rf"https://{PUBLIC_IP}/\d").respond(
        200, headers=HTML_HEADERS, content=HTML
    )
    respx.get(f"https://{OTHER_PUBLIC_IP}/1").respond(200, headers=HTML_HEADERS, content=HTML)
    clock = FakeClock()
    fetcher, _ = make_fetcher(
        {"example.com": [PUBLIC_IP], "other.example": [OTHER_PUBLIC_IP]},
        clock=clock,
        per_domain_delay_s=1.0,
    )
    await fetcher.fetch("https://example.com/1")
    await fetcher.fetch("https://other.example/1")  # another domain does not wait
    await fetcher.fetch("https://example.com/2")
    assert clock.sleeps == [pytest.approx(1.0)]
    clock.now += 5  # the delay has long passed
    await fetcher.fetch("https://example.com/3")
    assert clock.sleeps == [pytest.approx(1.0)]

    concurrent = FakeClock(advance=False)
    fetcher, _ = make_fetcher(clock=concurrent, per_domain_delay_s=1.0)
    await asyncio.gather(*(fetcher.fetch(f"https://example.com/{n}") for n in range(3)))
    assert sorted(concurrent.sleeps) == [pytest.approx(1.0), pytest.approx(2.0)]


# --- cache ------------------------------------------------------------------------------------


@pytest.mark.asyncio
@respx.mock
async def test_cache_hit_skips_network_and_ttl_6h() -> None:
    route = respx.get(f"https://{PUBLIC_IP}/page").respond(200, headers=HTML_HEADERS, content=HTML)
    cache = FakeCache()
    fetcher, resolver = make_fetcher(cache=cache)

    first = await fetcher.fetch("https://example.com/page")
    second = await fetcher.fetch("https://EXAMPLE.com/page?utm_source=newsletter#top")

    assert route.call_count == 1
    assert resolver.calls == ["example.com"]
    expected_key = "tool:fetch:" + hashlib.sha256(b"https://example.com/page").hexdigest()
    assert cache.sets == [(expected_key, 6 * 3600)]
    assert isinstance(cache.store[expected_key], str)  # works with decode_responses=True
    assert second.url == "https://EXAMPLE.com/page?utm_source=newsletter#top"
    assert (second.body, second.status, second.content_type) == (
        first.body,
        first.status,
        first.content_type,
    )


@pytest.mark.asyncio
@respx.mock
async def test_cache_errors_and_garbage_fall_back_to_network() -> None:
    class BrokenCache:
        async def get(self, key: str) -> Any:
            raise ConnectionError("valkey down")

        async def set(self, key: str, value: Any, ex: int | None = None) -> None:
            raise ConnectionError("valkey down")

    route = respx.get(f"https://{PUBLIC_IP}/page").respond(200, headers=HTML_HEADERS, content=HTML)
    fetcher, _ = make_fetcher(cache=BrokenCache())
    assert (await fetcher.fetch("https://example.com/page")).body == HTML

    garbage = FakeCache()
    garbage.store[cache_key("https://example.com/page")] = '{"v": 1, "body": 3}'
    fetcher, _ = make_fetcher(cache=garbage)
    assert (await fetcher.fetch("https://example.com/page")).body == HTML
    assert route.call_count == 2


def test_cache_value_round_trips_and_is_bounded() -> None:
    result = fetch_module.FetchResult("u", "f", 200, "text/html", b"x" * 5000, False)
    encoded = encode_cached(result)
    assert decode_cached(encoded, max_bytes=5000) == result
    assert decode_cached(encoded.encode(), max_bytes=5000) == result
    assert decode_cached(encoded, max_bytes=4999) is None  # never inflates past the limit
    assert decode_cached("not json", max_bytes=5000) is None


# --- real sockets on loopback (no mocks) -------------------------------------------------------

LOOPBACK = "127.0.0.1"


@pytest.fixture
def allow_loopback(monkeypatch: pytest.MonkeyPatch) -> None:
    """Let 127.0.0.1 stand in for a public address, for tests that need a real local server."""
    real_check = fetch_module.is_public_address
    monkeypatch.setattr(
        fetch_module, "is_public_address", lambda ip: ip == LOOPBACK or real_check(ip)
    )


@contextlib.asynccontextmanager
async def serve(
    response: bytes, server_ssl: ssl.SSLContext | None = None
) -> AsyncIterator[tuple[int, list[bytes]]]:
    """A one-response-per-connection server; yields its port and the request heads it saw."""
    heads: list[bytes] = []

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            heads.append(await reader.readuntil(b"\r\n\r\n"))
            writer.write(response)
            await writer.drain()
        except (ConnectionError, asyncio.IncompleteReadError, ssl.SSLError):
            pass  # the client hung up early or the TLS handshake failed
        finally:
            writer.close()

    server = await asyncio.start_server(handle, LOOPBACK, 0, ssl=server_ssl)
    try:
        yield server.sockets[0].getsockname()[1], heads
    finally:
        server.close()
        await server.wait_closed()


# --- real TLS: SNI and certificate verification against the pinned connection --------------


def _make_certificates(directory: Path) -> None:
    """A throwaway CA and a leaf certificate for ``pinned.test`` only (no IP SAN)."""

    def openssl(*args: str) -> None:
        subprocess.run(["openssl", *args], cwd=directory, check=True, capture_output=True)

    ec_key = ["-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes"]
    ca_ext = ["-addext", "basicConstraints=critical,CA:TRUE"]
    ca_ext += ["-addext", "keyUsage=critical,keyCertSign,cRLSign"]
    openssl("req", "-x509", *ec_key, "-keyout", "ca.key", "-out", "ca.pem", "-days", "1",
            "-subj", "/CN=ResearchOS test CA", *ca_ext)  # fmt: skip
    openssl("req", *ec_key, "-keyout", "leaf.key", "-out", "leaf.csr", "-subj", "/CN=pinned.test")
    (directory / "leaf.ext").write_text(
        "subjectAltName=DNS:pinned.test\nbasicConstraints=CA:FALSE\n"
        "keyUsage=critical,digitalSignature\nextendedKeyUsage=serverAuth\n"
    )
    signing = ["-CA", "ca.pem", "-CAkey", "ca.key", "-CAcreateserial", "-days", "1"]
    openssl("x509", "-req", "-in", "leaf.csr", *signing, "-out", "leaf.pem",
            "-extfile", "leaf.ext")  # fmt: skip


@pytest.mark.asyncio
@pytest.mark.skipif(shutil.which("openssl") is None, reason="needs the openssl CLI")
async def test_tls_sni_and_certificate_checked_for_hostname_over_pinned_ip(
    tmp_path: Path, allow_loopback: None
) -> None:
    """No mocks: a TLS server on 127.0.0.1 with a certificate for pinned.test only."""
    _make_certificates(tmp_path)
    server_names: list[str | None] = []
    server_ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    server_ctx.load_cert_chain(tmp_path / "leaf.pem", tmp_path / "leaf.key")
    server_ctx.sni_callback = lambda _sock, name, _ctx: server_names.append(name)
    pong = b"HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\nContent-Length: 5\r\n\r\npong!"

    async with serve(pong, server_ctx) as (port, heads):
        resolver = FakeResolver({"pinned.test": [LOOPBACK], "wrong.test": [LOOPBACK]})
        fetcher = SafeFetcher(
            FetchConfig(
                respect_robots=False, per_domain_delay_s=0, policy=UrlPolicy(allowed_ports=(port,))
            ),
            resolver=resolver,
            ssl_context=ssl.create_default_context(cafile=str(tmp_path / "ca.pem")),
        )
        result = await fetcher.fetch(f"https://pinned.test:{port}/ping")
        # The certificate has no IP SAN: this only verifies because it was checked as pinned.test.
        assert result.body == b"pong!"
        assert server_names == ["pinned.test"]
        assert heads[0].startswith(b"GET /ping HTTP/1.1\r\n")
        assert f"\r\nHost: pinned.test:{port}\r\n".encode() in heads[0]
        assert b"cookie" not in heads[0].lower()

        error = await refused(fetcher, f"https://wrong.test:{port}/ping")
        assert error.reason == "tls"  # same IP, but the certificate does not match wrong.test
        assert server_names[-1] == "wrong.test"
        assert len(heads) == 1  # no request was sent over the unverified connection

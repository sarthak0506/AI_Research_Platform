import asyncio

import pytest
from app.tools.url_policy import (
    RobotsCache,
    UrlDecision,
    UrlPolicy,
    canonicalize_url,
    check_url,
    is_public_address,
    parse_url,
)
from hypothesis import given
from hypothesis import strategies as st


@pytest.mark.parametrize(
    ("ip", "public"),
    [
        ("10.0.0.1", False),
        ("127.0.0.1", False),
        ("169.254.169.254", False),
        ("100.64.0.1", False),
        ("224.0.0.1", False),
        ("::1", False),
        ("fe80::1", False),
        ("fc00::1", False),
        ("::ffff:127.0.0.1", False),
        ("0.0.0.0", False),  # noqa: S104 - an address under test, not a bind
        ("93.184.216.34", True),
        ("2606:2800:220:1:248:1893:25c8:1946", True),
        # beyond the plan's list
        ("192.168.1.1", False),
        ("172.16.0.1", False),
        ("255.255.255.255", False),
        ("::", False),
        ("fd00:ec2::254", False),  # AWS IPv6 metadata (ULA)
        ("::ffff:169.254.169.254", False),
        ("::ffff:10.0.0.1", False),
        ("64:ff9b::a00:1", False),  # NAT64 of 10.0.0.1
        ("2002:a00:1::", False),  # 6to4 of 10.0.0.1
        ("ff02::1", False),
        ("fe80::1%eth0", False),
        ("::ffff:93.184.216.34", True),  # v4-mapped public address
        ("64:ff9b::5db8:d822", True),  # NAT64 of 93.184.216.34
        ("example.com", False),
        ("", False),
    ],
)
def test_is_public_address(ip: str, public: bool) -> None:
    assert is_public_address(ip) is public


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "ftp://example.com/file",
        "gopher://example.com:70/_payload",
        "javascript:alert(1)",
        "data:text/html,<script>alert(1)</script>",
        "//example.com/no-scheme",
    ],
)
def test_rejects_schemes(url: str) -> None:
    assert check_url(url) == UrlDecision(False, "scheme")


def test_rejects_port_8080() -> None:
    assert check_url("http://example.com:8080/").reason == "port"
    assert check_url("https://example.com:8443/").reason == "port"
    assert check_url("https://example.com:443/").allowed
    assert check_url("http://example.com:80/").allowed


@pytest.mark.parametrize(
    "url",
    [
        "https://user:pass@example.com/",  # pragma: allowlist secret
        "https://user@example.com/",
        "https://:@example.com/",
    ],
)
def test_rejects_userinfo(url: str) -> None:
    assert check_url(url).reason == "userinfo"


def test_deny_domain_blocks_subdomains() -> None:
    policy = UrlPolicy(deny_domains=frozenset({"Bad.Example"}))
    for url in [
        "https://bad.example/",
        "https://a.b.bad.example/x",
        "https://BAD.EXAMPLE./",
    ]:
        assert check_url(url, policy).reason == "denied_domain", url
    for url in ["https://notbad.example/", "https://bad.example.com/"]:
        assert check_url(url, policy).allowed, url


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/",
        "http://[::1]/",
        "http://[::ffff:127.0.0.1]/",
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.5/",
    ],
)
def test_literal_non_public_ip_refused(url: str) -> None:
    assert check_url(url).reason == "private_address"


def test_literal_public_ip_allowed() -> None:
    assert check_url("https://93.184.216.34/").allowed
    assert check_url("https://[2606:2800:220:1:248:1893:25c8:1946]/").allowed


@pytest.mark.parametrize(
    ("url", "reason"),
    [
        ("http://0x7f.1/", "malformed"),  # inet_aton reads these as 127.0.0.1
        ("http://2130706433/", "malformed"),
        ("http://0177.0.0.1/", "malformed"),
        ("http://evil.example\\@127.0.0.1/", "malformed"),  # parsers disagree on backslashes
        ("http://exa mple.com/", "malformed"),
        ("http://example.com/\x00", "malformed"),
        ("http://[::1/", "malformed"),
        ("https://", "malformed"),
        ("https://example.com/" + "a" * 5000, "malformed"),
        ("http://localhost/", "internal_host"),
        ("http://api.localhost/", "internal_host"),
        ("http://valkey/", "internal_host"),  # Compose service name
        ("http://metadata.google.internal/", "internal_host"),
    ],
)
def test_ambiguous_and_internal_hosts_refused(url: str, reason: str) -> None:
    assert check_url(url).reason == reason


def test_parse_url_normalises_host() -> None:
    parsed = parse_url("HTTPS://Bücher.Example./a%20b?x=1")
    assert parsed.host == "xn--bcher-kva.example"
    assert parsed.port == 443
    assert parsed.netloc == "xn--bcher-kva.example"
    assert parsed.target == "/a%20b?x=1"
    assert parse_url("http://[::1]:8080").netloc == "[::1]:8080"


@pytest.mark.parametrize(
    ("url", "canonical"),
    [
        (
            "HTTPS://Example.COM:443/a?utm_source=x&b=2&a=1&ref=y&gclid=z#frag",
            "https://example.com/a?a=1&b=2",
        ),
        ("http://example.com", "http://example.com/"),
        ("http://example.com:8080?b=1&a=2&b=0", "http://example.com:8080/?a=2&b=1&b=0"),
        (
            "https://example.com/?UTM_Medium=x&fbclid=1&mc_cid=2&mc_eid=3&ref_src=4",
            "https://example.com/",
        ),
        ("https://例え.jp./x", "https://xn--r8jz45g.jp/x"),
        ("http://[::1]:80/", "http://[::1]/"),
        ("https://example.com/a%2Fb?q=a+b%20c", "https://example.com/a%2Fb?q=a+b%20c"),
    ],
)
def test_canonicalize_examples(url: str, canonical: str) -> None:
    assert canonicalize_url(url) == canonical


_label = st.from_regex(r"[a-zA-Z0-9]([a-zA-Z0-9-]{0,6}[a-zA-Z0-9])?", fullmatch=True)
_hosts = st.lists(_label, min_size=1, max_size=3).map(".".join) | st.sampled_from(
    ["例え.jp", "Bücher.DE.", "[::1]", "[2606:2800:220:1::1]", "93.184.216.34"]
)
_param_names = st.sampled_from(
    ["utm_source", "UTM_Medium", "gclid", "fbclid", "ref", "ref_src", "mc_cid", "q", "page", "a"]
)
_params = st.lists(st.tuples(_param_names, st.text(alphabet="abc123%+ =~", max_size=5)), max_size=6)


@st.composite
def _urls(draw: st.DrawFn) -> str:
    scheme = draw(st.sampled_from(["http", "https", "HTTPS"]))
    host = draw(_hosts)
    port = draw(st.none() | st.sampled_from([80, 443, 8080]))
    path = draw(st.text(alphabet="abcXYZ/%.-_~ é", max_size=12))
    query = "&".join(f"{k}={v}" for k, v in draw(_params))
    fragment = draw(st.none() | st.text(max_size=5))
    url = f"{scheme}://{host}" + (f":{port}" if port else "") + ("/" + path if path else "")
    url += f"?{query}" if query else ""
    return url + (f"#{fragment}" if fragment is not None else "")


@given(_urls())
def test_canonicalize_is_idempotent(url: str) -> None:
    once = canonicalize_url(url)
    assert canonicalize_url(once) == once
    assert "#" not in once
    assert "utm_" not in once.lower()
    assert "gclid" not in once


@given(st.text(max_size=60))
def test_canonicalize_is_idempotent_on_arbitrary_text(text: str) -> None:
    try:
        once = canonicalize_url(text)
    except ValueError:  # unparseable (bad port, bad brackets) is allowed to raise
        return
    assert canonicalize_url(once) == once


class FakeRobots:
    def __init__(self, texts: dict[str, str | None]) -> None:
        self.texts = texts
        self.calls: list[str] = []

    async def __call__(self, origin: str) -> str | None:
        self.calls.append(origin)
        await asyncio.sleep(0)
        value = self.texts[origin]
        if value == "raise":
            raise ConnectionError("unreachable")
        return value


@pytest.mark.asyncio
async def test_robots_cache_parses_and_caches_per_origin() -> None:
    robots = FakeRobots(
        {
            "https://example.com": "User-agent: ResearchOS\nDisallow: /private\n\n"
            "User-agent: *\nDisallow: /\n",
            "https://other.example": None,  # missing: allow everything
            "https://down.example": "raise",  # unreachable: allow everything
        }
    )
    cache = RobotsCache(robots, "ResearchOS/0.1 (+research bot)")
    results = await asyncio.gather(
        cache.allowed("https://example.com/private/page"),
        cache.allowed("https://example.com/public/page"),
        cache.allowed("https://EXAMPLE.com:443/public/other"),
    )
    assert results == [False, True, True]
    assert await cache.allowed("https://other.example/anything")
    assert await cache.allowed("https://down.example/anything")
    assert robots.calls.count("https://example.com") == 1  # concurrent lookups shared one fetch
    assert sorted(set(robots.calls)) == sorted(robots.calls)
    assert not await cache.allowed("not a url")


@pytest.mark.asyncio
async def test_robots_cache_expires_after_ttl() -> None:
    now = [0.0]
    robots = FakeRobots({"https://example.com": "User-agent: *\nDisallow: /x\n"})
    cache = RobotsCache(robots, "ResearchOS", ttl_s=10, clock=lambda: now[0])
    assert not await cache.allowed("https://example.com/x")
    now[0] = 5.0
    assert not await cache.allowed("https://example.com/x")
    now[0] = 20.0
    assert not await cache.allowed("https://example.com/x")
    assert len(robots.calls) == 2

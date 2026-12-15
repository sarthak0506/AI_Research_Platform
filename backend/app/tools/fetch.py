"""SSRF-safe fetcher for URLs an LLM picked out of web search results (plan T3.3).

Every fetched byte is untrusted. For each request, and again for every redirect hop:

1. ``check_url`` (static: scheme, port, credentials, deny-list, literal IPs) on the URL;
2. robots.txt via :class:`RobotsCache` (robots.txt itself comes through this same path);
3. DNS resolution; refused if ANY resolved address is not public (``is_public_address``);
4. the connection goes to a vetted, *pinned* IP: the request URL carries the IP, the ``Host``
   header the original host and, for https, the ``sni_hostname`` request extension makes httpcore
   send SNI for, and verify the certificate against, the original hostname. A second DNS lookup
   (rebinding) never happens;
5. a fresh client per hop: no cookie jar, no auth, no Referer, no proxies or other environment
   settings (``trust_env=False``), no keep-alive (so a TLS connection is never reused for another
   hostname);
6. redirects are followed by hand, at most ``max_redirects``;
7. only allow-listed content types; the body is streamed and capped at ``max_bytes`` (html/text
   are truncated, PDFs refused) after a bounded gzip/deflate decode, so a compression bomb cannot
   expand in memory; every exchange also has a wall-clock cap (``total_timeout_s``) against
   servers that drip bytes.

Requests to one host are spaced ``per_domain_delay_s`` apart (per fetcher instance). Results can
be cached in Valkey under ``tool:fetch:{sha256(canonical_url)}`` for ``cache_ttl_s``; see
``encode_cached``. ``extract.extract_text`` is CPU-bound: call it via ``asyncio.to_thread``.
"""

import asyncio
import base64
import hashlib
import json
import socket
import ssl
import time
import zlib
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field, replace
from typing import Any
from urllib.parse import urljoin

import httpx
import structlog

from app.tools.url_policy import (
    DEFAULT_POLICY,
    ParsedUrl,
    RobotsCache,
    UrlPolicy,
    canonicalize_url,
    check_url,
    is_public_address,
    parse_url,
)

__all__ = [
    "CACHE_KEY_PREFIX",
    "FetchConfig",
    "FetchRefused",
    "FetchResult",
    "Resolver",
    "SafeFetcher",
    "cache_key",
    "decode_cached",
    "encode_cached",
    "is_public_address",
    "system_resolver",
]

log = structlog.get_logger(__name__)

Resolver = Callable[[str], Awaitable[list[str]]]
REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})
MAX_CONNECT_ATTEMPTS = 3  # vetted addresses tried in order when connecting fails
CACHE_KEY_PREFIX = "tool:fetch:"
CACHE_FORMAT_VERSION = 1
MAX_ROBOTS_BYTES = 512 * 1024
MAX_HEADER_VALUE = 256
ACCEPT = "text/html,application/xhtml+xml,application/pdf;q=0.9,text/plain;q=0.8"


@dataclass(frozen=True)
class FetchConfig:
    max_bytes: int = 5_242_880
    max_redirects: int = 3
    connect_timeout_s: float = 5.0
    read_timeout_s: float = 15.0
    per_domain_delay_s: float = 1.0
    user_agent: str = "ResearchOS/0.1 (+research bot)"
    respect_robots: bool = True
    cache_ttl_s: int = 6 * 3600
    allowed_content_types: tuple[str, ...] = (
        "text/html",
        "application/xhtml+xml",
        "application/pdf",
        "text/plain",
    )
    policy: UrlPolicy = field(default=DEFAULT_POLICY)
    # Wall-clock cap on one request/response exchange (each redirect hop), against slow drips.
    total_timeout_s: float = 60.0


@dataclass(frozen=True)
class FetchResult:
    url: str  # as requested
    final_url: str  # after redirects
    status: int
    content_type: str  # the Content-Type header as sent (parameters such as charset kept)
    body: bytes
    truncated: bool

    @property
    def media_type(self) -> str:
        return _media_type(self.content_type)


class FetchRefused(Exception):
    """The fetch was refused or failed. ``reason`` is a short code, e.g. ``scheme``, ``port``,
    ``userinfo``, ``malformed``, ``internal_host``, ``denied_domain``, ``private_address``,
    ``dns``, ``robots``, ``connect``, ``tls``, ``timeout``, ``network``, ``too_many_redirects``,
    ``http_error`` (with ``status``), ``content_type``, ``content_encoding``, ``decode``,
    ``too_large``."""

    def __init__(
        self, reason: str, detail: str = "", *, url: str | None = None, status: int | None = None
    ) -> None:
        self.reason = reason
        self.detail = detail[:200]
        self.url = url
        self.status = status
        super().__init__(f"{reason}: {self.detail}" if self.detail else reason)


async def system_resolver(host: str) -> list[str]:
    """Resolve ``host`` with the event loop's ``getaddrinfo`` (families this host can use)."""
    loop = asyncio.get_running_loop()
    infos = await loop.getaddrinfo(host, None, type=socket.SOCK_STREAM, flags=socket.AI_ADDRCONFIG)
    return [str(info[4][0]) for info in infos]


def cache_key(url: str) -> str:
    try:
        canonical = canonicalize_url(url)
    except ValueError:
        canonical = url
    digest = hashlib.sha256(canonical.encode("utf-8", "surrogatepass")).hexdigest()
    return CACHE_KEY_PREFIX + digest


def encode_cached(result: FetchResult) -> str:
    """Cache value: compact JSON with the body zlib-compressed and base64-encoded.

    ``{"v": 1, "url", "final_url", "status", "content_type", "truncated", "body"}``. A ``str``
    so it round-trips through clients created with ``decode_responses=True`` (as the app's is).
    """
    return json.dumps(
        {
            "v": CACHE_FORMAT_VERSION,
            "url": result.url,
            "final_url": result.final_url,
            "status": result.status,
            "content_type": result.content_type,
            "truncated": result.truncated,
            "body": base64.b64encode(zlib.compress(result.body, 6)).decode("ascii"),
        },
        separators=(",", ":"),
    )


def decode_cached(value: str | bytes, max_bytes: int) -> FetchResult | None:
    """Inverse of ``encode_cached``; None for anything malformed, stale-format or oversized."""
    try:
        data = json.loads(value)
        if not isinstance(data, dict) or data.get("v") != CACHE_FORMAT_VERSION:
            return None
        url, final_url = data["url"], data["final_url"]
        status, content_type, truncated = data["status"], data["content_type"], data["truncated"]
        if not (
            isinstance(url, str)
            and isinstance(final_url, str)
            and isinstance(status, int)
            and isinstance(content_type, str)
            and isinstance(truncated, bool)
            and isinstance(data["body"], str)
        ):
            return None
        inflater = zlib.decompressobj()
        body = inflater.decompress(base64.b64decode(data["body"], validate=True), max_bytes + 1)
        if len(body) > max_bytes or not inflater.eof:
            return None
    except (ValueError, KeyError, TypeError, zlib.error):
        return None
    return FetchResult(url, final_url, status, content_type, body, truncated)


@dataclass(frozen=True)
class _Redirect:
    location: str


@dataclass(frozen=True)
class _Body:
    status: int
    content_type: str
    body: bytes
    truncated: bool


class SafeFetcher:
    """See the module docstring. One instance per worker; safe for concurrent ``fetch`` calls.

    ``cache`` is an optional async Valkey-like client (``get``, ``set(key, value, ex=)``);
    ``resolver`` maps a hostname to IP strings (default: ``system_resolver``); ``clock`` and
    ``sleep`` drive the per-domain delay; ``ssl_context`` replaces the default verifying context
    (certifi CAs), e.g. to add a private CA. Certificate verification cannot be turned off.
    """

    def __init__(
        self,
        config: FetchConfig,
        cache: Any | None = None,
        resolver: Resolver | None = None,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        ssl_context: ssl.SSLContext | None = None,
    ) -> None:
        self.config = config
        self._cache = cache
        self._resolver = resolver or system_resolver
        self._clock = clock
        self._sleep = sleep
        self._ssl_context = ssl_context or httpx.create_ssl_context(trust_env=False)
        self._robots = RobotsCache(self._fetch_robots, config.user_agent, clock=clock)
        self._turn_lock = asyncio.Lock()
        self._next_turn: dict[str, float] = {}
        self._timeout = httpx.Timeout(
            connect=config.connect_timeout_s,
            read=config.read_timeout_s,
            write=config.read_timeout_s,
            pool=config.connect_timeout_s,
        )

    async def fetch(self, url: str) -> FetchResult:
        decision = check_url(url, self.config.policy)
        if not decision.allowed:
            raise FetchRefused(decision.reason, url=url)
        key = cache_key(url)
        cached = await self._cache_get(key)
        if cached is not None:
            return replace(cached, url=url)
        result = await self._fetch_network(url, check_robots=self.config.respect_robots)
        await self._cache_set(key, result)
        return result

    async def _fetch_network(self, url: str, *, check_robots: bool) -> FetchResult:
        current = url
        redirects = 0
        while True:
            target = self._checked(current)
            if check_robots and not await self._robots.allowed(current):
                raise FetchRefused("robots", url=current)
            addresses = [target.host] if target.is_ip else await self._resolve(target.host)
            await self._wait_turn(target.host)
            try:
                async with asyncio.timeout(self.config.total_timeout_s):
                    outcome = await self._exchange(target, addresses, current)
            except TimeoutError as exc:
                raise FetchRefused("timeout", url=current) from exc
            if isinstance(outcome, _Body):
                return FetchResult(
                    url=url,
                    final_url=current,
                    status=outcome.status,
                    content_type=outcome.content_type,
                    body=outcome.body,
                    truncated=outcome.truncated,
                )
            if redirects >= self.config.max_redirects:
                raise FetchRefused("too_many_redirects", url=current)
            redirects += 1
            current = _drop_fragment(urljoin(current, outcome.location))

    def _checked(self, url: str) -> ParsedUrl:
        decision = check_url(url, self.config.policy)
        if not decision.allowed:
            raise FetchRefused(decision.reason, url=url)
        return parse_url(url)

    async def _resolve(self, host: str) -> list[str]:
        try:
            async with asyncio.timeout(self.config.connect_timeout_s):
                resolved = await self._resolver(host)
        except Exception as exc:  # resolver failure of any kind: nothing to connect to
            raise FetchRefused("dns", type(exc).__name__) from exc
        addresses = list(dict.fromkeys(resolved))
        if not addresses:
            raise FetchRefused("dns", "no addresses")
        if not all(is_public_address(address) for address in addresses):
            raise FetchRefused("private_address", "host resolves to a non-public address")
        return addresses

    async def _wait_turn(self, host: str) -> None:
        delay = self.config.per_domain_delay_s
        if delay <= 0:
            return
        async with self._turn_lock:
            now = self._clock()
            turn = max(now, self._next_turn.get(host, now))
            self._next_turn[host] = turn + delay
            if len(self._next_turn) > 4096:  # forget hosts whose turn has long passed
                self._next_turn = {h: t for h, t in self._next_turn.items() if t > now}
        if turn > now:
            await self._sleep(turn - now)

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            headers={
                "User-Agent": self.config.user_agent,
                "Accept": ACCEPT,
                "Accept-Encoding": "gzip, deflate",
                "Connection": "close",
            },
            timeout=self._timeout,
            follow_redirects=False,
            trust_env=False,
            verify=self._ssl_context,
            limits=httpx.Limits(max_connections=1, max_keepalive_connections=0),
        )

    async def _open(
        self, target: ParsedUrl, addresses: list[str]
    ) -> tuple[httpx.AsyncClient, httpx.Response]:
        extensions: dict[str, Any] = {}
        if target.scheme == "https" and not target.is_ip:
            extensions["sni_hostname"] = target.host
        last_error: Exception | None = None
        for address in addresses[:MAX_CONNECT_ATTEMPTS]:
            host = f"[{address}]" if ":" in address else address
            client = self._client()
            try:
                request = client.build_request(
                    "GET",
                    f"{target.scheme}://{host}:{target.port}{target.target}",
                    headers={"Host": target.netloc},
                    extensions=extensions,
                )
                response = await client.send(request, stream=True)
            except BaseException as exc:
                await client.aclose()
                if isinstance(exc, httpx.ConnectError | httpx.ConnectTimeout):
                    last_error = exc
                    continue
                if isinstance(exc, httpx.TimeoutException):
                    raise FetchRefused("timeout", type(exc).__name__) from exc
                if isinstance(exc, httpx.HTTPError):
                    raise FetchRefused("network", type(exc).__name__) from exc
                if isinstance(exc, httpx.InvalidURL):
                    raise FetchRefused("malformed", str(exc)) from exc
                raise
            return client, response
        reason = "tls" if _caused_by_ssl(last_error) else "connect"
        raise FetchRefused(reason, type(last_error).__name__) from last_error

    async def _exchange(
        self, target: ParsedUrl, addresses: list[str], url: str
    ) -> _Redirect | _Body:
        client, response = await self._open(target, addresses)
        try:
            status = response.status_code
            location = response.headers.get("location")
            if status in REDIRECT_STATUSES and location:
                return _Redirect(location)
            if not 200 <= status < 300:
                raise FetchRefused("http_error", f"HTTP {status}", url=url, status=status)
            content_type = response.headers.get("content-type", "").strip()[:MAX_HEADER_VALUE]
            media_type = _media_type(content_type)
            if media_type not in self.config.allowed_content_types:
                raise FetchRefused("content_type", media_type or "missing", url=url)
            body, truncated = await self._read_body(response, media_type, url)
            return _Body(status, content_type, body, truncated)
        except httpx.TimeoutException as exc:
            raise FetchRefused("timeout", type(exc).__name__, url=url) from exc
        except httpx.HTTPError as exc:
            raise FetchRefused("network", type(exc).__name__, url=url) from exc
        finally:
            await response.aclose()
            await client.aclose()

    async def _read_body(
        self, response: httpx.Response, media_type: str, url: str
    ) -> tuple[bytes, bool]:
        max_bytes = self.config.max_bytes
        is_pdf = media_type == "application/pdf"
        declared = _int_or_none(response.headers.get("content-length"))
        if is_pdf and declared is not None and declared > max_bytes:
            raise FetchRefused("too_large", f"declared {declared} bytes", url=url)
        decoder = _BoundedDecoder(response.headers.get("content-encoding", ""), url)
        body = bytearray()
        raw_seen = 0
        truncated = False
        async for chunk in response.aiter_raw():
            raw_seen += len(chunk)
            body += decoder.decode(chunk, max_bytes - len(body) + 1)
            if len(body) > max_bytes or raw_seen > 2 * max_bytes:
                truncated = True
                break
        if truncated and is_pdf:
            raise FetchRefused("too_large", f"over {max_bytes} bytes", url=url)
        return bytes(body[:max_bytes]), truncated

    async def _fetch_robots(self, origin: str) -> str | None:
        try:
            result = await self._fetch_network(f"{origin}/robots.txt", check_robots=False)
        except FetchRefused as exc:
            log.info("robots_unavailable", origin=origin, reason=exc.reason)
            return None
        return result.body[:MAX_ROBOTS_BYTES].decode("utf-8", errors="replace")

    async def _cache_get(self, key: str) -> FetchResult | None:
        if self._cache is None:
            return None
        try:
            value = await self._cache.get(key)
        except Exception as exc:  # a cache outage must not stop fetching
            log.warning("fetch_cache_get_failed", error=type(exc).__name__)
            return None
        if value is None:
            return None
        cached = decode_cached(value, self.config.max_bytes)
        if cached is None or cached.media_type not in self.config.allowed_content_types:
            return None
        return cached

    async def _cache_set(self, key: str, result: FetchResult) -> None:
        if self._cache is None:
            return
        try:
            await self._cache.set(key, encode_cached(result), ex=self.config.cache_ttl_s)
        except Exception as exc:
            log.warning("fetch_cache_set_failed", error=type(exc).__name__)


class _BoundedDecoder:
    """Content-Encoding decoder that never produces more than the caller's limit per call."""

    def __init__(self, encoding: str, url: str) -> None:
        self._url = url
        self._encoding = encoding.strip().lower()
        self._inflater: Any = None
        if self._encoding in ("gzip", "x-gzip"):
            self._inflater = zlib.decompressobj(zlib.MAX_WBITS | 16)
        elif self._encoding == "deflate":
            self._inflater = zlib.decompressobj()
        elif self._encoding not in ("", "identity"):
            raise FetchRefused("content_encoding", self._encoding[:40], url=url)
        self._started = False

    def decode(self, data: bytes, limit: int) -> bytes:
        if self._inflater is None:
            return data[:limit]
        try:
            out: bytes = self._inflater.decompress(data, limit)
        except zlib.error as exc:
            if self._encoding != "deflate" or self._started:
                raise FetchRefused("decode", str(exc), url=self._url) from exc
            # "deflate" is often sent raw, without the zlib header (httpx does the same retry)
            self._inflater = zlib.decompressobj(-zlib.MAX_WBITS)
            self._started = True
            return self.decode(data, limit)
        self._started = True
        return out


def _media_type(content_type: str) -> str:
    return content_type.split(";", 1)[0].strip().lower()


def _int_or_none(value: str | None) -> int | None:
    value = (value or "").strip()
    return int(value) if value.isascii() and value.isdigit() else None


def _drop_fragment(url: str) -> str:
    return url.partition("#")[0]


def _caused_by_ssl(exc: BaseException | None) -> bool:
    seen = 0
    while exc is not None and seen < 10:
        if isinstance(exc, ssl.SSLError):
            return True
        exc = exc.__cause__ or exc.__context__
        seen += 1
    return False

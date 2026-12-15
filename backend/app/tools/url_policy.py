"""URL policy for fetching LLM-suggested URLs (plan T3.3).

Everything here is static (no network) except :class:`RobotsCache`, which is handed a fetch
callable. ``check_url`` refuses what can be refused without resolving the host: a wrong scheme or
port, credentials in the URL, deny-listed or obviously internal hostnames, malformed or ambiguous
URLs, and literal IP addresses that are not public. A hostname is only fully vetted after DNS
resolution, in :class:`app.tools.fetch.SafeFetcher`, which then connects to the vetted address.

``parse_url`` is the single parser both ``check_url`` and the fetcher use, so the host that is
checked is the host that is connected to (no parser differential between check and use).
"""

import asyncio
import contextlib
import ipaddress
import re
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from urllib.parse import SplitResult, unquote_plus, urlsplit, urlunsplit
from urllib.robotparser import RobotFileParser

import structlog

log = structlog.get_logger(__name__)

DEFAULT_PORTS: dict[str, int] = {"http": 80, "https": 443}
TRACKING_PARAMS = frozenset({"gclid", "fbclid", "mc_cid", "mc_eid", "ref", "ref_src"})
TRACKING_PREFIXES = ("utm_",)
MAX_URL_LENGTH = 4096

# Names that only ever resolve inside a private network, plus single-label names (Compose service
# names such as ``postgres`` or ``valkey``). Refused before DNS as defence in depth; the
# post-resolution address check in the fetcher is what actually enforces the policy.
INTERNAL_SUFFIXES = frozenset({"localhost", "localdomain", "local", "internal", "home.arpa"})

_C0_OR_SPACE = "".join(chr(c) for c in range(0x21))
_UNSAFE_IN_URL = re.compile(r"[\x00-\x20\x7f\\]")
_ENCODE_IN_PATH = re.compile(r"[\x00-\x20\x7f]")
# Numeric hosts that inet_aton/getaddrinfo read as IPv4 (``0x7f.1``, ``2130706433``,
# ``0177.0.0.1``) but ``ipaddress`` does not: a classic filter bypass, refused outright.
_NUMERIC_HOST = re.compile(r"(?:0x[0-9a-f]*|[0-9]+)(?:\.(?:0x[0-9a-f]*|[0-9]+))*", re.IGNORECASE)
_LABEL = r"[a-z0-9_](?:[a-z0-9_-]{0,61}[a-z0-9_])?"
_HOSTNAME = re.compile(rf"(?=.{{1,253}}\Z){_LABEL}(?:\.{_LABEL})*")

_V4_BLOCKED = tuple(
    ipaddress.IPv4Network(net)
    for net in (
        "0.0.0.0/8",  # "this network", incl. the unspecified address
        "10.0.0.0/8",  # private
        "100.64.0.0/10",  # CGNAT shared space (also hosts some clouds' metadata services)
        "127.0.0.0/8",  # loopback
        "169.254.0.0/16",  # link-local, incl. cloud metadata 169.254.169.254
        "172.16.0.0/12",  # private
        "192.0.0.0/24",  # IETF protocol assignments
        "192.0.2.0/24",  # documentation
        "192.88.99.0/24",  # deprecated 6to4 relay anycast
        "192.168.0.0/16",  # private
        "198.18.0.0/15",  # benchmarking
        "198.51.100.0/24",  # documentation
        "203.0.113.0/24",  # documentation
        "224.0.0.0/4",  # multicast
        "240.0.0.0/4",  # reserved, incl. limited broadcast
    )
)
_V6_BLOCKED = tuple(
    ipaddress.IPv6Network(net)
    for net in (
        "::/8",  # unspecified, loopback, IPv4-compatible and other reserved forms
        "100::/64",  # discard-only
        "2001::/23",  # IETF protocol assignments, incl. Teredo 2001::/32
        "2001:db8::/32",  # documentation
        "2002::/16",  # 6to4 (embeds an IPv4 address)
        "3fff::/20",  # documentation
        "5f00::/16",  # SRv6 SIDs
        "fc00::/7",  # unique local (ULA)
        "fe80::/10",  # link-local
        "fec0::/10",  # deprecated site-local
        "ff00::/8",  # multicast
    )
)
_NAT64 = ipaddress.IPv6Network("64:ff9b::/96")  # well-known NAT64 prefix: embeds an IPv4 address
METADATA_ADDRESS = ipaddress.IPv4Address("169.254.169.254")


def is_public_address(ip: str) -> bool:
    """True only for a globally routable unicast address that is safe to connect to.

    False for private, loopback, link-local (incl. the cloud-metadata address), CGNAT, multicast,
    reserved, unspecified and documentation ranges, IPv6 ULA ``fc00::/7``, scoped IPv6 addresses,
    and for anything that is not an IP address at all. IPv4 embedded in IPv6 (v4-mapped
    ``::ffff:a.b.c.d`` and NAT64 ``64:ff9b::/96``) is judged by the embedded IPv4 address; 6to4
    and Teredo are refused outright. Explicit tables back up ``ipaddress``'s own flags, whose
    tables have changed between Python patch releases.
    """
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv6Address):
        if addr.ipv4_mapped is not None:
            return _is_public_v4(addr.ipv4_mapped)
        if addr in _NAT64:
            return _is_public_v4(ipaddress.IPv4Address(int(addr) & 0xFFFF_FFFF))
        if addr.scope_id or any(addr in net for net in _V6_BLOCKED):
            return False
        return _flags_public(addr)
    return _is_public_v4(addr)


def _is_public_v4(addr: ipaddress.IPv4Address) -> bool:
    if addr == METADATA_ADDRESS or any(addr in net for net in _V4_BLOCKED):
        return False
    return _flags_public(addr)


def _flags_public(addr: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return addr.is_global and not (
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
    )


@dataclass(frozen=True)
class ParsedUrl:
    """An http(s) URL split into the parts the fetcher connects with.

    ``host`` is lower-case ASCII (IDNA-encoded), without brackets or trailing dot, or a
    normalised IP address when ``is_ip``. ``port`` is the effective port. ``path`` and ``query``
    are kept exactly as given (``path`` is ``/`` when empty).
    """

    scheme: str
    host: str
    port: int
    path: str
    query: str
    has_userinfo: bool
    is_ip: bool

    @property
    def host_for_url(self) -> str:
        return f"[{self.host}]" if ":" in self.host else self.host

    @property
    def netloc(self) -> str:
        """Host and, when it is not the scheme's default, port: the ``Host`` header value."""
        if self.port == DEFAULT_PORTS.get(self.scheme):
            return self.host_for_url
        return f"{self.host_for_url}:{self.port}"

    @property
    def origin(self) -> str:
        return f"{self.scheme}://{self.netloc}"

    @property
    def target(self) -> str:
        """The request target: path plus query."""
        return f"{self.path}?{self.query}" if self.query else self.path


def parse_url(url: str) -> ParsedUrl:
    """Parse an absolute http(s) URL strictly. Raises ``ValueError`` when it is malformed.

    Refused as malformed: URLs over ``MAX_URL_LENGTH``; any ASCII control character, whitespace
    or backslash (parsers disagree on them); a missing or invalid host; an invalid port;
    hostnames IDNA cannot encode; numeric hosts that are not canonical IP addresses.
    """
    if len(url) > MAX_URL_LENGTH:
        raise ValueError("URL too long")
    if _UNSAFE_IN_URL.search(url):
        raise ValueError("control character, whitespace or backslash in URL")
    parts = urlsplit(url)
    if parts.scheme not in DEFAULT_PORTS:
        raise ValueError("not an http(s) URL")
    if not parts.hostname:
        raise ValueError("URL has no host")
    host, is_ip = _normalize_host(parts.hostname)
    port = parts.port
    return ParsedUrl(
        scheme=parts.scheme,
        host=host,
        port=DEFAULT_PORTS[parts.scheme] if port is None else port,
        path=parts.path or "/",
        query=parts.query,
        has_userinfo="@" in parts.netloc,
        is_ip=is_ip,
    )


def _normalize_host(raw: str) -> tuple[str, bool]:
    try:
        return str(ipaddress.ip_address(raw)), True
    except ValueError:
        pass
    host = raw.rstrip(".")
    if not host.isascii():
        try:  # the idna codec also splits on U+3002, U+FF0E, U+FF61: strip dots again
            host = host.encode("idna").decode("ascii").rstrip(".")
        except UnicodeError as exc:
            raise ValueError("host cannot be IDNA-encoded") from exc
    host = host.lower()
    if _NUMERIC_HOST.fullmatch(host):
        raise ValueError("non-canonical numeric host")
    if not _HOSTNAME.fullmatch(host):
        raise ValueError("invalid host")
    return host, False


@dataclass(frozen=True)
class UrlDecision:
    allowed: bool
    reason: str


@dataclass(frozen=True)
class UrlPolicy:
    """Static URL rules. A domain in ``deny_domains`` also blocks all of its subdomains."""

    allowed_schemes: tuple[str, ...] = ("http", "https")
    allowed_ports: tuple[int, ...] = (80, 443)
    deny_domains: frozenset[str] = frozenset()

    def is_denied(self, host: str) -> bool:
        return _matches_domain(host, (d.strip().rstrip(".").lower() for d in self.deny_domains))


DEFAULT_POLICY = UrlPolicy()


def _matches_domain(host: str, domains: Iterable[str]) -> bool:
    return any(d and (host == d or host.endswith("." + d)) for d in domains)


def check_url(url: str, policy: UrlPolicy = DEFAULT_POLICY) -> UrlDecision:
    """Static checks only; see the module docstring. Reasons: ``ok``, ``malformed``, ``scheme``,
    ``userinfo``, ``port``, ``internal_host``, ``denied_domain``, ``private_address``."""
    try:
        scheme = urlsplit(url).scheme
    except ValueError:
        return UrlDecision(False, "malformed")
    if scheme not in policy.allowed_schemes:
        return UrlDecision(False, "scheme")
    try:
        parsed = parse_url(url)
    except ValueError:
        return UrlDecision(False, "malformed")
    if parsed.has_userinfo:
        return UrlDecision(False, "userinfo")
    if parsed.port not in policy.allowed_ports:
        return UrlDecision(False, "port")
    if not parsed.is_ip and (
        "." not in parsed.host or _matches_domain(parsed.host, INTERNAL_SUFFIXES)
    ):
        return UrlDecision(False, "internal_host")
    if policy.is_denied(parsed.host):
        return UrlDecision(False, "denied_domain")
    if parsed.is_ip and not is_public_address(parsed.host):
        return UrlDecision(False, "private_address")
    return UrlDecision(True, "ok")


def canonicalize_url(url: str) -> str:
    """Canonical form of a URL, for dedupe and cache keys. Idempotent.

    Lower-cases the scheme and host (IDNA-encoding a non-ASCII host, dropping a trailing dot),
    drops the default port, the fragment and tracking parameters (``utm_*``, ``gclid``,
    ``fbclid``, ``mc_cid``, ``mc_eid``, ``ref``, ``ref_src``), sorts the remaining parameters by
    name (stable, so repeated names keep their order) without re-encoding them, turns an empty
    path into ``/`` and percent-encodes stray spaces and control characters in path and query.
    Raises ``ValueError`` for URLs ``urllib`` cannot parse (bad port, bad IPv6 brackets).
    """
    parts = urlsplit(url.strip(_C0_OR_SPACE))
    netloc = _canonical_netloc(parts) if parts.netloc else ""
    path = _ENCODE_IN_PATH.sub(_percent_encode, parts.path)
    if netloc and not path:
        path = "/"
    elif not netloc and path.startswith("//"):
        path = "/" + path.lstrip("/")  # urlunsplit would turn it into an (empty) authority
    return urlunsplit((parts.scheme, netloc, path, _canonical_query(parts.query), ""))


def _percent_encode(match: re.Match[str]) -> str:
    return f"%{ord(match.group()):02X}"


def _canonical_netloc(parts: SplitResult) -> str:
    host = parts.hostname
    if not host:
        return parts.netloc
    port = parts.port
    userinfo, at, hostport = parts.netloc.rpartition("@")
    host = host.rstrip(".") or host
    if not host.isascii():
        # keep an unencodable host as it is; the idna codec also splits on U+3002, U+FF0E and
        # U+FF61, so strip dots again afterwards
        with contextlib.suppress(UnicodeError):
            host = host.encode("idna").decode("ascii").rstrip(".") or host
    netloc = f"{userinfo}{at}" + (f"[{host}]" if hostport.startswith("[") else host)
    if port is not None and port != DEFAULT_PORTS.get(parts.scheme):
        netloc += f":{port}"
    return netloc


def _canonical_query(query: str) -> str:
    pieces = [
        _ENCODE_IN_PATH.sub(_percent_encode, piece)
        for piece in query.split("&")
        if piece and not _is_tracking(piece)
    ]
    pieces.sort(key=lambda piece: piece.partition("=")[0])
    return "&".join(pieces)


def _is_tracking(piece: str) -> bool:
    name = unquote_plus(piece.partition("=")[0]).lower()
    return name in TRACKING_PARAMS or name.startswith(TRACKING_PREFIXES)


RobotsFetcher = Callable[[str], Awaitable[str | None]]
ROBOTS_MAX_CHARS = 512 * 1024  # RFC 9309 asks crawlers to parse at least 500 KiB


class RobotsCache:
    """robots.txt rules per origin, fetched once (per ``ttl_s``) through ``fetch_robots``.

    ``fetch_robots(origin)`` returns the robots.txt text, or None when it is missing or
    unreachable; then (and if the callable raises) every URL of that origin is allowed.
    Concurrent lookups for one origin share a single fetch. At most ``max_origins`` origins are
    kept (least recently used evicted).
    """

    def __init__(
        self,
        fetch_robots: RobotsFetcher,
        user_agent: str,
        *,
        ttl_s: float = 24 * 3600,
        max_origins: int = 1024,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._fetch_robots = fetch_robots
        self.user_agent = user_agent
        self._ttl_s = ttl_s
        self._max_origins = max_origins
        self._clock = clock
        self._entries: OrderedDict[str, tuple[float, RobotFileParser]] = OrderedDict()
        self._locks: dict[str, asyncio.Lock] = {}

    async def allowed(self, url: str) -> bool:
        try:
            origin = parse_url(url).origin
        except ValueError:
            return False  # nothing unparseable is fetched anyway
        parser = await self._parser(origin)
        return parser.can_fetch(self.user_agent, url)

    async def _parser(self, origin: str) -> RobotFileParser:
        cached = self._lookup(origin)
        if cached is not None:
            return cached
        lock = self._locks.setdefault(origin, asyncio.Lock())
        try:
            async with lock:
                cached = self._lookup(origin)
                if cached is not None:
                    return cached
                parser = await self._load(origin)
                self._store(origin, parser)
                return parser
        finally:
            if self._locks.get(origin) is lock and not lock.locked():
                del self._locks[origin]

    async def _load(self, origin: str) -> RobotFileParser:
        parser = RobotFileParser()
        try:
            text = await self._fetch_robots(origin)
        except Exception as exc:  # unreachable robots.txt: no restrictions
            log.warning("robots_fetch_failed", origin=origin, error=type(exc).__name__)
            text = None
        # An empty rule set allows everything (and marks the parser as read).
        parser.parse([] if text is None else text[:ROBOTS_MAX_CHARS].splitlines())
        return parser

    def _lookup(self, origin: str) -> RobotFileParser | None:
        entry = self._entries.get(origin)
        if entry is None:
            return None
        stored_at, parser = entry
        if self._clock() - stored_at > self._ttl_s:
            del self._entries[origin]
            return None
        self._entries.move_to_end(origin)
        return parser

    def _store(self, origin: str, parser: RobotFileParser) -> None:
        self._entries[origin] = (self._clock(), parser)
        self._entries.move_to_end(origin)
        while len(self._entries) > self._max_origins:
            self._entries.popitem(last=False)

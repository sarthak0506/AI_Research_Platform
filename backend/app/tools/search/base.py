"""Search-provider contract, error classification and the concurrent fan-out (plan T3.5).

Every provider returns ``SearchHit`` rows built only from what the remote API answered: results are
untrusted web data and are never invented or padded. Failures raise ``SearchError`` whose
``transient`` flag tells the caller whether a retry can help (timeouts, network errors, 429, 5xx)
or not (other 4xx, unparseable or oversized bodies). ``search_all`` runs providers concurrently,
isolates their failures and dedupes hits by URL.
"""

import asyncio
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, Protocol, TypeGuard
from urllib.parse import urldefrag, urlsplit

import httpx
import structlog

log = structlog.get_logger(__name__)

SourceType = Literal["web", "academic", "preprint"]
QueryParams = Mapping[str, str | int]


@dataclass(frozen=True)
class SearchHit:
    url: str
    title: str
    snippet: str
    source_type: SourceType
    provider: str
    # ISO 8601 date: YYYY-MM-DD, or YYYY-MM / YYYY when the source only gives that precision.
    published_at: str | None = None
    doi: str | None = None  # bare DOI, e.g. "10.1109/tnn.2008.2005605"
    citation_count: int | None = None


class SearchError(Exception):
    """A provider call failed. ``reason`` is a short machine-readable code safe to log."""

    def __init__(self, provider: str, reason: str, *, transient: bool) -> None:
        super().__init__(f"{provider}: {reason}")
        self.provider = provider
        self.reason = reason
        self.transient = transient


class SearchProvider(Protocol):
    name: str

    async def search(self, query: str, limit: int) -> list[SearchHit]: ...


class RequestSpacer:
    """One request at a time, starts at least ``min_interval_s`` apart on a monotonic clock.

    A provider holds ``turn()`` for the whole request, so concurrent callers queue behind it.
    ``clock`` and ``sleep`` are injectable so tests can run on fake time.
    """

    def __init__(
        self,
        min_interval_s: float,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self.min_interval_s = min_interval_s
        self._clock = clock
        self._sleep = sleep
        self._lock = asyncio.Lock()
        self._last_start: float | None = None

    @asynccontextmanager
    async def turn(self) -> AsyncIterator[None]:
        async with self._lock:
            if self._last_start is not None:
                wait = self._last_start + self.min_interval_s - self._clock()
                if wait > 0:
                    await self._sleep(wait)
            self._last_start = self._clock()
            yield


def status_error(provider: str, status: int) -> SearchError | None:
    """``None`` for 2xx; otherwise 429 and 5xx are transient, anything else is not."""
    if 200 <= status < 300:
        return None
    return SearchError(provider, f"http_{status}", transient=status == 429 or status >= 500)


async def fetch_bytes(
    http: httpx.AsyncClient,
    provider: str,
    url: str,
    *,
    params: QueryParams,
    timeout_s: float,
    max_bytes: int,
    headers: Mapping[str, str] | None = None,
) -> bytes:
    """GET ``url`` and return the (decoded) body, refusing bodies larger than ``max_bytes``.

    Errors are re-raised as ``SearchError`` without chaining: the httpx exception carries the
    request, and with it any ``Authorization`` header, which must not travel with the error.
    """
    try:
        async with http.stream(
            "GET", url, params=dict(params), headers=headers, timeout=timeout_s
        ) as response:
            if (error := status_error(provider, response.status_code)) is not None:
                raise error
            declared = response.headers.get("content-length", "")
            if declared.isdigit() and int(declared) > max_bytes:
                raise SearchError(provider, "response_too_large", transient=False)
            body = bytearray()
            async for chunk in response.aiter_bytes():
                body += chunk
                if len(body) > max_bytes:
                    raise SearchError(provider, "response_too_large", transient=False)
    except httpx.TimeoutException:
        raise SearchError(provider, "timeout", transient=True) from None
    except (httpx.UnsupportedProtocol, httpx.InvalidURL):
        raise SearchError(provider, "invalid_url", transient=False) from None
    except httpx.DecodingError:
        raise SearchError(provider, "decoding_error", transient=False) from None
    except httpx.RequestError as exc:
        reason = f"network_error:{type(exc).__name__}"
        raise SearchError(provider, reason, transient=True) from None
    return bytes(body)


def is_http_url(value: object) -> TypeGuard[str]:
    if not isinstance(value, str):
        return False
    try:
        parts = urlsplit(value.strip())
    except ValueError:
        return False
    return parts.scheme in ("http", "https") and bool(parts.netloc)


def clean_text(value: object) -> str:
    """Collapse runs of whitespace (feeds wrap titles and abstracts); non-strings become ""."""
    return " ".join(value.split()) if isinstance(value, str) else ""


def truncate(text: str, max_chars: int) -> str:
    """``text`` cut on a word boundary to about ``max_chars`` characters, with an ellipsis."""
    if len(text) <= max_chars:
        return text
    cut = text[:max_chars]
    if " " in cut:
        cut = cut.rsplit(" ", 1)[0]
    return cut.rstrip(" ,;:") + "…"


def as_int(value: object) -> int | None:
    """``value`` if it is a real ``int`` (JSON ``true`` is not a count); otherwise ``None``."""
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def bare_doi(value: object) -> str | None:
    """``10.x/y`` from ``https://doi.org/10.x/y`` (OpenAlex, Crossref), ``doi:10.x/y`` or bare."""
    if not isinstance(value, str):
        return None
    doi = value.strip()
    for prefix in ("https://doi.org/", "http://doi.org/", "https://dx.doi.org/", "doi:"):
        if doi.lower().startswith(prefix):
            doi = doi[len(prefix) :]
            break
    return doi if doi.startswith("10.") else None


def iso_date(value: object) -> str | None:
    """``YYYY-MM-DD`` from an ISO date or datetime string; ``None`` if absent or unparseable."""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return datetime.fromisoformat(value.strip()).date().isoformat()
    except ValueError:
        return None


def dedupe_key(url: str) -> str:
    """URL identity for dedupe: fragment removed, lowercased."""
    return urldefrag(url.strip()).url.lower()


async def search_all(
    providers: Sequence[SearchProvider], query: str, limit_per_provider: int
) -> tuple[list[SearchHit], list[tuple[str, str]]]:
    """Query every provider concurrently; one failing provider never fails the others.

    Returns the hits (deduped by URL, first occurrence wins, in provider order) and a list of
    ``(provider, reason)`` failures.
    """
    outcomes = await asyncio.gather(
        *(p.search(query, limit_per_provider) for p in providers), return_exceptions=True
    )
    hits: list[SearchHit] = []
    failures: list[tuple[str, str]] = []
    seen: set[str] = set()
    for provider, outcome in zip(providers, outcomes, strict=True):
        if isinstance(outcome, SearchError):
            failures.append((provider.name, outcome.reason))
            continue
        if isinstance(outcome, Exception):
            # A bug in a provider, not a remote failure: keep the others, but make it visible.
            log.warning(
                "search_provider_crashed", provider=provider.name, error=type(outcome).__name__
            )
            failures.append((provider.name, f"unexpected_error:{type(outcome).__name__}"))
            continue
        if isinstance(outcome, BaseException):  # cancellation and friends propagate
            raise outcome
        for hit in outcome:
            key = dedupe_key(hit.url)
            if key not in seen:
                seen.add(key)
                hits.append(hit)
    return hits, failures

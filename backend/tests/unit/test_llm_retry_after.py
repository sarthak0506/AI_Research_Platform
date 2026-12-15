import httpx
import pytest
from app.llm.client import _retry_after, parse_duration_s


@pytest.mark.parametrize(
    ("value", "seconds"),
    [
        ("120", 120),
        ("7.66s", 7.66),
        ("2m59.56s", 179.56),
        ("1h2m3s", 3723),
        ("250ms", 0.25),
        ("1m", 60),
    ],
)
def test_parse_duration(value: str, seconds: float) -> None:
    assert parse_duration_s(value) == pytest.approx(seconds)


def test_unparseable_duration_is_none() -> None:
    assert parse_duration_s("soon") is None
    assert parse_duration_s("") is None


def test_retry_after_header_is_authoritative() -> None:
    # Live case 2026-12-15: a per-minute token 429 also carries the daily reset-requests header;
    # taking the longest value opened the breaker for over an hour.
    response = httpx.Response(
        429,
        headers={
            "retry-after": "8",
            "x-ratelimit-reset-requests": "2m59.56s",
            "x-ratelimit-remaining-requests": "94",
        },
    )
    assert _retry_after(response) == 8
    assert _retry_after(httpx.Response(429)) == 0


def test_daily_reset_used_only_when_no_requests_remain() -> None:
    exhausted = httpx.Response(
        429,
        headers={
            "x-ratelimit-remaining-requests": "0",
            "x-ratelimit-reset-requests": "2m59.56s",
            "x-ratelimit-remaining-tokens": "5000",
            "x-ratelimit-reset-tokens": "1s",
        },
    )
    assert _retry_after(exhausted) == pytest.approx(179.56)  # > 60 s: the breaker opens
    tokens_only = httpx.Response(
        429,
        headers={
            "x-ratelimit-remaining-requests": "40",
            "x-ratelimit-reset-requests": "14m24s",
            "x-ratelimit-remaining-tokens": "0",
            "x-ratelimit-reset-tokens": "7.66s",
        },
    )
    assert _retry_after(tokens_only) == pytest.approx(7.66)  # short: no breaker

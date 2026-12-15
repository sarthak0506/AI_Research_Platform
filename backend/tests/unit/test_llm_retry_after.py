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


def test_retry_after_takes_the_longest_reset() -> None:
    response = httpx.Response(
        429, headers={"retry-after": "8", "x-ratelimit-reset-requests": "2m59.56s"}
    )
    assert _retry_after(response) == pytest.approx(179.56)  # > 60 s: the breaker opens
    assert _retry_after(httpx.Response(429)) == 0

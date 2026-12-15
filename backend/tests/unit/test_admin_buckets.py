"""Admin histograms list every bucket, so empty ranges show as gaps instead of vanishing."""

from app.services.admin import _score_buckets, _similarity_buckets


def test_score_buckets_include_empty_ranges() -> None:
    buckets = _score_buckets([(8, 3), (9, 1)])
    assert next(iter(buckets)) == "0-9"
    assert list(buckets)[-1] == "90-100"
    assert len(buckets) == 10
    assert buckets["80-89"] == 3
    assert buckets["90-100"] == 1
    assert sum(buckets.values()) == 4


def test_similarity_buckets_cover_half_to_one() -> None:
    buckets = _similarity_buckets([(17, 2), (20, 1)])
    assert list(buckets) == [f"{b / 20:.2f}" for b in range(10, 21)]
    assert buckets["0.85"] == 2
    assert buckets["1.00"] == 1
    assert buckets["0.50"] == 0

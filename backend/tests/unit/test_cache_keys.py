"""Semantic cache keys: normalisation, entity signatures, freshness, versions (spec §14.4)."""

from datetime import UTC, datetime
from pathlib import Path

import pytest
from app.cache.keys import (
    EntitySignature,
    classify_freshness,
    load_cache_config,
    normalize_query,
    signatures_match,
)
from app.cache.semantic_cache import CacheVersions

CFG = load_cache_config(
    next(
        p / "cache.yaml"
        for p in (Path("/app/config"), Path(__file__).resolve().parents[3] / "config")
        if (p / "cache.yaml").exists()
    )
)
NOW = datetime(2026, 12, 15, tzinfo=UTC)


def test_normalize_query() -> None:
    assert normalize_query("  Impact of GenAI — on Jobs?! ") == "impact of genai on jobs"


def test_signatures() -> None:
    india = EntitySignature.from_entities([("place", "India")], "jobs in India")
    us = EntitySignature.from_entities([("place", "the US")], "jobs in the US")
    assert not signatures_match(india, us)
    assert us.places == frozenset({"us"})  # "the" is dropped
    same = EntitySignature.from_entities([("place", "india")], "Jobs in india")
    assert signatures_match(india, same)
    y2024 = EntitySignature.from_entities([("date", "FY2024")], "jobs in India FY2024")
    y2023 = EntitySignature.from_entities([("date", "2023")], "jobs in India 2023")
    assert y2024.dates == frozenset({"2024"})
    assert not signatures_match(y2024, y2023)
    assert EntitySignature.from_json(india.to_json()) == india


@pytest.mark.parametrize(
    ("query", "freshness"),
    [
        ("Latest smartphone prices in India", "volatile"),
        ("EV sales in India in 2026", "volatile"),  # names the current year
        ("History of the Green Revolution", "static"),
        ("What is a semantic cache", "static"),
        ("Impact of generative AI on employment in India", "slow"),
    ],
)
def test_classify_freshness(query: str, freshness: str) -> None:
    assert classify_freshness(query, NOW, CFG) == freshness


def test_versions_key_changes_with_any_version() -> None:
    base = CacheVersions("1", "a", "m", "e")
    assert base.key() == CacheVersions("1", "a", "m", "e").key()
    assert base.key() != CacheVersions("1", "b", "m", "e").key()

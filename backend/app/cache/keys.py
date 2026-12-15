"""Query normalisation, entity signatures and freshness classes for the semantic cache."""

import hashlib
import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field

FreshnessClass = Literal["volatile", "slow", "static"]
MODE_RANK = {"quick": 0, "standard": 1, "deep": 2}
_YEAR = re.compile(r"(?<!\d)(?:19|20)\d{2}(?!\d)")  # also inside "FY2024"


class Freshness(BaseModel):
    model_config = ConfigDict(extra="forbid")
    volatile: list[str]
    static: list[str]


class CacheConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: int
    near_miss_threshold: float = Field(ge=0, le=1)
    top_k: int = Field(ge=1, le=20)
    freshness: Freshness


def load_cache_config(path: str | Path) -> CacheConfig:
    return CacheConfig.model_validate(yaml.safe_load(Path(path).read_text()))


def normalize_query(query: str) -> str:
    """Lowercase, NFKC, punctuation to spaces, single spaces."""
    text = unicodedata.normalize("NFKC", query).lower()
    text = re.sub(r"[^\w\s]", " ", text)
    return " ".join(text.split())


def query_hash(normalized: str) -> str:
    return hashlib.sha256(normalized.encode()).hexdigest()


def _norm_entity(text: str) -> str:
    text = normalize_query(text)
    return text[4:] if text.startswith("the ") else text


@dataclass(frozen=True)
class EntitySignature:
    """What a query is about beyond its wording: two queries match only if all four agree.
    Conservative by design: "Indian employment" (a group) and "employment in India" (a place)
    do not match, so they cost a full run instead of risking a wrong report."""

    places: frozenset[str]
    groups: frozenset[str]
    orgs: frozenset[str]
    dates: frozenset[str]

    @classmethod
    def from_entities(cls, entities: Iterable[tuple[str, str]], query: str) -> "EntitySignature":
        by_kind: dict[str, set[str]] = {"place": set(), "group": set(), "org": set(), "date": set()}
        for kind, text in entities:
            if kind in by_kind:
                by_kind[kind].add(_norm_entity(text))
        # years are compared as years, however they were phrased ("in 2024", "FY2024")
        years = {m.group(0) for m in _YEAR.finditer(query)}
        dates = {d for d in by_kind["date"] if not _YEAR.search(d)} | years
        return cls(
            frozenset(by_kind["place"]),
            frozenset(by_kind["group"]),
            frozenset(by_kind["org"]),
            frozenset(dates),
        )

    def to_json(self) -> dict[str, list[str]]:
        return {k: sorted(getattr(self, k)) for k in ("places", "groups", "orgs", "dates")}

    @classmethod
    def from_json(cls, data: dict[str, list[str]]) -> "EntitySignature":
        return cls(*(frozenset(data.get(k, [])) for k in ("places", "groups", "orgs", "dates")))


def signatures_match(a: EntitySignature, b: EntitySignature) -> bool:
    return a == b


def classify_freshness(query: str, now: datetime, cfg: CacheConfig) -> FreshnessClass:
    text = f" {normalize_query(query)} "
    if str(now.year) in text or any(f" {w} " in text for w in cfg.freshness.volatile):
        return "volatile"
    if any(f" {w} " in text for w in cfg.freshness.static):
        return "static"
    return "slow"

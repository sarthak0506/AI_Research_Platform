"""Source credibility score (spec §5.1.1): a 0-1 ranking aid, not a truth signal.

``credibility = 0.35*domain_tier + 0.20*source_type + 0.15*recency + 0.15*citation_signal
+ 0.15*page_quality`` with the weights, domain tiers and ``max_per_domain`` read from
``config/credibility.yaml``. Pure functions: no network, no database.

Components (each 0-1):

- ``domain_tier``: the YAML tier score of the source's domain (tier 1 = 1.0, tier 2 = 0.7,
  ``low`` = 0.1, unlisted = ``default`` 0.4). Hosts are lower-cased with any port, trailing dot
  and leading ``www.`` removed. ``*.x.y`` matches any subdomain of ``x.y`` but not ``x.y``;
  a plain ``x.y`` matches ``x.y`` and its subdomains. The most specific pattern (most labels)
  wins, then the higher score.
- ``source_type`` (builder's call): academic 1.0, preprint 0.7, web 0.5; unknown types score
  as web. A domain flagged ``preprint`` in the YAML (arXiv) is always scored as a preprint.
- ``recency`` (builder's call): 1.0 up to 2 years old, then linear down to 0.2 at 10 years and
  0.2 beyond; 0.5 when the date is missing or unparseable. Future dates score 1.0. A year-only
  date counts as 1 July of that year, a year-month date as the 1st of the month.
- ``citation_signal``: ``min(1, log10(1 + citations) / 3)`` (1000 citations saturate) for
  papers (academic or preprint) only; 0 for web pages and unknown counts.
- ``page_quality``: the mean of four checks: has an author, has a date, at least 2000
  characters of extracted text, and not a listing/SEO page.

``score_credibility`` rounds to 4 decimal places.
"""

import math
import re
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from app.core.config_files import ConfigError, load_yaml_config

SOURCE_TYPE_SCORES = {"academic": 1.0, "preprint": 0.7, "web": 0.5}
UNKNOWN_SOURCE_TYPE_SCORE = SOURCE_TYPE_SCORES["web"]
PAPER_TYPES = frozenset({"academic", "preprint"})

RECENCY_FULL_YEARS = 2.0
RECENCY_FLOOR_YEARS = 10.0
RECENCY_FLOOR = 0.2
RECENCY_UNKNOWN = 0.5

CITATION_LOG_SCALE = 3.0  # log10(1 + 1000) ~ 3: a thousand citations is full marks
PAGE_MIN_CHARS = 2000

DEFAULT_TIER = "default"

_DATE = re.compile(r"^\s*(\d{4})(?:-(\d{1,2})(?:-(\d{1,2}))?)?(?!\d)")
_PORT = re.compile(r":\d+$")
_LABEL = re.compile(r"^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?$")


class _Frozen(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class CredibilityWeights(_Frozen):
    domain_tier: float = Field(ge=0)
    source_type: float = Field(ge=0)
    recency: float = Field(ge=0)
    citation_signal: float = Field(ge=0)
    page_quality: float = Field(ge=0)

    @model_validator(mode="after")
    def _sum_to_one(self) -> "CredibilityWeights":
        total = sum(self.model_dump().values())
        if not math.isclose(total, 1.0, abs_tol=1e-9):
            raise ValueError(f"credibility weights must sum to 1 (got {total:g})")
        return self


class DomainEntry(_Frozen):
    domain: str
    preprint: bool = False

    @field_validator("domain")
    @classmethod
    def _valid_pattern(cls, value: str) -> str:
        pattern = value.strip().lower()
        body = pattern.removeprefix("*.")
        if "*" in body:
            raise ValueError(f"{value!r}: a wildcard is only allowed as a leading '*.'")
        if not all(_LABEL.match(label) for label in body.split(".")):
            raise ValueError(f"{value!r} is not a domain name")
        return pattern


class Tier(_Frozen):
    score: float = Field(ge=0, le=1)
    domains: list[DomainEntry] = Field(default_factory=list)

    @field_validator("domains", mode="before")
    @classmethod
    def _plain_strings_are_entries(cls, value: Any) -> Any:
        if isinstance(value, list):
            return [{"domain": item} if isinstance(item, str) else item for item in value]
        return value


class DomainTiers(_Frozen):
    default: float = Field(ge=0, le=1)
    tiers: dict[str, Tier] = Field(default_factory=dict)


class CredibilityConfig(_Frozen):
    version: int
    weights: CredibilityWeights
    domain_tiers: DomainTiers
    max_per_domain: int = Field(ge=1)


def load_credibility(path: Path) -> CredibilityConfig:
    """Load and validate ``config/credibility.yaml``; raises ``ConfigError`` when invalid."""
    raw = load_yaml_config(path, {})
    try:
        return CredibilityConfig.model_validate(raw)
    except ValidationError as exc:
        raise ConfigError(f"{path}: invalid credibility config: {exc}") from exc


@dataclass(frozen=True)
class SourceMeta:
    domain: str
    source_type: str
    published_at: str | None
    citation_count: int | None
    has_author: bool
    has_date: bool
    text_chars: int
    is_listing: bool


@dataclass(frozen=True)
class CredibilityComponents:
    domain_tier: float
    source_type: float
    recency: float
    citation_signal: float
    page_quality: float


@dataclass(frozen=True)
class DomainTierMatch:
    tier: str  # a tier name from the YAML, or "default"
    score: float
    preprint: bool
    pattern: str | None


def normalize_domain(domain: str) -> str:
    """Lower-case host without port, trailing dot or a leading ``www.``."""
    host = _PORT.sub("", domain.strip().lower()).rstrip(".")
    return host.removeprefix("www.")


def _pattern_matches(pattern: str, host: str) -> bool:
    if pattern.startswith("*."):
        suffix = pattern[1:]  # ".gov.in"
        return host.endswith(suffix) and len(host) > len(suffix)
    return host == pattern or host.endswith("." + pattern)


def domain_tier(domain: str, cfg: CredibilityConfig) -> DomainTierMatch:
    """The tier a domain falls in: most specific matching pattern, then the higher score."""
    host = normalize_domain(domain)
    best: tuple[int, float] | None = None
    match = DomainTierMatch(DEFAULT_TIER, cfg.domain_tiers.default, False, None)
    for name, tier in cfg.domain_tiers.tiers.items():
        for entry in tier.domains:
            if not _pattern_matches(entry.domain, host):
                continue
            rank = (entry.domain.removeprefix("*.").count(".") + 1, tier.score)
            if best is None or rank > best:
                best = rank
                match = DomainTierMatch(name, tier.score, entry.preprint, entry.domain)
    return match


def _parse_date(value: str | None) -> date | None:
    if not value:
        return None
    found = _DATE.match(value)
    if found is None:
        return None
    year, month, day = found.groups()
    try:
        return date(int(year), int(month) if month else 7, int(day) if day else 1)
    except ValueError:
        return None


def _recency(published_at: str | None, now: datetime) -> float:
    published = _parse_date(published_at)
    if published is None:
        return RECENCY_UNKNOWN
    age_years = (now.date() - published).days / 365.25
    if age_years <= RECENCY_FULL_YEARS:
        return 1.0
    if age_years >= RECENCY_FLOOR_YEARS:
        return RECENCY_FLOOR
    span = RECENCY_FLOOR_YEARS - RECENCY_FULL_YEARS
    return 1.0 - (1.0 - RECENCY_FLOOR) * (age_years - RECENCY_FULL_YEARS) / span


def _citation_signal(source_type: str, citation_count: int | None) -> float:
    if source_type not in PAPER_TYPES or not citation_count or citation_count < 0:
        return 0.0
    return min(1.0, math.log10(1 + citation_count) / CITATION_LOG_SCALE)


def _page_quality(meta: SourceMeta) -> float:
    checks = (
        meta.has_author,
        meta.has_date,
        meta.text_chars >= PAGE_MIN_CHARS,
        not meta.is_listing,
    )
    return sum(checks) / len(checks)


def component_scores(
    meta: SourceMeta, cfg: CredibilityConfig, now: datetime
) -> CredibilityComponents:
    """The five 0-1 components of a source's credibility (see the module docstring)."""
    tier = domain_tier(meta.domain, cfg)
    source_type = "preprint" if tier.preprint else meta.source_type.strip().lower()
    return CredibilityComponents(
        domain_tier=tier.score,
        source_type=SOURCE_TYPE_SCORES.get(source_type, UNKNOWN_SOURCE_TYPE_SCORE),
        recency=_recency(meta.published_at, now),
        citation_signal=_citation_signal(source_type, meta.citation_count),
        page_quality=_page_quality(meta),
    )


def combine(components: CredibilityComponents, weights: CredibilityWeights) -> float:
    """Weighted sum of the components."""
    return (
        weights.domain_tier * components.domain_tier
        + weights.source_type * components.source_type
        + weights.recency * components.recency
        + weights.citation_signal * components.citation_signal
        + weights.page_quality * components.page_quality
    )


def score_credibility(meta: SourceMeta, cfg: CredibilityConfig, now: datetime) -> float:
    """Credibility of one source in [0, 1], rounded to 4 decimal places."""
    return round(combine(component_scores(meta, cfg, now), cfg.weights), 4)

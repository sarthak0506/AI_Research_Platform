from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest
from app.core.config_files import ConfigError
from app.research.credibility import (
    CredibilityComponents,
    CredibilityConfig,
    SourceMeta,
    combine,
    component_scores,
    domain_tier,
    load_credibility,
    normalize_domain,
    score_credibility,
)

NOW = datetime(2026, 12, 15, tzinfo=UTC)

PAPER = SourceMeta(
    domain="www.nature.com",
    source_type="academic",
    published_at="2026-03-01",
    citation_count=5000,
    has_author=True,
    has_date=True,
    text_chars=12_000,
    is_listing=False,
)


@pytest.fixture(scope="module")
def cfg(repo_root: Path) -> CredibilityConfig:
    return load_credibility(repo_root / "config/credibility.yaml")


def test_all_ones_scores_1(cfg: CredibilityConfig) -> None:
    assert component_scores(PAPER, cfg, NOW) == CredibilityComponents(1.0, 1.0, 1.0, 1.0, 1.0)
    assert score_credibility(PAPER, cfg, NOW) == pytest.approx(1.0)
    assert combine(CredibilityComponents(1.0, 1.0, 1.0, 1.0, 1.0), cfg.weights) == pytest.approx(1)


def test_weights_sum_to_1(cfg: CredibilityConfig) -> None:
    w = cfg.weights
    assert (w.domain_tier, w.source_type, w.recency, w.citation_signal, w.page_quality) == (
        0.35,
        0.20,
        0.15,
        0.15,
        0.15,
    )
    assert sum(w.model_dump().values()) == pytest.approx(1.0)
    assert cfg.version == 1
    assert cfg.max_per_domain == 2


def test_example_score(cfg: CredibilityConfig) -> None:
    components = CredibilityComponents(
        domain_tier=1.0, source_type=0.8, recency=0.5, citation_signal=0.0, page_quality=1.0
    )
    assert combine(components, cfg.weights) == pytest.approx(0.735)


def test_tier1_wildcards(cfg: CredibilityConfig) -> None:
    for domain in (
        "labour.gov.in",  # *.gov.in
        "www.mospi.gov.in",
        "rbi.org.in",
        "www.rbi.org.in",  # a plain entry also covers its subdomains
        "data.worldbank.org",
        "ilo.org",
        "oecd.org",
        "imf.org",
        "bls.gov",  # *.gov
        "mit.edu",  # *.edu
        "iitb.ac.in",  # *.ac.in
        "who.int",
        "un.org",
        "nature.com",
        "science.org",
        "ARXIV.org.",  # case and trailing dot ignored
    ):
        match = domain_tier(domain, cfg)
        assert (match.tier, match.score) == ("tier1", 1.0), domain
    # the wildcard needs a real label boundary and at least one label in front
    for domain in ("gov.in", "notgov.in", "gov.in.example.com", "fakeedu", "un.org.evil.com"):
        assert domain_tier(domain, cfg).tier == "default", domain
        assert domain_tier(domain, cfg).score == 0.4


def test_tier2_default_and_low(cfg: CredibilityConfig) -> None:
    assert domain_tier("www.reuters.com", cfg).score == 0.7
    assert domain_tier("link.springer.com", cfg).score == 0.7
    assert domain_tier("someblog.example", cfg).score == 0.4
    assert domain_tier("www.quora.com", cfg).score == 0.1
    assert domain_tier("seo-tips.blogspot.com", cfg).score == 0.1


def test_preprint_flag_kept(cfg: CredibilityConfig) -> None:
    arxiv = domain_tier("export.arxiv.org", cfg)
    assert (arxiv.tier, arxiv.score, arxiv.preprint) == ("tier1", 1.0, True)
    assert not domain_tier("nature.com", cfg).preprint
    # a paper on a preprint-flagged domain is scored as a preprint, not a peer-reviewed paper
    paper = replace(PAPER, domain="arxiv.org", source_type="academic")
    parts = component_scores(paper, cfg, NOW)
    assert parts.domain_tier == 1.0
    assert parts.source_type == 0.7
    assert parts.citation_signal == 1.0  # still a paper: citations count


def test_source_type_scores(cfg: CredibilityConfig) -> None:
    site = "example.org"
    scores = {
        kind: component_scores(replace(PAPER, domain=site, source_type=kind), cfg, NOW).source_type
        for kind in ("academic", "preprint", "web", "something-else")
    }
    assert scores == {"academic": 1.0, "preprint": 0.7, "web": 0.5, "something-else": 0.5}


def test_recency_decays_from_2_to_10_years(cfg: CredibilityConfig) -> None:
    def recency(published_at: str | None) -> float:
        return component_scores(replace(PAPER, published_at=published_at), cfg, NOW).recency

    assert recency("2025-01-01") == 1.0
    assert recency("2024-12-15") == pytest.approx(1.0, abs=0.01)  # exactly 2 years
    assert recency("2020-12-15") == pytest.approx(0.6, abs=0.01)  # 6 years: halfway
    assert recency("2016-12-15") == pytest.approx(0.2, abs=0.01)
    assert recency("1990") == 0.2
    assert recency("2026") == 1.0  # year only
    assert recency("2026-05") == 1.0  # year and month
    assert recency("2025-06-01T10:00:00Z") == 1.0  # full timestamp
    assert recency("2030-01-01") == 1.0  # a future date is not penalised
    assert recency(None) == 0.5
    assert recency("unknown") == 0.5
    assert recency("2020-13-45") == 0.5


def test_citation_signal_is_log_scaled_and_papers_only(cfg: CredibilityConfig) -> None:
    def signal(count: int | None, source_type: str = "academic") -> float:
        meta = replace(PAPER, citation_count=count, source_type=source_type)
        return component_scores(meta, cfg, NOW).citation_signal

    assert signal(None) == 0.0
    assert signal(0) == 0.0
    assert signal(9) == pytest.approx(1 / 3)
    assert signal(99) == pytest.approx(2 / 3)
    assert signal(999) == pytest.approx(1.0)
    assert signal(10**6) == 1.0
    assert signal(500, "preprint") > 0
    assert signal(500, "web") == 0.0


def test_page_quality_is_mean_of_four_checks(cfg: CredibilityConfig) -> None:
    def quality(meta: SourceMeta) -> float:
        return component_scores(meta, cfg, NOW).page_quality

    assert quality(PAPER) == 1.0
    assert quality(replace(PAPER, has_author=False)) == 0.75
    assert quality(replace(PAPER, has_author=False, has_date=False)) == 0.5
    assert quality(replace(PAPER, text_chars=1999)) == 0.75
    assert quality(replace(PAPER, text_chars=2000)) == 1.0
    listing = replace(PAPER, is_listing=True, text_chars=100, has_author=False, has_date=False)
    assert quality(listing) == 0.0


def test_score_combines_components(cfg: CredibilityConfig) -> None:
    seo = SourceMeta(
        domain="www.quora.com",
        source_type="web",
        published_at=None,
        citation_count=None,
        has_author=False,
        has_date=False,
        text_chars=900,
        is_listing=True,
    )
    parts = component_scores(seo, cfg, NOW)
    assert parts == CredibilityComponents(0.1, 0.5, 0.5, 0.0, 0.0)
    assert score_credibility(seo, cfg, NOW) == pytest.approx(0.035 + 0.1 + 0.075)


def test_invalid_config_rejected(tmp_path: Path) -> None:
    bad_weights = tmp_path / "weights.yaml"
    bad_weights.write_text(
        "version: 1\nmax_per_domain: 2\n"
        "weights: {domain_tier: 0.5, source_type: 0.5, recency: 0.5, citation_signal: 0, "
        "page_quality: 0}\n"
        "domain_tiers: {default: 0.4, tiers: {}}\n"
    )
    with pytest.raises(ConfigError, match="sum to 1"):
        load_credibility(bad_weights)

    bad_pattern = tmp_path / "pattern.yaml"
    bad_pattern.write_text(
        "version: 1\nmax_per_domain: 2\n"
        "weights: {domain_tier: 0.35, source_type: 0.2, recency: 0.15, citation_signal: 0.15, "
        "page_quality: 0.15}\n"
        "domain_tiers: {default: 0.4, tiers: {tier1: {score: 1.0, domains: ['gov.*']}}}\n"
    )
    with pytest.raises(ConfigError, match="wildcard"):
        load_credibility(bad_pattern)


def test_normalize_domain() -> None:
    assert normalize_domain(" WWW.Example.COM.:443 ") == "example.com"
    assert normalize_domain("www2.example.com") == "www2.example.com"

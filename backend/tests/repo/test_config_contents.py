import re
from pathlib import Path
from typing import Any

import pytest
from app.core.config_files import env_references, load_yaml_config
from envfile import parse_env

ALIASES = {
    "planner",
    "extractor",
    "synthesizer",
    "writer",
    "verifier",
    "judge",
    "moderator",
    "rails_check",
}


def _example(repo_root: Path) -> dict[str, str]:
    return parse_env((repo_root / ".env.example").read_text())


def _llm(repo_root: Path) -> dict[str, Any]:
    return load_yaml_config(repo_root / "config" / "llm.yaml", _example(repo_root))


def test_llm_yaml_resolves_with_env_example(repo_root: Path) -> None:
    cfg = _llm(repo_root)
    env = _example(repo_root)
    assert cfg["models"]["large"]["id"] == env["LLM_MODEL_LARGE"]
    assert cfg["models"]["large"]["quota"]["rpm"] == 10
    assert cfg["models"]["fallback_1"]["drop_params"] == ["temperature"]
    assert cfg["models"]["fallback_2"]["price_usd_per_mtok"] == {"in": 0, "out": 0}
    assert "ollama" not in (repo_root / "config/llm.yaml").read_text().lower()


def test_aliases_use_defined_profiles(repo_root: Path) -> None:
    cfg = _llm(repo_root)
    assert set(cfg["aliases"]) == ALIASES
    for name, alias in cfg["aliases"].items():
        for profile in [alias["primary"], *alias["fallbacks"]]:
            assert profile in cfg["models"], f"{name} -> unknown profile {profile}"


def test_alias_params_match_spec(repo_root: Path) -> None:
    aliases = _llm(repo_root)["aliases"]
    writer = aliases["writer"]
    assert writer["params"] == {
        "reasoning_effort": "medium",
        "max_tokens": 4000,  # 2500 cut off Standard sections (live, 2026-12-15)
        "temperature": 0.4,
    }
    assert writer["timeout_s"] == 90
    # Spec §14 says 1200; raised to 2000 after the live run of 2026-12-15, where Gemma and
    # gpt-oss-20b hit the cap (reasoning tokens count) and returned truncated JSON. See
    # docs/plan/open-questions.md #22.
    assert aliases["extractor"]["params"]["max_tokens"] == 2000
    from app.agents.summarize_agent import EXTRACTOR_MAX_OUT

    assert EXTRACTOR_MAX_OUT == 2000  # the budget estimate uses the same output allowance
    assert aliases["extractor"]["params"]["temperature"] == 0
    assert aliases["moderator"]["params"]["max_tokens"] == 300


def test_config_files_contain_no_model_ids(repo_root: Path) -> None:
    model_like = re.compile(
        r"gpt-oss|gpt-\d|qwen|\bllama|groq/|ollama/|openai/|gemini/|gemma-\d", re.IGNORECASE
    )
    for path in sorted((repo_root / "config").glob("*.yaml")):
        assert not model_like.search(path.read_text()), f"model ID hard-coded in {path.name}"


def test_config_references_exist_in_env_example(repo_root: Path) -> None:
    keys = set(_example(repo_root))
    for path in sorted((repo_root / "config").glob("*.yaml")):
        assert env_references(path) <= keys, f"{path.name}: {env_references(path) - keys}"


MODES = {
    "quick": (3, (6, 0), 12, (0, 1), "disabled", 1, (40000, 60000), (10, 15), 300),
    "standard": (5, (12, 2), 30, (1, 2), "optional", 2, (110000, 150000), (20, 30), 900),
    "deep": (8, (24, 4), 60, (2, 2), "enabled_by_default", 3, (250000, 320000), (40, 60), 2400),
}


@pytest.mark.parametrize(("mode", "expected"), MODES.items())
def test_research_modes_match_spec(repo_root: Path, mode: str, expected: tuple[Any, ...]) -> None:
    cfg = load_yaml_config(repo_root / "config" / "research_modes.yaml", _example(repo_root))
    assert cfg["version"] == 1
    m = cfg["modes"][mode]
    actual = (
        m["sub_questions"],
        (m["sources"]["initial_cap"], m["sources"]["extra_for_gaps"]),
        m["max_pages_fetched"],
        (m["loops"]["verify_to_search"], m["loops"]["verify_to_writer"]),
        m["plan_approval"],
        m["judge_calls"],
        (m["tokens"]["typical"], m["tokens"]["hard_cap"]),
        (m["llm_calls"]["typical"], m["llm_calls"]["hard_cap"]),
        m["wall_clock_limit_s"],
    )
    assert actual == expected


def test_env_example_has_no_inline_comment_after_an_empty_value() -> None:
    """Docker Compose reads ``KEY=   # note`` as the value "# note" (seen 2026-12-15: the comment
    went out as the OpenAlex key and as an NLI model revision). Comments go on their own line."""
    text = (Path(__file__).resolve().parents[3] / ".env.example").read_text(encoding="utf-8")
    bad = re.findall(r"^([A-Z0-9_]+)=[ \t]+#", text, re.M)
    assert bad == []


def test_evaluation_config_matches_spec(repo_root: Path) -> None:
    """spec §17.3: the weights, caps and bands of the overall score."""
    from app.evaluation.config import load_evaluation_config
    from app.workflows.config import load_modes

    cfg = load_evaluation_config(repo_root / "config" / "evaluation.yaml")
    assert cfg.weights == {
        "G": 0.25,
        "C": 0.15,
        "F": 0.10,
        "K": 0.12,
        "Q": 0.10,
        "R": 0.10,
        "H": 0.10,
        "D": 0.08,
    }
    assert (cfg.caps.low_grounding_below, cfg.caps.low_grounding_cap) == (0.6, 59)
    assert cfg.caps.fabricated_citation_cap == 40
    assert (cfg.bands.excellent, cfg.bands.good, cfg.bands.fair) == (85, 70, 60)
    assert cfg.eligibility.min_grounding == 0.8
    assert cfg.judge.alias == "judge"
    modes = load_modes(str(repo_root / "config" / "research_modes.yaml"))
    assert {m: modes[m].judge_calls for m in modes} == {"quick": 1, "standard": 2, "deep": 3}


def test_cache_config_matches_spec(repo_root: Path) -> None:
    """spec §14.4: near misses are logged below the hit threshold; volatile words are listed."""
    from app.cache.keys import load_cache_config
    from app.core.settings import Settings

    cfg = load_cache_config(repo_root / "config" / "cache.yaml")
    hit = Settings.model_fields["CACHE_HIT_THRESHOLD"].default
    assert hit == 0.93
    assert 0 < cfg.near_miss_threshold < hit
    assert cfg.top_k == 5
    assert {"latest", "price", "news"} <= set(cfg.freshness.volatile)
    assert not set(cfg.freshness.volatile) & set(cfg.freshness.static)

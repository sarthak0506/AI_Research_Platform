from pathlib import Path

import pytest
from app.core.config_files import ConfigError
from app.llm.aliases import (
    AliasDisabled,
    AliasOverride,
    LlmConfig,
    load_llm_config,
    model_config_hash,
    resolve_alias,
)
from envfile import parse_env


@pytest.fixture
def env(repo_root: Path) -> dict[str, str]:
    return parse_env((repo_root / ".env.example").read_text())


@pytest.fixture
def config(repo_root: Path, env: dict[str, str]) -> LlmConfig:
    return load_llm_config(repo_root / "config/llm.yaml", env)


def test_model_ids_and_quotas_come_from_env(config: LlmConfig, env: dict[str, str]) -> None:
    assert config.models["large"].id == env["LLM_MODEL_LARGE"]
    assert config.models["large"].quota == {"rpm": 10, "rpd": 100, "tpm": 8000, "tpd": 200000}
    assert config.models["fallback_1"].id == env["LLM_MODEL_FALLBACK_1"]
    assert config.models["fallback_1"].quota == {"rpm": 30, "rpd": 300, "tpd": 300000}
    assert config.models["fallback_2"].id == env["LLM_MODEL_FALLBACK_2"]


def test_writer_params(config: LlmConfig) -> None:
    writer = resolve_alias(config, "writer")
    assert writer.params == {"temperature": 0.4, "reasoning_effort": "medium", "max_tokens": 2500}
    assert writer.timeout_s == 90


def test_defaults_apply(config: LlmConfig) -> None:
    planner = resolve_alias(config, "planner")
    assert planner.params["temperature"] == 0.2
    assert planner.timeout_s == 60
    assert "structured" not in planner.params


def test_chain_order_and_local_timeout(config: LlmConfig) -> None:
    moderator = resolve_alias(config, "moderator")
    assert [p.name for p in moderator.chain] == ["moderation", "fallback_1", "fallback_2"]
    planner = resolve_alias(config, "planner")
    assert [planner.timeout_for(p) for p in planner.chain] == [60, 60, 120]


def test_profile_adapts_params_it_rejects(config: LlmConfig) -> None:
    writer = resolve_alias(config, "writer")
    openai = config.models["fallback_1"].adapt_params(writer.params)
    assert openai == {"reasoning_effort": "medium", "max_completion_tokens": 2500}
    gemma = config.models["fallback_2"].adapt_params(writer.params)
    assert gemma == {"temperature": 0.4, "max_tokens": 2500}


def test_override_switches_primary(config: LlmConfig) -> None:
    resolved = resolve_alias(config, "planner", {"planner": AliasOverride(primary="small")})
    assert [p.name for p in resolved.chain] == ["small", "fallback_1", "fallback_2"]


def test_override_with_unknown_profile_rejected(config: LlmConfig) -> None:
    with pytest.raises(ConfigError, match="unknown profile"):
        resolve_alias(config, "planner", {"planner": AliasOverride(primary="groq/some-raw-id")})


def test_disabled_alias_raises(config: LlmConfig) -> None:
    with pytest.raises(AliasDisabled):
        resolve_alias(config, "judge", {"judge": AliasOverride(enabled=False)})


def test_unknown_alias_raises(config: LlmConfig) -> None:
    with pytest.raises(KeyError):
        resolve_alias(config, "nope")


def test_model_config_hash_changes_with_env(repo_root: Path, env: dict[str, str]) -> None:
    path = repo_root / "config/llm.yaml"
    first = model_config_hash(load_llm_config(path, env))
    assert first == model_config_hash(load_llm_config(path, env))
    changed = model_config_hash(load_llm_config(path, {**env, "LLM_MODEL_LARGE": "groq/other"}))
    assert changed != first


def test_alias_naming_unknown_profile_is_config_error(tmp_path: Path) -> None:
    bad = tmp_path / "llm.yaml"
    bad.write_text("version: 3\nmodels: {a: {id: x}}\naliases: {p: {primary: missing}}\n")
    with pytest.raises(ConfigError, match="unknown profile"):
        load_llm_config(bad, {})

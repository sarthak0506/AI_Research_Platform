import re
from pathlib import Path

from envfile import parse_env

PLACEHOLDER = re.compile(r"^(__GENERATE(:[A-Za-z0-9_-]+)?__|__FROM_[A-Z0-9_]+__)$")
SECRET_SUFFIXES = ("_KEY", "_SECRET", "_PASSWORD", "_TOKEN", "_SALT")


def _example(repo_root: Path) -> dict[str, str]:
    return parse_env((repo_root / ".env.example").read_text())


def test_env_example_parses_and_has_core_keys(repo_root: Path) -> None:
    env = _example(repo_root)
    assert env["COMPOSE_PROJECT_NAME"] == "researchos"
    assert env["COMPOSE_PROFILES"] == "core"
    assert env["GATEWAY_BASE_URL"] == "http://gateway:8080/v1"
    assert env["GATEWAY_API_KEY"] == "__GENERATE:sk-bf-__"


def test_env_example_secret_values_are_placeholders(repo_root: Path) -> None:
    leaks = [
        key
        for key, value in _example(repo_root).items()
        if key.endswith(SECRET_SUFFIXES) and value and not PLACEHOLDER.match(value)
    ]
    assert leaks == [], f"real-looking values in .env.example: {leaks}"


def test_model_ids_only_in_llm_model_vars(repo_root: Path) -> None:
    model_like = re.compile(r"gpt-oss|qwen|\bllama", re.IGNORECASE)
    misplaced = [
        key
        for key, value in _example(repo_root).items()
        if model_like.search(value)
        and not key.startswith("LLM_MODEL_")
        and not re.fullmatch(r"SEC_[A-Z]+_MODEL", key)
    ]
    assert misplaced == []

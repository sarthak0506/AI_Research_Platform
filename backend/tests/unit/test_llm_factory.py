from pathlib import Path
from typing import Any

import httpx
from app.core.settings import Settings
from app.llm.aliases import resolve_alias
from app.llm.factory import build_llm_client
from envfile import parse_env
from pydantic import SecretStr


def test_factory_builds_client_from_repo_config(repo_root: Path) -> None:
    env = parse_env((repo_root / ".env.example").read_text())
    settings = Settings(
        LLM_CONFIG_PATH=str(repo_root / "config/llm.yaml"), GATEWAY_API_KEY=SecretStr("sk-bf-test")
    )
    valkey: Any = object()  # not touched while building
    client = build_llm_client(settings, valkey, httpx.AsyncClient(), env=env)
    planner = resolve_alias(client.config, "planner")
    assert [p.id for p in planner.chain] == [
        env["LLM_MODEL_LARGE"],
        env["LLM_MODEL_FALLBACK_1"],
        env["LLM_MODEL_FALLBACK_2"],
    ]
    assert client.api_key == "sk-bf-test"  # pragma: allowlist secret

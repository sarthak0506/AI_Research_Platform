import json
from pathlib import Path
from typing import Any

import yaml
from envfile import parse_env


def _config(repo_root: Path) -> dict[str, Any]:
    data = json.loads((repo_root / "infrastructure/gateway/bifrost/config.json").read_text())
    assert isinstance(data, dict)
    return data


def _env_example(repo_root: Path) -> dict[str, str]:
    return parse_env((repo_root / ".env.example").read_text())


def _secret_values(cfg: dict[str, Any]) -> list[str]:
    values = [k["value"] for p in cfg["providers"].values() for k in p["keys"]]
    values += [vk["value"] for vk in cfg["governance"]["virtual_keys"]]
    auth = cfg["governance"]["auth_config"]
    values += [auth["admin_username"], auth["admin_password"]]
    return values


def test_gateway_config_has_no_literal_secrets(repo_root: Path) -> None:
    assert all(v.startswith("env.") for v in _secret_values(_config(repo_root)))


def test_gateway_env_refs_exist_in_env_example(repo_root: Path) -> None:
    names = {v.removeprefix("env.") for v in _secret_values(_config(repo_root))}
    assert names <= set(_env_example(repo_root))


def test_gateway_config_file_is_source_of_truth_and_enforces_auth(repo_root: Path) -> None:
    # Bifrost v2.9.1 needs its config store for virtual keys; config.json stays authoritative.
    cfg = _config(repo_root)
    assert cfg["source_of_truth"] == "config.json"
    assert cfg["config_store"] == {
        "enabled": True,
        "type": "sqlite",
        "config": {"path": "/app/data/config.db"},
    }
    assert cfg["client"]["enforce_auth_on_inference"] is True
    assert cfg["client"]["disable_content_logging"] is True
    auth = cfg["governance"]["auth_config"]
    assert auth["is_enabled"] is True
    assert auth["disable_auth_on_inference"] is True  # inference uses virtual keys instead


def test_gateway_config_has_no_model_ids(repo_root: Path) -> None:
    cfg = _config(repo_root)
    lists = [k["models"] for p in cfg["providers"].values() for k in p["keys"]]
    lists += [
        pc["allowed_models"]
        for vk in cfg["governance"]["virtual_keys"]
        for pc in vk["provider_configs"]
    ]
    assert all(models == ["*"] for models in lists)


def test_gateway_retries_match_spec(repo_root: Path) -> None:
    net = _config(repo_root)["providers"]["groq"]["network_config"]
    assert (net["max_retries"], net["retry_backoff_initial"], net["retry_backoff_max"]) == (
        2,
        1000,
        8000,
    )


def test_allowed_origins_match_admin_port(repo_root: Path) -> None:
    port = _env_example(repo_root)["GATEWAY_ADMIN_PORT"]
    expected = [f"http://127.0.0.1:{port}", f"http://localhost:{port}"]
    assert _config(repo_root)["client"]["allowed_origins"] == expected


def test_only_gateway_receives_provider_keys(repo_root: Path) -> None:
    services = yaml.safe_load((repo_root / "docker-compose.yml").read_text())["services"]
    for key in ("LLM_API_KEY", "FALLBACK_1_API_KEY", "FALLBACK_2_API_KEY"):
        holders = [n for n, s in services.items() if key in (s.get("environment") or {})]
        assert holders == ["gateway"], key


def test_three_providers_and_virtual_key_allows_them(repo_root: Path) -> None:
    config = _config(repo_root)
    providers = config["providers"]
    assert set(providers) == {"groq", "openai", "gemini"}
    keys = {name: p["keys"][0]["value"] for name, p in providers.items()}
    assert keys == {
        "groq": "env.LLM_API_KEY",
        "openai": "env.FALLBACK_1_API_KEY",
        "gemini": "env.FALLBACK_2_API_KEY",
    }
    allowed = {c["provider"] for c in config["governance"]["virtual_keys"][0]["provider_configs"]}
    assert allowed == {"groq", "openai", "gemini"}

import re
from pathlib import Path
from typing import Any

import pytest
import yaml
from envfile import parse_env


def _compose(repo_root: Path) -> dict[str, Any]:
    data = yaml.safe_load((repo_root / "docker-compose.yml").read_text())
    assert isinstance(data, dict)
    return data


def _services(repo_root: Path) -> dict[str, dict[str, Any]]:
    services = _compose(repo_root)["services"]
    assert isinstance(services, dict)
    return services


def test_no_service_loads_the_env_file(repo_root: Path) -> None:
    assert [n for n, s in _services(repo_root).items() if "env_file" in s] == []


def test_images_are_pinned_by_digest(repo_root: Path) -> None:
    # Third-party images only: services with a `build` section are our own images.
    unpinned = [
        n
        for n, s in _services(repo_root).items()
        if "build" not in s and "@sha256:" not in s.get("image", "")
    ]
    assert unpinned == []


@pytest.mark.parametrize(
    "dockerfile", ["backend/Dockerfile", "ml-service/Dockerfile", "frontend/Dockerfile"]
)
def test_dockerfile_base_images_are_pinned(repo_root: Path, dockerfile: str) -> None:
    stages: set[str] = set()
    for line in (repo_root / dockerfile).read_text().splitlines():
        if not line.startswith("FROM "):
            continue
        parts = line.split()
        if parts[1] not in stages:  # an external image, not an earlier build stage
            assert "@sha256:" in parts[1], line
        if len(parts) >= 4 and parts[2].upper() == "AS":
            stages.add(parts[3])


def test_dockerignore_excludes_env(repo_root: Path) -> None:
    lines = (repo_root / ".dockerignore").read_text().splitlines()
    assert ".env" in lines


def test_datastores_are_not_published(repo_root: Path) -> None:
    services = _services(repo_root)
    assert "ports" not in services["postgres"]
    assert "ports" not in services["valkey"]


def test_published_ports_bind_to_localhost(repo_root: Path) -> None:
    for name, service in _services(repo_root).items():
        for port in service.get("ports", []):
            assert str(port).startswith("127.0.0.1:"), f"{name} publishes {port} beyond localhost"


def test_backend_network_is_internal(repo_root: Path) -> None:
    assert _compose(repo_root)["networks"]["backend"]["internal"] is True


def test_long_running_services_have_healthchecks(repo_root: Path) -> None:
    services = _services(repo_root).items()
    missing = [n for n, s in services if s.get("restart") != "no" and "healthcheck" not in s]
    assert missing == []


def test_compose_variables_exist_in_env_example(repo_root: Path) -> None:
    text = (repo_root / "docker-compose.yml").read_text()
    used = set(re.findall(r"\$\{([A-Z][A-Z0-9_]*)", text))
    keys = set(parse_env((repo_root / ".env.example").read_text()))
    assert used - keys == set()


def test_services_are_in_core_profile(repo_root: Path) -> None:
    # The test runner is the only service outside `core` (profile `test`, `make integration`).
    services = _services(repo_root).items()
    missing = [n for n, s in services if not {"core", "test"} & set(s.get("profiles", []))]
    assert missing == []


def test_egress_members_match_spec(repo_root: Path) -> None:
    """Only these services may reach the internet (spec §20.2)."""
    members = {n for n, s in _services(repo_root).items() if "egress" in s.get("networks", [])}
    assert members == {"worker", "gateway", "searxng", "models-init"}


def test_ml_service_is_offline_and_internal(repo_root: Path) -> None:
    ml = _services(repo_root)["ml-service"]
    assert ml["networks"] == ["backend"]
    assert ml["environment"]["MODELS_OFFLINE"] == "1"
    assert ml["environment"]["HF_HUB_OFFLINE"] == "1"
    assert "hf-cache:/models:ro" in ml["volumes"]


def test_frontend_port_binds_localhost(repo_root: Path) -> None:
    """The UI is published on 127.0.0.1 only, runs read-only, and reaches nothing but the API."""
    frontend = _services(repo_root)["frontend"]
    assert frontend["ports"] == ["127.0.0.1:${FRONTEND_PORT}:8080"]
    assert set(frontend["networks"]) == {"web"}
    assert frontend["read_only"] is True


def test_api_trusts_forwarded_ip_only_from_the_ui_proxy(repo_root: Path) -> None:
    services = _services(repo_root)
    command = services["api"]["command"]
    proxy_ip = services["frontend"]["networks"]["web"]["ipv4_address"]
    assert "--proxy-headers" in command
    assert f"--forwarded-allow-ips={proxy_ip}" in command
    assert "*" not in proxy_ip

import re
from pathlib import Path
from typing import Any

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
    unpinned = [n for n, s in _services(repo_root).items() if "@sha256:" not in s.get("image", "")]
    assert unpinned == []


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
    assert [n for n, s in _services(repo_root).items() if "healthcheck" not in s] == []


def test_compose_variables_exist_in_env_example(repo_root: Path) -> None:
    text = (repo_root / "docker-compose.yml").read_text()
    used = set(re.findall(r"\$\{([A-Z][A-Z0-9_]*)", text))
    keys = set(parse_env((repo_root / ".env.example").read_text()))
    assert used - keys == set()


def test_services_are_in_core_profile(repo_root: Path) -> None:
    assert [n for n, s in _services(repo_root).items() if "core" not in s.get("profiles", [])] == []

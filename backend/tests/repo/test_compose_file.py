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
    internal = ["postgres", "valkey", "clickhouse", "minio", "langfuse-valkey", "langfuse-worker"]
    assert [name for name in internal if "ports" in services[name]] == []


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


OBSERVABILITY = {
    "langfuse-db-init",
    "clickhouse",
    "minio",
    "langfuse-valkey",
    "langfuse-worker",
    "langfuse-web",
    "prometheus",
    "grafana",
}


def test_every_service_is_in_core_or_observability(repo_root: Path) -> None:
    """core: the app; observability: Langfuse, Prometheus, Grafana; full: both; test: the runner."""
    for name, service in _services(repo_root).items():
        profiles = set(service.get("profiles", []))
        if name == "tests":
            assert profiles == {"test"}
        elif name in OBSERVABILITY:
            assert profiles == {"observability", "full"}, name
        else:
            assert profiles == {"core", "full"}, name


def test_observability_network_is_internal(repo_root: Path) -> None:
    networks = _compose(repo_root)["networks"]
    assert networks["observability"]["internal"] is True
    services = _services(repo_root)
    published = {n for n, s in services.items() if "obs-edge" in s.get("networks", [])}
    assert published == {"langfuse-web", "prometheus", "grafana"}  # the three UIs only


def test_observability_uis_bind_localhost(repo_root: Path) -> None:
    services = _services(repo_root)
    for name in ("langfuse-web", "prometheus", "grafana"):
        assert [str(p).split(":")[0] for p in services[name]["ports"]] == ["127.0.0.1"], name


def test_langfuse_valkey_never_evicts(repo_root: Path) -> None:
    command = _services(repo_root)["langfuse-valkey"]["command"]
    assert command[command.index("--maxmemory-policy") + 1] == "noeviction"


def test_app_valkey_keeps_volatile_lru(repo_root: Path) -> None:
    conf = (repo_root / "infrastructure/valkey/valkey.conf").read_text()
    assert "maxmemory-policy volatile-lru" in conf


def test_langfuse_phones_home_off_and_signup_closed(repo_root: Path) -> None:
    services = _services(repo_root)
    web = services["langfuse-web"]["environment"]
    assert services["langfuse-worker"]["environment"]["TELEMETRY_ENABLED"] == "false"
    assert web["TELEMETRY_ENABLED"] == "false"
    assert web["AUTH_DISABLE_SIGNUP"] == "true"
    grafana = services["grafana"]["environment"]
    assert grafana["GF_USERS_ALLOW_SIGN_UP"] == "false"
    assert grafana["GF_ANALYTICS_REPORTING_ENABLED"] == "false"


def test_langfuse_uses_its_own_database_role(repo_root: Path) -> None:
    env = _services(repo_root)["langfuse-worker"]["environment"]
    assert env["DATABASE_URL"].startswith("postgresql://langfuse:")
    script = (repo_root / "infrastructure/postgres/langfuse-db.sh").read_text()
    assert "%L" in script  # the password is quoted by format(), never pasted into SQL


def test_tracing_is_off_and_masked_by_default(repo_root: Path) -> None:
    example = parse_env((repo_root / ".env.example").read_text())
    assert example["TRACING_ENABLED"] == "false"
    assert example["LANGFUSE_MASK_CONTENT"] == "true"
    worker = _services(repo_root)["worker"]["environment"]
    assert worker["LANGFUSE_MASK_CONTENT"] == "${LANGFUSE_MASK_CONTENT}"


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


def _ci_overlay(repo_root: Path) -> dict[str, Any]:
    class Loader(yaml.SafeLoader):
        pass

    # Compose merge tags (!reset, !override): read their value as plain YAML
    for tag in ("!reset", "!override"):
        Loader.add_constructor(tag, lambda loader, node: loader.construct_sequence(node))
    data = yaml.load((repo_root / "docker-compose.ci.yml").read_text(), Loader=Loader)  # noqa: S506
    assert isinstance(data, dict)
    return data


def test_e2e_overlay_replaces_only_the_gateway_and_worker(repo_root: Path) -> None:
    """The e2e stack is the real stack except for the LLM and the web, and cannot reach the web."""
    services = _ci_overlay(repo_root)["services"]
    assert set(services) == {"gateway", "worker"}
    assert services["gateway"]["networks"] == ["backend"]
    assert services["worker"]["networks"] == ["backend"]
    assert services["gateway"]["ports"] == []


def test_e2e_overlay_cannot_delete_the_shared_model_cache(repo_root: Path) -> None:
    """`make e2e-down` runs `down -v`: the model cache it shares must be external."""
    assert _ci_overlay(repo_root)["volumes"]["hf-cache"]["external"] is True


def test_stub_gateway_never_ships_in_the_runtime_image(repo_root: Path) -> None:
    dockerfile = (repo_root / "backend" / "Dockerfile").read_text()
    runtime = dockerfile[dockerfile.index("AS runtime") :]
    assert "tests" not in runtime.split("\nFROM ")[0]


def test_metrics_endpoint_not_published(repo_root: Path) -> None:
    """api and worker serve /metrics on 9100 inside the network only."""
    services = _services(repo_root)
    for name in ("api", "worker"):
        assert services[name]["environment"]["METRICS_PORT"] == "9100"
    published = [str(p) for s in services.values() for p in s.get("ports", [])]
    assert not [p for p in published if p.endswith(":9100")]

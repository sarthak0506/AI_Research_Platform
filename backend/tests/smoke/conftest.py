"""Helpers for smoke tests that run against the live Compose stack (`make up` first)."""

import json
import subprocess
from collections.abc import Callable, Mapping
from pathlib import Path

import pytest
from envfile import parse_env

REPO_ROOT = Path(__file__).resolve().parents[3]


def compose(*args: str, env: Mapping[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["docker", "compose", *args],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
        env=None if env is None else dict(env),
    )


def compose_exec(
    service: str, *cmd: str, env: Mapping[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    flags: list[str] = []
    for key, value in (env or {}).items():
        flags += ["-e", f"{key}={value}"]
    return compose("exec", "-T", *flags, service, *cmd)


def project_name() -> str:
    # Output contains interpolated secrets: parse it, never print it.
    result = compose("config", "--format", "json")
    assert result.returncode == 0, "docker compose config failed"
    name = json.loads(result.stdout)["name"]
    assert isinstance(name, str)
    return name


@pytest.fixture(scope="session")
def dotenv() -> dict[str, str]:
    path = REPO_ROOT / ".env"
    if not path.exists():
        pytest.fail(".env not found: run `make setup` first")
    return parse_env(path.read_text())


@pytest.fixture(scope="session")
def require() -> Callable[[str], None]:
    result = compose("ps", "--status", "running", "--services")
    running = set(result.stdout.split())

    def _require(service: str) -> None:
        if service not in running:
            pytest.fail(f"{service} is not running: run `make up` first")

    return _require

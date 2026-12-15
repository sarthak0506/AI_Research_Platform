"""The prod-like overlay (docker-compose.prod.yml, spec §23.1): every secret a core service reads
arrives as a file, never as an environment variable; docs and sign-up are off; backups stay out
of git."""

import re
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

SECRET_NAME = re.compile(r"(PASSWORD|SECRET|API_KEY|PUBLIC_KEY|SERVICE_TOKEN)$")


class _ComposeLoader(yaml.SafeLoader):
    """Reads Compose's `!reset` / `!override` tags (merge directives for override files)."""


def _tagged(loader: yaml.SafeLoader, node: yaml.Node) -> Any:
    if isinstance(node, yaml.MappingNode):
        return {"__tag__": node.tag, **loader.construct_mapping(node)}
    if isinstance(node, yaml.SequenceNode):
        return loader.construct_sequence(node)
    return {"__tag__": node.tag, "value": loader.construct_scalar(node)}  # type: ignore[arg-type]


_ComposeLoader.add_constructor("!reset", _tagged)
_ComposeLoader.add_constructor("!override", _tagged)


def _load(path: Path) -> dict[str, Any]:
    data = yaml.load(path.read_text(), Loader=_ComposeLoader)  # noqa: S506 (a SafeLoader subclass)
    assert isinstance(data, dict)
    return data


def _is_reset(value: Any) -> bool:
    return isinstance(value, dict) and value.get("__tag__") == "!reset"


def _core_secrets(repo_root: Path) -> dict[str, list[str]]:
    base = _load(repo_root / "docker-compose.yml")["services"]
    return {
        name: [k for k in (svc.get("environment") or {}) if SECRET_NAME.search(k)]
        for name, svc in base.items()
        if "core" in svc.get("profiles", [])
    }


def test_every_core_secret_becomes_a_file(repo_root: Path) -> None:
    prod = _load(repo_root / "docker-compose.prod.yml")
    defined = prod["secrets"]
    for service, names in _core_secrets(repo_root).items():
        if not names:
            continue
        overlay = prod["services"][service]
        env = overlay.get("environment") or {}
        for name in names:
            assert _is_reset(env.get(name)), f"{service}: {name} still in the environment"
            assert name in overlay["secrets"], f"{service}: {name} not mounted as a secret"
            assert defined[name] == {"environment": name}


def test_no_secret_value_is_set_in_the_overlay(repo_root: Path) -> None:
    prod = _load(repo_root / "docker-compose.prod.yml")
    for service, overlay in prod["services"].items():
        for key, value in (overlay.get("environment") or {}).items():
            if SECRET_NAME.search(key):
                assert _is_reset(value), f"{service}: {key}"


def test_api_runs_prod_like_without_docs_or_sign_up(repo_root: Path) -> None:
    api = _load(repo_root / "docker-compose.prod.yml")["services"]["api"]["environment"]
    assert api["APP_ENV"] == "prod_like"
    assert api["API_DOCS_ENABLED"] == "false"
    assert api["REGISTRATION_ENABLED"] == "false"
    assert api["SECRETS_DIR"] == "/run/secrets"


def test_prod_like_is_its_own_project(repo_root: Path) -> None:
    makefile = (repo_root / "Makefile").read_text()
    line = next(x for x in makefile.splitlines() if "-p researchos-prod" in x)
    assert "-f docker-compose.prod.yml" in line
    volume = _load(repo_root / "docker-compose.prod.yml")["volumes"]["hf-cache"]
    assert volume["external"] is True  # `down -v` there never deletes the dev model cache


@pytest.mark.parametrize(
    "path",
    [
        "backups/20261216T000000Z/postgres.dump",
        "backend/.cov/unit",
        "security-evaluation/.state/sec.env",
    ],
)
def test_backups_and_working_data_are_ignored(repo_root: Path, path: str) -> None:
    ignored = subprocess.run(["git", "check-ignore", "-q", path], cwd=repo_root, check=False)
    assert ignored.returncode == 0, f"{path} is not git-ignored"

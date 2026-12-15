"""The security evaluation stack (infrastructure/compose/security.yml) stays isolated: its own
project, one internal network, no published ports, no LLM or main-stack secret (spec §16.5)."""

import re
from pathlib import Path
from typing import Any

import yaml
from security_env import FIXED, GENERATED, SHARED

SECURITY = "infrastructure/compose/security.yml"
# set by the Makefile for each run, not taken from any env file
MAKEFILE_VARS = {
    "SEC_UID",
    "SEC_GID",
    "APP_VERSION",
    "SEC_GATEWAY_MODE",
    "SEC_DATASET_VERSION",
    "SEC_WITH_PYRIT",
    "SEC_HF_CACHE_VOLUME",
}


def _load(repo_root: Path, name: str) -> dict[str, Any]:
    data = yaml.safe_load((repo_root / name).read_text())
    assert isinstance(data, dict)
    return data


def _sec(repo_root: Path) -> dict[str, Any]:
    return _load(repo_root, SECURITY)


def _networks(service: dict[str, Any]) -> list[str]:
    nets = service.get("networks", [])
    return list(nets) if isinstance(nets, list) else list(nets.keys())


def test_security_stack_is_its_own_project(repo_root: Path) -> None:
    assert _sec(repo_root)["name"] == "researchos-sec"
    assert _load(repo_root, "docker-compose.yml")["name"] == "researchos"


def test_security_project_shares_no_network_or_volume_with_main(repo_root: Path) -> None:
    sec = _sec(repo_root)
    # A network or volume is shared only through `external` or an explicit `name`.
    for net in sec["networks"].values():
        assert not (net or {}).get("external")
        assert "name" not in (net or {})
    shared = {k: v for k, v in sec["volumes"].items() if (v or {}).get("external")}
    assert list(shared) == ["hf-cache"]  # the model cache, read-only by sec-ml-service only
    mounts = [
        (name, m)
        for name, svc in sec["services"].items()
        for m in svc.get("volumes", [])
        if str(m).startswith("hf-cache:")
    ]
    assert mounts == [("sec-ml-service", "hf-cache:/models:ro")]


def test_sec_internal_is_the_only_network_and_internal(repo_root: Path) -> None:
    sec = _sec(repo_root)
    assert sec["networks"] == {"sec-internal": {"internal": True}}
    for name, svc in sec["services"].items():
        assert _networks(svc) == ["sec-internal"], name
        assert "network_mode" not in svc, name


def test_no_published_ports_in_security_stack(repo_root: Path) -> None:
    for name, svc in _sec(repo_root)["services"].items():
        assert "ports" not in svc, name
        assert "expose" not in svc, name


def test_no_llm_or_main_stack_secret_in_security_stack(repo_root: Path) -> None:
    text = (repo_root / SECURITY).read_text()
    for forbidden in (
        "LLM_API_KEY",
        "FALLBACK_1_API_KEY",
        "FALLBACK_2_API_KEY",
        "GATEWAY_API_KEY",
        "INTERNAL_SERVICE_TOKEN",
        "LANGFUSE",
        "INITIAL_ADMIN",
        "GROQ",
        "OPENAI",
        "env_file",
    ):
        assert forbidden not in text, forbidden
    services = _sec(repo_root)["services"]
    assert "gateway" not in " ".join(services)  # no LLM gateway at all


def test_every_variable_comes_from_the_generated_env_file(repo_root: Path) -> None:
    text = (repo_root / SECURITY).read_text()
    used = set(re.findall(r"(?<!\$)\$\{([A-Z0-9_]+)", text))
    known = set(SHARED) | set(GENERATED) | set(FIXED) | MAKEFILE_VARS
    assert used - known == set()


def test_security_api_runs_as_security_eval(repo_root: Path) -> None:
    api = _sec(repo_root)["services"]["sec-api"]["environment"]
    assert api["APP_ENV"] == "security_eval"
    assert api["POSTGRES_HOST"] == "sec-postgres"
    assert api["ML_SERVICE_URL"] == "http://sec-ml-service:8100"


def test_runner_starts_only_on_demand_and_cannot_escalate(repo_root: Path) -> None:
    runner = _sec(repo_root)["services"]["pyrit-runner"]
    assert runner["profiles"] == ["runner"]
    assert runner["read_only"] is True
    assert runner["cap_drop"] == ["ALL"]
    assert "../../security-evaluation/datasets:/suite/datasets:ro" in runner["volumes"]


def test_results_schema_copy_matches_backend(repo_root: Path) -> None:
    backend = (repo_root / "backend/app/security/results.py").read_bytes()
    runner = (repo_root / "security-evaluation/pyrit_suite/schemas.py").read_bytes()
    assert runner == backend, "copy backend/app/security/results.py to pyrit_suite/schemas.py"

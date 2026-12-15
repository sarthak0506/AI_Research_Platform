"""GitHub Actions rules (spec §21): Actions pinned to full commit SHAs, scanner images pinned by
digest, minimal permissions, no LLM key outside the manual eval workflow, Dependabot on every
project."""

import re
from pathlib import Path
from typing import Any

import pytest
import yaml

WORKFLOWS = ".github/workflows"
SHA_PIN = re.compile(r"^[\w.-]+/[\w.-]+(/[\w./-]+)?@[0-9a-f]{40}$")
# write scopes a job may ask for, and the only workflow allowed each one
ALLOWED_WRITES = {"security-events": "security.yml", "packages": "images.yml"}


def _workflows(repo_root: Path) -> dict[str, dict[str, Any]]:
    out = {}
    for path in sorted((repo_root / WORKFLOWS).glob("*.yml")):
        data = yaml.safe_load(path.read_text())
        assert isinstance(data, dict)
        out[path.name] = data
    assert {"ci.yml", "security.yml", "images.yml", "eval.yml"} <= set(out)
    return out


def _triggers(workflow: dict[str, Any]) -> Any:
    return workflow.get("on", workflow.get(True))  # PyYAML reads the key `on` as True


def _steps(workflow: dict[str, Any]) -> list[dict[str, Any]]:
    return [step for job in workflow["jobs"].values() for step in job.get("steps", [])]


def test_every_action_is_pinned_by_sha(repo_root: Path) -> None:
    for name, wf in _workflows(repo_root).items():
        for step in _steps(wf):
            uses = step.get("uses")
            if uses and not uses.startswith("./"):
                assert SHA_PIN.match(uses), f"{name}: {uses} is not pinned to a commit SHA"


def test_scanner_images_are_pinned_by_digest(repo_root: Path) -> None:
    for name, wf in _workflows(repo_root).items():
        envs = [wf.get("env") or {}] + [job.get("env") or {} for job in wf["jobs"].values()]
        for env in envs:
            for key, value in env.items():
                if key.endswith("_IMAGE"):
                    assert "@sha256:" in str(value), f"{name}: {key} not pinned by digest"


def test_workflow_permissions_are_minimal(repo_root: Path) -> None:
    for name, wf in _workflows(repo_root).items():
        assert wf.get("permissions") == {"contents": "read"}, f"{name}: top-level permissions"
        for job_name, job in wf["jobs"].items():
            for scope, level in (job.get("permissions") or {}).items():
                if level == "write":
                    assert ALLOWED_WRITES.get(scope) == name, f"{name}/{job_name}: {scope} write"
                else:
                    assert level in ("read", "none"), f"{name}/{job_name}: {scope}={level}"


def test_only_the_manual_eval_workflow_sees_the_llm_key(repo_root: Path) -> None:
    for name, wf in _workflows(repo_root).items():
        text = (repo_root / WORKFLOWS / name).read_text()
        secrets = set(re.findall(r"secrets\.([A-Z0-9_]+)", text))
        if name == "eval.yml":
            assert secrets == {"LLM_API_KEY"}
            assert set(_triggers(wf)) == {"workflow_dispatch"}  # never automatic
        else:
            assert secrets <= {"GITHUB_TOKEN"}, f"{name}: {secrets}"
            for key in ("LLM_API_KEY", "GROQ", "FALLBACK_1_API_KEY", "FALLBACK_2_API_KEY"):
                assert key not in text, f"{name} mentions {key}"


def test_checkouts_do_not_keep_the_token(repo_root: Path) -> None:
    for name, wf in _workflows(repo_root).items():
        for step in _steps(wf):
            if str(step.get("uses", "")).startswith("actions/checkout@"):
                assert step["with"]["persist-credentials"] is False, name


def test_ci_compose_replaces_gateway_with_stub(repo_root: Path) -> None:
    text = (repo_root / "docker-compose.ci.yml").read_text()
    gateway = text.split("  gateway:", 1)[1].split("\n  worker:", 1)[0]
    assert "tests.e2e_support.stub_gateway:app" in gateway
    assert "networks: !override [backend]" in gateway  # no internet route for the stub


def test_ci_runs_the_coverage_gate_and_an_image_scan(repo_root: Path) -> None:
    ci = (repo_root / WORKFLOWS / "ci.yml").read_text()
    assert "run: make coverage" in ci
    assert "--fail-on critical" in ci


@pytest.mark.parametrize(
    ("ecosystem", "directory"),
    [
        ("uv", "/backend"),
        ("uv", "/ml-service"),
        ("uv", "/security-evaluation"),
        ("npm", "/frontend"),
        ("docker", "/backend"),
        ("docker", "/ml-service"),
        ("docker", "/frontend"),
        ("docker", "/security-evaluation"),
        ("docker-compose", "/"),
        ("github-actions", "/"),
    ],
)
def test_dependabot_covers_every_project(repo_root: Path, ecosystem: str, directory: str) -> None:
    updates = yaml.safe_load((repo_root / ".github/dependabot.yml").read_text())["updates"]
    covered = {
        (u["package-ecosystem"], d)
        for u in updates
        for d in u.get("directories", [u.get("directory")])
    }
    assert (ecosystem, directory) in covered
    if ecosystem == "docker":
        assert (repo_root / directory.lstrip("/") / "Dockerfile").exists()

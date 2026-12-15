"""The AWS skeleton (infrastructure/terraform) is checked, never run: nothing applies or plans it,
state is remote and locked, no secret value is in it, local state and config stay out of git."""

import re
import subprocess
from pathlib import Path

import pytest

TF = Path("infrastructure/terraform")
MODULES = {
    "network",
    "ecr",
    "rds",
    "elasticache",
    "ecs-cluster",
    "ecs-service",
    "alb",
    "s3",
    "cdn",
    "secrets",
    "iam",
    "observability",
    "scheduler",
}
ENVS = ["dev", "prod"]
APPLY = re.compile(r"\b(terraform|tofu)\b[^\n]*\b(apply|destroy|import)\b")


def _tracked_text_files(repo_root: Path) -> list[Path]:
    listed = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard"],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split()
    keep = (".yml", ".yaml", ".sh", ".py", ".tf", "Makefile", ".json", ".toml")
    return [repo_root / p for p in listed if p.endswith(keep) and (repo_root / p).is_file()]


def test_no_terraform_apply_in_repo(repo_root: Path) -> None:
    """No workflow, script or Make target applies, destroys or imports. This test is excluded
    because its pattern names those commands."""
    offenders = []
    for path in _tracked_text_files(repo_root):
        if path.name == "test_iac.py":
            continue
        for number, line in enumerate(path.read_text(errors="ignore").splitlines(), 1):
            if APPLY.search(line) and not line.lstrip().startswith("#"):
                offenders.append(f"{path.relative_to(repo_root)}:{number}")
    assert offenders == []


def test_ci_only_formats_and_validates(repo_root: Path) -> None:
    ci = (repo_root / ".github/workflows/ci.yml").read_text()
    job = ci.split("\n  iac:", 1)[1].split("\n  images:", 1)[0]
    assert "fmt -check -recursive" in job
    assert "init -backend=false" in job
    assert '"validate"' in job
    assert not re.search(r"\b(plan|apply)\b", job)


def test_every_module_is_used(repo_root: Path) -> None:
    present = {p.name for p in (repo_root / TF / "modules").iterdir() if p.is_dir()}
    assert present == MODULES
    stack = (repo_root / TF / "stack/main.tf").read_text()
    used = set(re.findall(r'source\s*=\s*"\.\./modules/([a-z0-9-]+)"', stack))
    assert used == MODULES


@pytest.mark.parametrize("env", ENVS)
def test_env_state_is_remote_encrypted_and_locked(repo_root: Path, env: str) -> None:
    main = (repo_root / TF / "envs" / env / "main.tf").read_text()
    backend = main.split('backend "s3"', 1)[1].split("}", 1)[0]
    assert "use_lockfile = true" in backend
    assert "encrypt      = true" in backend
    assert f'key          = "researchos/{env}/terraform.tfstate"' in backend
    assert re.search(r'version\s*=\s*"~> 6\.\d+"', main), "AWS provider pinned to a minor series"
    lock = (repo_root / TF / "envs" / env / ".terraform.lock.hcl").read_text()
    assert 'provider "registry.opentofu.org/hashicorp/aws"' in lock
    assert "h1:" in lock


@pytest.mark.parametrize("env", ENVS)
def test_examples_hold_no_secret_values(repo_root: Path, env: str) -> None:
    text = (repo_root / TF / "envs" / env / "terraform.tfvars.example").read_text()
    assert "valkey_auth_token" not in text.split("#")[0] or "TF_VAR_" in text
    for line in text.splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            value = line.split("=", 1)[1]
            assert not re.search(r"[A-Za-z0-9+/]{32,}", value), line  # no key-like strings


def test_secrets_never_get_values_in_terraform(repo_root: Path) -> None:
    for tf in (repo_root / TF).rglob("*.tf"):
        text = tf.read_text()
        assert "aws_secretsmanager_secret_version" not in text, tf
        assert "random_password" not in text, tf


def test_llm_keys_reach_only_the_gateway(repo_root: Path) -> None:
    stack = (repo_root / TF / "stack/main.tf").read_text()
    block = stack.split("service_secrets = {", 1)[1].split("}", 1)[0]
    holders = {
        line.split("=", 1)[0].strip()
        for line in block.splitlines()
        if "LLM_API_KEY" in line or "FALLBACK_" in line
    }
    assert holders == {"gateway"}


def test_local_state_and_config_are_ignored(repo_root: Path) -> None:
    paths = [
        f"{TF}/envs/dev/.terraform/providers/x",
        f"{TF}/envs/dev/terraform.tfstate",
        f"{TF}/envs/dev/terraform.tfstate.backup",
        f"{TF}/envs/prod/terraform.tfvars",
        f"{TF}/envs/prod/backend.hcl",
        f"{TF}/envs/prod/release.tfplan",
    ]
    result = subprocess.run(
        ["git", "check-ignore", *paths], cwd=repo_root, capture_output=True, text=True
    )
    assert sorted(result.stdout.split()) == sorted(paths)
    examples = subprocess.run(
        ["git", "check-ignore", f"{TF}/envs/dev/terraform.tfvars.example"],
        cwd=repo_root,
        capture_output=True,
    )
    assert examples.returncode == 1  # the examples are committed

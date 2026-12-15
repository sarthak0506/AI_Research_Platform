"""Documentation stays true to the repository: commands exist, links resolve, runbooks exist."""

import importlib.util
import re
from pathlib import Path
from types import ModuleType

import pytest

MAKE_IN_DOCS = re.compile(r"\bmake ([a-z][a-z0-9-]*)")
RUNBOOKS = [
    "quota-exhausted",
    "fallback-active",
    "worker-stuck",
    "dlq",
    "security-eval",
    "restore-backup",
]
DOCS_WITH_COMMANDS = [
    "README.md",
    "docs/architecture.md",
    "docs/workflow.md",
    "docs/api-guide.md",
    "docs/demo-script.md",
    *[f"docs/runbooks/{name}.md" for name in RUNBOOKS],
]


def _targets(repo_root: Path) -> set[str]:
    text = (repo_root / "Makefile").read_text()
    return set(re.findall(r"^([a-z][a-z0-9-]*):", text, flags=re.MULTILINE))


def _link_checker(repo_root: Path) -> ModuleType:
    path = repo_root / "scripts/check_links.py"
    spec = importlib.util.spec_from_file_location("check_links", path)
    assert spec
    assert spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("doc", DOCS_WITH_COMMANDS)
def test_make_commands_in_docs_exist(repo_root: Path, doc: str) -> None:
    targets = _targets(repo_root)
    used = set(MAKE_IN_DOCS.findall((repo_root / doc).read_text()))
    assert used <= targets, f"{doc}: no such target {sorted(used - targets)}"


def test_readme_quickstart_names_make_commands(repo_root: Path) -> None:
    used = set(MAKE_IN_DOCS.findall((repo_root / "README.md").read_text()))
    assert {"setup", "up", "smoke", "down", "e2e"} <= used


def test_readme_links_every_runbook_folder_doc(repo_root: Path) -> None:
    readme = (repo_root / "README.md").read_text()
    for doc in ("docs/architecture.md", "docs/api-guide.md", "docs/workflow.md", "docs/runbooks/"):
        assert f"]({doc}" in readme, doc


@pytest.mark.parametrize("name", RUNBOOKS)
def test_runbook_exists(repo_root: Path, name: str) -> None:
    text = (repo_root / f"docs/runbooks/{name}.md").read_text()
    assert text.startswith("# Runbook:")


def test_markdown_links_resolve(repo_root: Path) -> None:
    assert _link_checker(repo_root).check(repo_root) == []


@pytest.mark.parametrize(
    ("heading", "anchor"),
    [
        ("Adding a dataset", "adding-a-dataset"),
        ("Phase 10: security evaluation (2026-12-16)", "phase-10-security-evaluation-2026-12-16"),
        ("`make up` and §22.2", "make-up-and-222"),
    ],
)
def test_anchor_slugs_follow_github(repo_root: Path, heading: str, anchor: str) -> None:
    assert _link_checker(repo_root).slug(heading) == anchor

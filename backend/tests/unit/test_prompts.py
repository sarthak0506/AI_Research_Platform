import shutil
from pathlib import Path

import pytest
from app.prompts.registry import PROMPTS_ROOT, PromptRegistry, prompt_bundle_version
from jinja2 import UndefinedError

LIMITS = {"max_sub_questions": 4, "max_queries_per_sub_question": 2}


def test_registry_entries_exist_on_disk() -> None:
    registry = PromptRegistry()
    for name in registry.active:
        assert registry.path(name).is_file(), name


def test_render_records_version_and_hash() -> None:
    rendered = PromptRegistry().render(
        "planner.plan",
        {
            "topic": "EV adoption in India",
            "mode_limits": LIMITS,
            "memory_hints": [],
            "gap_issues": [],
        },
    )
    assert (rendered.name, rendered.version) == ("planner.plan", "v1")
    assert len(rendered.template_hash) == 64
    assert [m["role"] for m in rendered.messages] == ["system", "user"]
    assert "at most 4 sub-questions" in rendered.messages[0]["content"]
    assert rendered.messages[1]["content"] == "<topic>\nEV adoption in India\n</topic>"


def test_missing_variable_is_an_error_not_blank() -> None:
    with pytest.raises(UndefinedError):
        PromptRegistry().render(
            "planner.plan", {"topic": "x", "memory_hints": [], "gap_issues": []}
        )


def test_planner_prompt_has_no_untrusted_slot() -> None:
    """Trust boundary (§5.1): the planner never receives retrieved web content."""
    assert PromptRegistry().variables("planner.plan") <= {
        "topic",
        "mode_limits",
        "memory_hints",
        "gap_issues",
    }


def test_sandbox_blocks_attribute_escapes(tmp_path: Path) -> None:
    root = tmp_path / "prompts"
    shutil.copytree(PROMPTS_ROOT, root, ignore=shutil.ignore_patterns("*.py", "__pycache__"))
    (root / "planner" / "plan.v1.yaml").write_text(
        "system: '{{ topic.__class__.__mro__ }}'\nuser: x\n"
    )
    from jinja2.exceptions import SecurityError

    with pytest.raises((SecurityError, UndefinedError)):
        PromptRegistry(root).render("planner.plan", {"topic": "x"})


def test_bundle_version_changes_when_a_template_changes(tmp_path: Path) -> None:
    root = tmp_path / "prompts"
    shutil.copytree(PROMPTS_ROOT, root, ignore=shutil.ignore_patterns("*.py", "__pycache__"))
    before = prompt_bundle_version(root)
    assert before == prompt_bundle_version(root)
    path = root / "planner" / "plan.v1.yaml"
    path.write_text(path.read_text() + "\n# edited\n")
    assert prompt_bundle_version(root) != before

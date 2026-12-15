"""Versioned prompt templates (spec §15.5): ``app/prompts/<agent>/<name>.<version>.yaml``.

Each template file has a ``system`` and a ``user`` Jinja template. Rendering uses a sandboxed,
strict environment (an unknown variable is an error, not an empty string) and records the prompt's
name, version and a hash of its file so every LLM call can be traced to the exact prompt text.
"""

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml
from jinja2 import StrictUndefined, meta
from jinja2.sandbox import SandboxedEnvironment

from app.guardrails.spotlight import neutralize_delimiters

PROMPTS_ROOT = Path(__file__).parent


@dataclass(frozen=True)
class RenderedPrompt:
    name: str
    version: str
    template_hash: str
    messages: list[dict[str, str]]


class PromptRegistry:
    def __init__(self, root: Path = PROMPTS_ROOT) -> None:
        self.root = root
        self.env = SandboxedEnvironment(
            undefined=StrictUndefined, autoescape=False, keep_trailing_newline=False
        )
        # `{{ text | untrusted }}`: web text cannot close the prompt's delimiter tags
        self.env.filters["untrusted"] = neutralize_delimiters
        with (root / "registry.yaml").open() as fh:
            self.active: dict[str, str] = yaml.safe_load(fh) or {}

    def path(self, name: str, version: str | None = None) -> Path:
        agent, short = name.split(".", 1)
        return self.root / agent / f"{short}.{version or self.active[name]}.yaml"

    def _load(self, name: str) -> tuple[str, dict[str, str], str]:
        if name not in self.active:
            raise KeyError(f"unknown prompt {name!r}")
        raw = self.path(name).read_bytes()
        parts = yaml.safe_load(raw)
        if set(parts) != {"system", "user"}:
            raise ValueError(f"{name}: template must have exactly 'system' and 'user'")
        return self.active[name], parts, hashlib.sha256(raw).hexdigest()

    def variables(self, name: str) -> set[str]:
        _version, parts, _hash = self._load(name)
        found: set[str] = set()
        for text in parts.values():
            found |= meta.find_undeclared_variables(self.env.parse(text))
        return found

    def render(self, name: str, variables: dict[str, Any]) -> RenderedPrompt:
        version, parts, digest = self._load(name)
        messages = [
            {"role": role, "content": self.env.from_string(parts[role]).render(**variables).strip()}
            for role in ("system", "user")
        ]
        return RenderedPrompt(name, version, digest, messages)


def prompt_bundle_version(root: Path = PROMPTS_ROOT) -> str:
    """Hash of every prompt file + the registry: changes whenever any prompt text changes."""
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*.yaml")):
        digest.update(path.relative_to(root).as_posix().encode())
        digest.update(path.read_bytes())
    return digest.hexdigest()[:16]

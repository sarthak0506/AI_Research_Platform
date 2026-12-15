"""Load versioned YAML config files (``config/*.yaml``) with ``${VAR}`` environment references.

Values that change per machine or per deployment (model IDs, quotas, secrets) live only in ``.env``;
YAML files refer to them by name so nothing environment-specific is hard-coded.
"""

import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any, cast

import yaml

_REFERENCE = re.compile(r"\$\{([A-Z][A-Z0-9_]*)\}")
_WHOLE_REFERENCE = re.compile(r"^\$\{([A-Z][A-Z0-9_]*)\}$")
_INTEGER = re.compile(r"^-?\d+$")
_DECIMAL = re.compile(r"^-?\d+\.\d+$")


class ConfigError(Exception):
    """A config file is malformed or refers to environment variables that are not set."""


def env_references(path: Path) -> set[str]:
    """Names referenced as ``${NAME}`` anywhere in the raw file text."""
    return set(_REFERENCE.findall(path.read_text()))


def load_yaml_config(path: Path, env: Mapping[str, str]) -> dict[str, Any]:
    """Parse ``path`` and resolve every ``${NAME}`` from ``env``.

    A string that is exactly one reference becomes an ``int`` or ``float`` when the value looks
    numeric, otherwise stays a string (YAML typing is deliberately not used: ``on``/``no`` would
    become booleans). References inside longer strings are substituted as text. All missing names
    are reported together.
    """
    document = yaml.safe_load(path.read_text())
    if not isinstance(document, dict):
        raise ConfigError(f"{path.name}: top-level document must be a mapping")
    missing: set[str] = set()
    resolved = _resolve(document, env, missing)
    if missing:
        names = ", ".join(sorted(missing))
        raise ConfigError(f"missing environment variables: {names} (in {path.name})")
    return cast(dict[str, Any], resolved)


def _resolve(node: Any, env: Mapping[str, str], missing: set[str]) -> Any:
    if isinstance(node, dict):
        return {key: _resolve(value, env, missing) for key, value in node.items()}
    if isinstance(node, list):
        return [_resolve(item, env, missing) for item in node]
    if isinstance(node, str):
        return _resolve_string(node, env, missing)
    return node


def _resolve_string(text: str, env: Mapping[str, str], missing: set[str]) -> Any:
    whole = _WHOLE_REFERENCE.match(text)
    if whole:
        name = whole.group(1)
        if name not in env:
            missing.add(name)
            return text
        return _typed(env[name])

    def substitute(match: re.Match[str]) -> str:
        name = match.group(1)
        if name not in env:
            missing.add(name)
            return match.group(0)
        return env[name]

    return _REFERENCE.sub(substitute, text)


def _typed(value: str) -> int | float | str:
    if _INTEGER.match(value):
        return int(value)
    if _DECIMAL.match(value):
        return float(value)
    return value

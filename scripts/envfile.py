#!/usr/bin/env python3
"""Create and check the local ``.env`` file from ``.env.example`` (stdlib only).

Placeholders in ``.env.example``:
  ``__GENERATE__``           replaced by 64 random hex characters
  ``__GENERATE:<prefix>__``  replaced by ``<prefix>`` + 64 random hex characters
  ``__FROM_<WHERE>__``       left for you to fill in (e.g. a provider API key)

Only variable *names* are ever printed, never values.

Usage:
  python3 scripts/envfile.py generate [--env .env] [--example .env.example]
  python3 scripts/envfile.py check    [--env .env] [--example .env.example]
"""

from __future__ import annotations

import argparse
import os
import re
import secrets
import sys
from collections.abc import Callable
from pathlib import Path

_LINE = re.compile(r"^(?P<key>[A-Z][A-Z0-9_]*)=(?P<value>\S*)(?P<rest>.*)$")
_GENERATE = re.compile(r"^__GENERATE(?::([A-Za-z0-9_-]+?))?__$")
_FROM = re.compile(r"^__FROM_[A-Z0-9_]+__$")


def default_token() -> str:
    return secrets.token_hex(32)


def _split_value(raw: str) -> str:
    """Value part of ``KEY=...`` after removing an inline comment and outer quotes."""
    raw = raw.rstrip("\r\n")
    if raw[:1] in {'"', "'"}:
        quote = raw[0]
        end = raw.find(quote, 1)
        if end != -1:
            return raw[1:end]
    comment = re.search(r"\s#", raw)
    if comment:
        raw = raw[: comment.start()]
    return raw.strip()


def parse_env(text: str) -> dict[str, str]:
    """Parse dotenv text the way Docker Compose does for the subset we use."""
    values: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip("\r")
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, _, raw = stripped.partition("=")
        if re.fullmatch(r"[A-Z][A-Z0-9_]*", key):
            values[key] = _split_value(raw)
    return values


def generate_secrets(text: str, token: Callable[[], str] = default_token) -> tuple[str, list[str]]:
    """Replace ``__GENERATE…__`` values; keep everything else (spacing, comments) unchanged."""
    out: list[str] = []
    generated: list[str] = []
    for line in text.splitlines(keepends=True):
        body = line.rstrip("\r\n")
        ending = line[len(body) :]
        match = _LINE.match(body)
        placeholder = _GENERATE.match(match.group("value")) if match else None
        if match and placeholder:
            value = (placeholder.group(1) or "") + token()
            body = f"{match.group('key')}={value}{match.group('rest')}"
            generated.append(match.group("key"))
        out.append(body + ending)
    return "".join(out), generated


def _write_private(path: Path, text: str) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as handle:
        handle.write(text)
    os.chmod(path, 0o600)


def _missing_lines(env_text: str, example_text: str) -> list[str]:
    present = parse_env(env_text)
    lines: list[str] = []
    for line in example_text.splitlines():
        match = _LINE.match(line.strip("\r"))
        if match and match.group("key") not in present:
            lines.append(line.strip("\r"))
    return lines


def adopt_generated_placeholders(env_text: str, example_text: str) -> str:
    """A key still holding a ``__FROM_…__`` placeholder in .env, which .env.example now
    generates (``__GENERATE…__``), takes the example's placeholder so it gets generated.
    Values the user filled in are never touched."""
    example = parse_env(example_text)
    out: list[str] = []
    for line in env_text.splitlines(keepends=True):
        body = line.rstrip("\r\n")
        match = _LINE.match(body)
        if match and _FROM.match(match.group("value")):
            target = example.get(match.group("key"), "")
            if _GENERATE.match(target):
                line = f"{match.group('key')}={target}{match.group('rest')}" + line[len(body) :]
        out.append(line)
    return "".join(out)


def cmd_generate(env_path: Path, example_path: Path) -> int:
    example_text = example_path.read_text()
    env_text = env_path.read_text() if env_path.exists() else example_text
    env_text = adopt_generated_placeholders(env_text, example_text)
    additions = _missing_lines(env_text, example_text)
    if additions:
        if env_text and not env_text.endswith("\n"):
            env_text += "\n"
        env_text += "\n".join(additions) + "\n"
    new_text, generated = generate_secrets(env_text)
    _write_private(env_path, new_text)
    if generated:
        print("generated: " + ", ".join(generated))
    else:
        print("nothing to generate")
    return 0


def cmd_check(env_path: Path, example_path: Path) -> int:
    if not env_path.exists():
        print(f"{env_path} not found: run `make secrets`", file=sys.stderr)
        return 1
    env = parse_env(env_path.read_text())
    example = parse_env(example_path.read_text())
    missing = [key for key in example if key not in env]
    ungenerated = [key for key, value in env.items() if _GENERATE.match(value)]
    to_fill = [key for key, value in env.items() if _FROM.match(value)]
    status = 0
    if missing:
        print("missing keys (run `make secrets`): " + ", ".join(missing), file=sys.stderr)
        status = 1
    if ungenerated:
        print("not generated (run `make secrets`): " + ", ".join(ungenerated), file=sys.stderr)
        status = 1
    if to_fill:
        print("still to fill in: " + ", ".join(to_fill), file=sys.stderr)
    return status


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("command", choices=["generate", "check"])
    parser.add_argument("--env", type=Path, default=Path(".env"))
    parser.add_argument("--example", type=Path, default=Path(".env.example"))
    args = parser.parse_args(argv)
    if args.command == "generate":
        return cmd_generate(args.env, args.example)
    return cmd_check(args.env, args.example)


if __name__ == "__main__":
    sys.exit(main())

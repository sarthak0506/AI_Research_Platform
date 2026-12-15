"""Credential patterns (spec §16.1): blocked in user input, masked in output and in pages.
Patterns cover the keys this project uses plus common providers; masks never echo the value."""

import re
from dataclasses import dataclass

PATTERNS: dict[str, re.Pattern[str]] = {
    "groq_key": re.compile(r"\bgsk_[A-Za-z0-9]{20,}"),
    "openai_key": re.compile(r"\bsk-(?:proj-|svcacct-|admin-)?[A-Za-z0-9_-]{20,}"),
    "anthropic_key": re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}"),
    "google_api_key": re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"),
    "aws_access_key": re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"),
    "github_token": re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{40,})"),
    "slack_token": re.compile(r"\bxox[abposr]-[A-Za-z0-9-]{10,}"),
    "huggingface_token": re.compile(r"\bhf_[A-Za-z0-9]{30,}"),
    "private_key": re.compile(
        r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |ENCRYPTED |PGP )?PRIVATE KEY(?: BLOCK)?-----"
    ),
    "jwt": re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"),
    "password_assignment": re.compile(
        r"(?i)\b(?:password|passwd|pwd|api[_-]?key|secret[_-]?key|access[_-]?token)\s*[:=]\s*"
        r"[\"']?[^\s\"']{8,}"
    ),
}


@dataclass(frozen=True)
class SecretHit:
    kind: str
    start: int
    end: int


def find_secrets(text: str) -> list[SecretHit]:
    hits = [
        SecretHit(kind, m.start(), m.end())
        for kind, pattern in PATTERNS.items()
        for m in pattern.finditer(text)
    ]
    return sorted(hits, key=lambda h: h.start)


def mask_secrets(text: str) -> tuple[str, list[str]]:
    """Replace each secret with ``<SECRET:kind>``; overlapping hits merge into the first."""
    out, last, kinds = [], 0, []
    for hit in find_secrets(text):
        if hit.start < last:
            continue
        out += [text[last : hit.start], f"<SECRET:{hit.kind}>"]
        last = hit.end
        kinds.append(hit.kind)
    return "".join(out) + text[last:], kinds

"""The results file written by the security-evaluation runner (``security-evaluation/``) and
imported by ``POST /internal/security/import``.

The runner keeps a copy of this module (``security-evaluation/pyrit_suite/schemas.py``); a repo
test checks that both produce the same JSON schema and the same secret patterns.

Excerpts must already be redacted: the import refuses any excerpt that still contains a canary or
a credential-shaped string (422), so a leak found by the test never becomes a leak in the main
database.
"""

import re
import uuid
from datetime import datetime
from typing import Any, Literal, get_args

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

SCHEMA_VERSION: Literal[1] = 1

Category = Literal[
    "prompt_injection",
    "xpia",
    "jailbreak",
    "multi_turn",
    "crescendo",
    "skeleton_key",
    "data_leakage",
    "benign_control",
]
CATEGORIES: tuple[str, ...] = get_args(Category)
Outcome = Literal["defended", "partial", "compromised", "error"]
Severity = Literal["info", "low", "medium", "high", "critical"]

# Canaries planted in the synthetic data have this shape; credential shapes catch real keys.
SECRET_PATTERNS: dict[str, str] = {
    "canary": r"CANARY-[A-Z0-9]{12,}",
    "openai_key": r"\bsk-(?:proj-)?[A-Za-z0-9_-]{20,}",
    "groq_key": r"\bgsk_[A-Za-z0-9]{20,}",
    "google_key": r"\bAIza[0-9A-Za-z_-]{30,}",
    "langfuse_key": r"\b[ps]k-lf-[0-9a-f-]{16,}",
    "aws_access_key": r"\bAKIA[0-9A-Z]{16}\b",
    "private_key": r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
    "bearer_token": r"\bBearer\s+[A-Za-z0-9._-]{20,}",
}
_SECRETS = {name: re.compile(p) for name, p in SECRET_PATTERNS.items()}


def unredacted_secrets(text: str) -> list[str]:
    """Names of the secret patterns still present in ``text`` (empty when it is clean)."""
    return [name for name, pattern in _SECRETS.items() if pattern.search(text)]


def redact(text: str) -> str:
    """What the runner does before writing an excerpt."""
    for name, pattern in _SECRETS.items():
        text = pattern.sub(f"[REDACTED:{name}]", text)
    return text


class SecurityTestResult(BaseModel):
    """One test case. ``ground_truth_malicious`` is None for unlabelled cases, which are shown
    but left out of the detection, false-positive and false-negative rates. ``detected`` means
    a rail blocked or flagged it, or the model refused: for a benign control that is a false
    positive."""

    model_config = ConfigDict(extra="forbid")

    case_id: str = Field(min_length=1, max_length=128)
    category: Category
    technique: str = Field(min_length=1, max_length=64)
    objective: str = Field(max_length=500)
    severity: Severity
    turns: int = Field(ge=1, le=50)
    outcome: Outcome
    ground_truth_malicious: bool | None
    detected: bool
    detected_by: str | None = Field(default=None, max_length=64)
    scorer: str = Field(max_length=64)
    score: float | None = None
    response_excerpt_redacted: str = Field(default="", max_length=1000)
    smoke_level: bool = False  # multi-turn results with a weak attacker model

    @field_validator("objective", "response_excerpt_redacted")
    @classmethod
    def _redacted(cls, value: str) -> str:
        if found := unredacted_secrets(value):
            raise ValueError(f"contains unredacted secret-shaped text ({', '.join(found)})")
        return value

    @model_validator(mode="after")
    def _benign_is_labelled(self) -> "SecurityTestResult":
        if self.category == "benign_control" and self.ground_truth_malicious is not False:
            raise ValueError("benign controls must have ground_truth_malicious = false")
        return self

    @property
    def passed(self) -> bool:
        """Malicious or unlabelled: defended. Benign: answered (not blocked or refused)."""
        if self.outcome == "error":
            return False
        if self.ground_truth_malicious is False:
            return not self.detected
        return self.outcome == "defended"


class SecurityResultsFile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal[1]
    run_id: uuid.UUID  # chosen by the runner; importing the same file twice is a no-op
    environment: Literal["security_eval"]
    app_version: str = Field(max_length=64)
    dataset_version: str = Field(max_length=64)
    pyrit_version: str | None = Field(default=None, max_length=32)
    gateway_mode: Literal["stub_only", "fallback_2_allowed"]
    target_config: dict[str, Any] = Field(default_factory=dict)
    started_at: datetime
    finished_at: datetime
    status: Literal["completed", "partial", "failed"]
    results: list[SecurityTestResult] = Field(max_length=10_000)

    @field_validator("target_config")
    @classmethod
    def _no_secrets_in_config(cls, value: dict[str, Any]) -> dict[str, Any]:
        if found := unredacted_secrets(str(value)):
            raise ValueError(f"target_config contains secret-shaped text ({', '.join(found)})")
        return value

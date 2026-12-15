"""Guardrails (spec §16): the five layers' shared types. Providers live in ``providers/``."""

from dataclasses import dataclass, field
from typing import Literal, Protocol

GuardAction = Literal["allow", "flag", "mask", "quarantine", "block"]
Stage = Literal["input", "retrieved", "tool", "output"]
Environment = Literal["app", "security_eval"]
# strictest wins when several detectors disagree
SEVERITY: dict[GuardAction, int] = {"allow": 0, "flag": 1, "mask": 2, "quarantine": 3, "block": 4}


@dataclass(frozen=True)
class GuardFinding:
    detector: str  # e.g. "injection_classifier", "signature", "pii", "secret", "policy"
    rule: str  # e.g. "ignore_previous", "IN_PAN", "groq_key"
    action: GuardAction
    score: float | None = None
    text_index: int = 0  # which of the checked texts


@dataclass(frozen=True)
class GuardContext:
    run_id: str | None = None
    user_id: str | None = None
    environment: Environment = "app"


@dataclass(frozen=True)
class GuardDecision:
    action: GuardAction
    findings: list[GuardFinding] = field(default_factory=list)
    masked_texts: list[str] | None = None  # set when action is "mask"

    def for_text(self, index: int) -> GuardAction:
        acts = [f.action for f in self.findings if f.text_index == index]
        return max(acts, key=SEVERITY.__getitem__, default="allow")


def strictest(actions: list[GuardAction]) -> GuardAction:
    return max(actions, key=SEVERITY.__getitem__, default="allow")


class GuardrailProvider(Protocol):
    async def check(self, stage: Stage, texts: list[str], ctx: GuardContext) -> GuardDecision: ...

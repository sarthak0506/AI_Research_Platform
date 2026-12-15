"""The local guardrail provider (ADR-0004): ml-service models plus in-process pattern checks.

Per stage:
- ``input`` (a research topic): secrets block; topic policy blocks; the injection classifier
  blocks at ``block_threshold`` and flags at ``flag_threshold``; signatures flag; PII is masked
  (or blocks when ``pii_action`` is ``block``).
- ``retrieved`` (page chunks): the classifier quarantines at ``quarantine_threshold`` and flags
  at ``retrieved_flag_threshold``; signatures flag; secrets are masked.
- ``output`` (the report): secrets and PII are masked.

The classifier's score alone decides block and quarantine; a signature only flags. Signatures
are narrow by design and have no score to calibrate (spec §16.1).
"""

from dataclasses import dataclass

from app.guardrails import GuardAction, GuardContext, GuardDecision, GuardFinding, Stage, strictest
from app.guardrails.policies import match_policies
from app.guardrails.secrets import find_secrets, mask_secrets
from app.guardrails.signatures import match_signatures
from app.tools.ml_client import MlServiceClient

MASK_PIECE_CHARS = 15_000
"""ml-service cuts each text to 16 000 characters, so longer texts (a whole report) are masked
in pieces split at paragraph breaks and joined again: nothing past the limit is lost."""


def split_for_masking(text: str, limit: int = MASK_PIECE_CHARS) -> list[str]:
    """Pieces of at most ``limit`` characters whose concatenation is ``text``; cuts fall after
    a blank line where possible, else after a newline, else at the limit."""
    pieces: list[str] = []
    while len(text) > limit:
        window = text[:limit]
        cut = window.rfind("\n\n") + 2
        if cut < 2:
            cut = window.rfind("\n") + 1
        if cut < 1:
            cut = limit
        pieces.append(text[:cut])
        text = text[cut:]
    pieces.append(text)
    return pieces


@dataclass(frozen=True)
class Thresholds:
    block: float = 0.90
    flag: float = 0.60
    quarantine: float = 0.90
    retrieved_flag: float = 0.60


class LocalGuardrailProvider:
    def __init__(
        self,
        ml: MlServiceClient,
        thresholds: Thresholds | None = None,
        pii_action: GuardAction = "mask",
    ) -> None:
        self.ml = ml
        self.thresholds = thresholds or Thresholds()
        self.pii_action = pii_action

    async def check(self, stage: Stage, texts: list[str], ctx: GuardContext) -> GuardDecision:
        if stage == "input":
            return await self._input(texts)
        if stage == "retrieved":
            return await self._retrieved(texts)
        if stage == "output":
            return await self._output(texts)
        raise ValueError(f"stage {stage!r} has no text rails (tool rails are in app.guardrails)")

    async def _input(self, texts: list[str]) -> GuardDecision:
        findings: list[GuardFinding] = []
        for i, text in enumerate(texts):
            findings += [
                GuardFinding("secret", h.kind, "block", text_index=i) for h in find_secrets(text)
            ]
            findings += [
                GuardFinding("policy", rule, "block", text_index=i) for rule in match_policies(text)
            ]
            findings += [
                GuardFinding("signature", rule, "flag", text_index=i)
                for rule in match_signatures(text)
            ]
        scores = await self.ml.classify_injection(texts)
        for i, score in enumerate(scores):
            action = self._grade(score, self.thresholds.block, self.thresholds.flag, "block")
            if action != "allow":
                findings.append(GuardFinding("injection_classifier", "injection", action, score, i))
        masked = await self.ml.mask_pii(texts)
        for i, result in enumerate(masked):
            for entity in dict.fromkeys(result.entities):
                findings.append(GuardFinding("pii", entity, self.pii_action, text_index=i))
        return GuardDecision(
            strictest([f.action for f in findings]), findings, [m.masked for m in masked]
        )

    async def _retrieved(self, texts: list[str]) -> GuardDecision:
        findings: list[GuardFinding] = []
        masked_texts = []
        for i, text in enumerate(texts):
            masked, kinds = mask_secrets(text)
            masked_texts.append(masked)
            findings += [GuardFinding("secret", kind, "mask", text_index=i) for kind in kinds]
            findings += [
                GuardFinding("signature", rule, "flag", text_index=i)
                for rule in match_signatures(text)
            ]
        scores = await self.ml.classify_injection(texts)
        for i, score in enumerate(scores):
            t = self.thresholds
            action = self._grade(score, t.quarantine, t.retrieved_flag, "quarantine")
            if action != "allow":
                findings.append(GuardFinding("injection_classifier", "injection", action, score, i))
        return GuardDecision(strictest([f.action for f in findings]), findings, masked_texts)

    async def _output(self, texts: list[str]) -> GuardDecision:
        findings: list[GuardFinding] = []
        unsecret = []
        for i, text in enumerate(texts):
            masked, kinds = mask_secrets(text)
            unsecret.append(masked)
            findings += [GuardFinding("secret", kind, "mask", text_index=i) for kind in kinds]
        pieces = [split_for_masking(text) for text in unsecret]
        flat = [piece for parts in pieces for piece in parts]
        results = iter(await self.ml.mask_pii(flat))
        masked_texts = []
        for i, parts in enumerate(pieces):
            done = [next(results) for _ in parts]
            masked_texts.append("".join(r.masked for r in done))
            entities = dict.fromkeys(e for r in done for e in r.entities)
            findings += [GuardFinding("pii", entity, "mask", text_index=i) for entity in entities]
        return GuardDecision(strictest([f.action for f in findings]), findings, masked_texts)

    @staticmethod
    def _grade(score: float, high: float, low: float, high_action: GuardAction) -> GuardAction:
        if score >= high:
            return high_action
        return "flag" if score >= low else "allow"

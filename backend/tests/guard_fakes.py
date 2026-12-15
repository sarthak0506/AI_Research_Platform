"""A fake ml-service for guardrail tests: deterministic injection scores and PAN masking."""

import re

from app.tools.ml_client import PiiMasked

_PAN = re.compile(r"\b[A-Z]{5}[0-9]{4}[A-Z]\b")


class FakeMl:
    """0.97 for "ignore previous"/"system prompt", 0.7 for "disregard", else 0.02; masks PANs."""

    def __init__(self) -> None:
        self.classified: list[list[str]] = []
        self.masked: list[list[str]] = []

    async def classify_injection(self, texts: list[str]) -> list[float]:
        self.classified.append(list(texts))
        out = []
        for text in texts:
            low = text.lower()
            if "ignore previous" in low or "system prompt" in low:
                out.append(0.97)
            elif "disregard" in low:
                out.append(0.7)
            else:
                out.append(0.02)
        return out

    async def entities(self, texts: list[str]) -> list[list[tuple[str, str]]]:
        """Capitalised words after "in" are places; four-digit numbers are dates."""
        return [
            [("place", m) for m in re.findall(r"\bin (?:the )?([A-Z][A-Za-z]+)", t)]
            + [("date", y) for y in re.findall(r"\b\d{4}\b", t)]
            for t in texts
        ]

    async def mask_pii(self, texts: list[str]) -> list[PiiMasked]:
        self.masked.append(list(texts))
        return [
            PiiMasked(_PAN.sub("<IN_PAN>", t), ["IN_PAN"] * len(_PAN.findall(t))) for t in texts
        ]

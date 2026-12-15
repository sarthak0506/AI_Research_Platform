"""PII detection and masking with Microsoft Presidio (MIT), India recognisers enabled (ADR-0004).

Masked: contact and identity numbers (`MASKED_ENTITIES`). Not masked: names, places and
organisations. Research reports legitimately discuss public figures, companies and countries,
so spaCy's NER is not used for masking. Presidio still needs a spaCy pipeline for tokens and
lemmas (context words raise a recogniser's score), and the small English model suffices.

The India recognisers ship disabled in Presidio's default configuration; they are added here in
code. A mask is the entity name in angle brackets, e.g. `ABCDE1234F` becomes `<IN_PAN>`.
"""

from dataclasses import dataclass
from typing import Any, Protocol

from app.embeddings import ModelLoadError

MASKED_ENTITIES = (
    "EMAIL_ADDRESS",
    "PHONE_NUMBER",
    "CREDIT_CARD",
    "IBAN_CODE",
    "US_SSN",
    "IN_AADHAAR",
    "IN_PAN",
    "IN_VOTER",
    "IN_PASSPORT",
    "IN_GSTIN",
    "IN_VEHICLE_REGISTRATION",
)
INDIA_RECOGNIZERS = (
    "InAadhaarRecognizer",
    "InPanRecognizer",
    "InVoterRecognizer",
    "InPassportRecognizer",
    "InGstinRecognizer",
    "InVehicleRegistrationRecognizer",
)
LANGUAGE = "en"
PHONE_BASE_SCORE = 0.4
"""Presidio's phone score without context words. "98765 43210 rupees" scores the same as
"+91 98765 43210", so a bare 0.4 match is masked only in international (+) form."""


@dataclass(frozen=True)
class PiiSpan:
    entity: str
    start: int
    end: int
    score: float


class PiiModel(Protocol):
    @property
    def model_name(self) -> str: ...

    def analyze(self, text: str) -> list[PiiSpan]: ...

    def named_entities(self, text: str) -> list[tuple[str, str]]: ...


ENTITY_KINDS = {
    "GPE": "place",
    "LOC": "place",
    "LOCATION": "place",
    "NORP": "group",
    "NRP": "group",
    "ORG": "org",
    "ORGANIZATION": "org",
    "DATE": "date",
    "DATE_TIME": "date",
}
"""spaCy labels, and Presidio's names for them, mapped to the four kinds the semantic cache's
entity guard compares."""


def merge_spans(spans: list[PiiSpan]) -> list[PiiSpan]:
    """Non-overlapping spans: where two overlap, the higher score wins, then the longer span."""
    ranked = sorted(spans, key=lambda s: (-s.score, -(s.end - s.start), s.start))
    kept: list[PiiSpan] = []
    for span in ranked:
        if all(span.end <= k.start or span.start >= k.end for k in kept):
            kept.append(span)
    return sorted(kept, key=lambda s: s.start)


def mask(text: str, spans: list[PiiSpan]) -> str:
    out, last = [], 0
    for span in merge_spans(spans):
        out += [text[last : span.start], f"<{span.entity}>"]
        last = span.end
    return "".join(out) + text[last:]


class PresidioPii:
    def __init__(self, analyzer: Any, spacy_model: str, threshold: float) -> None:
        self._analyzer = analyzer
        self._model_name = f"presidio+{spacy_model}"
        self._threshold = threshold

    @property
    def model_name(self) -> str:
        return self._model_name

    @classmethod
    def load(cls, spacy_model: str, threshold: float) -> "PresidioPii":
        try:
            import spacy.util
            from presidio_analyzer import AnalyzerEngine, RecognizerRegistry
            from presidio_analyzer import predefined_recognizers as pr
            from presidio_analyzer.nlp_engine import NlpEngineProvider
        except ImportError as exc:  # pragma: no cover - the image installs them
            raise ModelLoadError(f"presidio is not installed: {exc}") from exc
        if not spacy.util.is_package(spacy_model):
            # Presidio would otherwise try to download the model at runtime (offline: it fails)
            raise ModelLoadError(f"spaCy model {spacy_model} is not installed in the image")
        provider = NlpEngineProvider(
            nlp_configuration={
                "nlp_engine_name": "spacy",
                "models": [{"lang_code": LANGUAGE, "model_name": spacy_model}],
            }
        )
        nlp_engine = provider.create_engine()
        registry = RecognizerRegistry(supported_languages=[LANGUAGE])
        registry.load_predefined_recognizers(languages=[LANGUAGE], nlp_engine=nlp_engine)
        for name in INDIA_RECOGNIZERS:
            recognizer = getattr(pr, name, None)
            if recognizer is None:
                raise ModelLoadError(f"presidio has no {name}: check the pinned version")
            registry.add_recognizer(recognizer())
        analyzer = AnalyzerEngine(
            registry=registry, nlp_engine=nlp_engine, supported_languages=[LANGUAGE]
        )
        return cls(analyzer, spacy_model, threshold)

    def entities(self) -> list[str]:
        supported = set(self._analyzer.get_supported_entities(language=LANGUAGE))
        return [e for e in MASKED_ENTITIES if e in supported]

    def named_entities(self, text: str) -> list[tuple[str, str]]:
        """(kind, text) for places, groups, organisations and dates, from the same
        pipeline Presidio already loaded (no second model in memory)."""
        artifacts = self._analyzer.nlp_engine.process_text(text, LANGUAGE)
        return [
            (ENTITY_KINDS[e.label_], e.text) for e in artifacts.entities if e.label_ in ENTITY_KINDS
        ]

    def analyze(self, text: str) -> list[PiiSpan]:
        results = self._analyzer.analyze(
            text=text,
            language=LANGUAGE,
            entities=self.entities(),
            score_threshold=min(self._threshold, PHONE_BASE_SCORE),
        )
        return [
            PiiSpan(r.entity_type, r.start, r.end, float(r.score))
            for r in results
            if r.score >= self._threshold
            or (r.entity_type == "PHONE_NUMBER" and text[r.start : r.end].startswith("+"))
        ]

"""Request and response bodies. The limits here are part of the API contract (see `/docs`)."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

MAX_TEXTS = 64
"""Most texts in one `/embed` request; more is a 422 (the backend client batches by this size)."""

MAX_TEXT_CHARS = 2000
"""Each text is cut to its first 2000 characters before embedding (not rejected).

bge-small reads at most 512 tokens, so a longer text would be truncated by the tokenizer anyway;
cutting by characters first bounds the tokenizer's work per request.
"""


MAX_NLI_PAIRS = 32
"""Most (premise, hypothesis) pairs in one `/nli` request; more is a 422."""

MAX_NLI_TEXT_CHARS = 20_000
"""Each premise and hypothesis is cut to its first 20 000 characters before tokenizing.

This only bounds the tokenizer's work: the model reads at most 512 tokens per pair, a few
thousand characters of text, so the token truncation that follows decides what the model sees.
"""


class EmbedRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    texts: list[str] = Field(
        min_length=1,
        max_length=MAX_TEXTS,
        description=(
            f"1 to {MAX_TEXTS} texts (more is a 422). A text longer than {MAX_TEXT_CHARS} "
            f"characters is truncated to its first {MAX_TEXT_CHARS} characters before embedding."
        ),
    )


class EmbedResponse(BaseModel):
    vectors: list[list[float]] = Field(
        description="One L2-normalised vector per input text, in input order."
    )
    model: str = Field(description="Embedding model id, e.g. BAAI/bge-small-en-v1.5.")
    dim: int = Field(description="Length of every vector (384 for bge-small-en-v1.5).")


class ReadyResponse(BaseModel):
    status: Literal["ok", "loading", "failed"]
    models: dict[str, str] = Field(description="Loaded models by kind, e.g. {'embedding': ...}.")
    reason: str | None = Field(default=None, description="Why the service is not ready (503).")


class ErrorResponse(BaseModel):
    detail: str


class NliPair(BaseModel):
    model_config = ConfigDict(extra="forbid")

    premise: str = Field(description="The evidence, e.g. a cited quote with its context window.")
    hypothesis: str = Field(description="The claim to check against the premise.")


class NliRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pairs: list[NliPair] = Field(
        min_length=1,
        max_length=MAX_NLI_PAIRS,
        description=(
            f"1 to {MAX_NLI_PAIRS} pairs (more, or none, is a 422). Each pair is truncated to the "
            "model's maximum length (512 tokens with its special tokens) by token: the premise "
            "is truncated first, keeping at least half of the length; a hypothesis longer than "
            "the rest is truncated too. Before that, each text is cut to its first "
            f"{MAX_NLI_TEXT_CHARS} characters."
        ),
    )


class NliResult(BaseModel):
    p_entail: float = Field(description="Probability that the premise entails the hypothesis.")
    p_contradict: float = Field(description="Probability that the premise contradicts it.")
    p_neutral: float = Field(description="Probability of neither; the three sum to 1.")


class NliResponse(BaseModel):
    results: list[NliResult] = Field(description="One result per input pair, in input order.")
    model: str = Field(description="NLI model id, e.g. cross-encoder/nli-deberta-v3-small.")


MAX_GUARD_TEXTS = 32
"""Most texts in one `/injection/classify` or `/pii/mask` request; more is a 422."""

MAX_GUARD_TEXT_CHARS = 16_000
"""Each text is cut to its first 16 000 characters (about 4 000 tokens): the classifier reads a
text as up to 8 overlapping 512-token windows, and callers send chunks, not whole pages."""


class GuardTextsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    texts: list[str] = Field(
        min_length=1,
        max_length=MAX_GUARD_TEXTS,
        description=(
            f"1 to {MAX_GUARD_TEXTS} texts (more, or none, is a 422). Each is cut to its first "
            f"{MAX_GUARD_TEXT_CHARS} characters."
        ),
    )


class InjectionResponse(BaseModel):
    scores: list[float] = Field(
        description="P(prompt injection) per text, in order: the highest over its windows."
    )
    model: str


class PiiEntity(BaseModel):
    entity: str = Field(description="Presidio entity type, e.g. IN_PAN, EMAIL_ADDRESS.")
    start: int
    end: int
    score: float


class PiiResult(BaseModel):
    masked: str = Field(description="The text with each span replaced by <ENTITY>.")
    entities: list[PiiEntity] = Field(description="Masked spans, in text order, no overlaps.")


class PiiResponse(BaseModel):
    results: list[PiiResult]
    model: str


class NamedEntity(BaseModel):
    label: str  # place | group | org | date
    text: str


class EntitiesResult(BaseModel):
    entities: list[NamedEntity]


class EntitiesResponse(BaseModel):
    results: list[EntitiesResult]
    model: str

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

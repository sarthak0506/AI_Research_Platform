"""Token budgets and evidence-chunk batching for LLM calls (plan T4.3). Long texts are never sent
whole: a chunk larger than the budget is split, never dropped.

``pack_budget``: ``input_tokens = min(model_context, TPM limit) - max_output - safety_margin``,
using whichever of ``profile.max_context_tokens`` and ``profile.quota["tpm"]`` are set (a profile
with neither raises ``ValueError``). With ``fallback=True`` the result is multiplied by
``profile.batch_shrink`` and rounded down; a profile without ``batch_shrink`` is not shrunk.

``pack_batches``: the ``top_k`` best chunks (score descending, ties by ``chunk_id``) are packed
next-fit in that order, so earlier batches hold the better evidence and a batch closes only when
the next piece does not fit. A chunk costs ``ceil(estimate_tokens(text) * 1.10)`` tokens
(integer arithmetic). A chunk that alone exceeds the budget is cut into consecutive parts
``"{chunk_id}#p1"``, ``"#p2"``... (builder's call: numbered from 1) whose texts concatenate to
the original exactly. Each part is as long as the budget allows, cut just after the last
whitespace in the second half of that window when there is one, else hard.
"""

import math
from collections.abc import Iterator, Sequence
from dataclasses import dataclass

from app.llm.aliases import ModelProfile
from app.tools.extract import CHARS_PER_TOKEN, estimate_tokens

TOKEN_MARGIN_PERCENT = 10


@dataclass(frozen=True)
class PackBudget:
    input_tokens: int


@dataclass(frozen=True)
class ChunkRef:
    chunk_id: str
    text: str
    score: float


def pack_budget(
    profile: ModelProfile, max_output: int, safety_margin: int = 500, fallback: bool = False
) -> PackBudget:
    """Input-token budget for one call to ``profile`` that reserves ``max_output`` tokens."""
    limits = [v for v in (profile.max_context_tokens, profile.quota.get("tpm")) if v]
    if not limits:
        raise ValueError(f"profile {profile.name!r} has no context or TPM limit to pack against")
    room = min(limits) - max_output - safety_margin
    if fallback and profile.batch_shrink is not None:
        room = math.floor(room * profile.batch_shrink)
    if room < 1:
        raise ValueError(
            f"no room for input on {profile.name!r}: limit {min(limits)}, "
            f"max_output {max_output}, safety_margin {safety_margin}"
        )
    return PackBudget(room)


def packed_tokens(text: str) -> int:
    """Estimated tokens plus the 10 % packing margin, rounded up."""
    scaled = estimate_tokens(text) * (100 + TOKEN_MARGIN_PERCENT)
    return -(-scaled // 100)


def _max_chars(budget: PackBudget) -> int:
    """Longest text whose ``packed_tokens`` fits the budget."""
    max_tokens = budget.input_tokens * 100 // (100 + TOKEN_MARGIN_PERCENT)
    return max_tokens * CHARS_PER_TOKEN


def _pieces(chunk: ChunkRef, budget: PackBudget, max_chars: int) -> Iterator[ChunkRef]:
    if packed_tokens(chunk.text) <= budget.input_tokens:
        yield chunk
        return
    text, start, part = chunk.text, 0, 1
    while start < len(text):
        end = min(len(text), start + max_chars)
        if end < len(text):
            for cut in range(end - 1, start + max_chars // 2 - 1, -1):
                if text[cut].isspace():
                    end = cut + 1
                    break
        yield ChunkRef(f"{chunk.chunk_id}#p{part}", text[start:end], chunk.score)
        start, part = end, part + 1


def split_chunk(chunk: ChunkRef, budget: PackBudget) -> list[ChunkRef]:
    """The pieces ``pack_batches`` makes of one chunk (itself if it fits), ids ``<id>#p<n>``."""
    return list(_pieces(chunk, budget, _max_chars(budget)))


def pack_batches(
    chunks: Sequence[ChunkRef], budget: PackBudget, top_k: int | None = None
) -> list[list[ChunkRef]]:
    """Batches of chunks, none over ``budget`` (see the module docstring)."""
    max_chars = _max_chars(budget)
    if max_chars < 1:
        raise ValueError(f"budget of {budget.input_tokens} tokens cannot hold any text")
    ranked = sorted(chunks, key=lambda c: (-c.score, c.chunk_id))
    if top_k is not None:
        ranked = ranked[: max(0, top_k)]

    batches: list[list[ChunkRef]] = []
    current: list[ChunkRef] = []
    used = 0
    for chunk in ranked:
        for piece in _pieces(chunk, budget, max_chars):
            cost = packed_tokens(piece.text)
            if current and used + cost > budget.input_tokens:
                batches.append(current)
                current, used = [], 0
            current.append(piece)
            used += cost
    if current:
        batches.append(current)
    return batches

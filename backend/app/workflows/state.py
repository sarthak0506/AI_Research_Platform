"""LangGraph state (spec §6.3). It holds ids and small LLM outputs only, never fetched web text:
nodes load text from Postgres, so checkpoints stay small and contain no untrusted content."""

import operator
import uuid
from typing import Annotated, Any, NotRequired, TypedDict

STABLE_NS = uuid.UUID("6f1d2c3e-6a59-4d3b-9a43-6a1c0f9b7e21")


def stable_id(*parts: object) -> uuid.UUID:
    """Deterministic id, so a replayed node writes the same rows (``ON CONFLICT DO NOTHING``)."""
    return uuid.uuid5(STABLE_NS, ":".join(str(p) for p in parts))


def merge_ids(left: list[str] | None, right: list[str] | None) -> list[str]:
    """Union preserving first-seen order (dedupe for sources and findings)."""
    return list(dict.fromkeys([*(left or []), *(right or [])]))


class ResearchState(TypedDict):
    run_id: str
    user_id: str
    topic: str
    mode: str
    sub_question_ids: NotRequired[list[str]]
    candidates_by_sq: NotRequired[dict[str, list[str]]]
    source_ids: NotRequired[Annotated[list[str], merge_ids]]
    selected_source_ids: NotRequired[list[str]]
    chunk_ids_by_sq: NotRequired[dict[str, list[str]]]
    finding_ids: NotRequired[Annotated[list[str], merge_ids]]
    draft: NotRequired[dict[str, Any]]
    verification: NotRequired[dict[str, Any]]
    report_id: NotRequired[str]
    warnings: NotRequired[Annotated[list[dict[str, Any]], operator.add]]
    # Later phases fill these (spec §6.3); None until then.
    evaluation: NotRequired[dict[str, Any] | None]
    guardrail_events: NotRequired[list[dict[str, Any]] | None]

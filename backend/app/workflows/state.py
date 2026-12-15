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


def merge_dicts(
    left: dict[str, list[str]] | None, right: dict[str, list[str]] | None
) -> dict[str, list[str]]:
    """Per-sub-question results from parallel branches; a key's lists are unioned."""
    out = dict(left or {})
    for key, ids in (right or {}).items():
        out[key] = merge_ids(out.get(key), ids)
    return out


class ResearchState(TypedDict):
    run_id: str
    user_id: str
    topic: str
    mode: str
    sub_question_ids: NotRequired[list[str]]
    candidates_by_sq: NotRequired[Annotated[dict[str, list[str]], merge_dicts]]
    source_ids: NotRequired[Annotated[list[str], merge_ids]]
    selected_source_ids: NotRequired[list[str]]
    chunk_ids_by_sq: NotRequired[dict[str, list[str]]]
    extraction_batches: NotRequired[list[dict[str, Any]]]  # [{"sq_id", "chunk_ids"}], packed
    extracted_chunk_ids: NotRequired[Annotated[list[str], merge_ids]]  # never extracted twice
    gap_queries: NotRequired[dict[str, list[str]]]  # targeted_search: sq_id -> new queries
    finding_ids: NotRequired[Annotated[list[str], merge_ids]]
    digest: NotRequired[dict[str, Any]]  # synthesize: representatives, conflicts, coverage, gaps
    draft: NotRequired[dict[str, Any]]
    verification: NotRequired[dict[str, Any]]
    report_id: NotRequired[str]
    cache_hit: NotRequired[bool]  # cache_lookup: True ends the run with an earlier report
    loops: NotRequired[dict[str, int]]  # {"search": n, "write": m}: verify loops taken (§6.5)
    warnings: NotRequired[Annotated[list[dict[str, Any]], operator.add]]
    # Branch payloads (``Send``): set only in a branch's own input, never merged into the run state
    sq_id: NotRequired[str]
    page_budget: NotRequired[int]
    queries: NotRequired[list[str]]  # a gap-loop branch searches only its new queries
    chunk_ids: NotRequired[list[str]]
    # Later phases fill these (spec §6.3); None until then.
    evaluation: NotRequired[dict[str, Any] | None]
    guardrail_events: NotRequired[list[dict[str, Any]] | None]

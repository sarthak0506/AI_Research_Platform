"""Metrics counted where rows are written, so every code path that records a guardrail event, a
cache lookup or an evaluation is counted once, without instrumenting each call site."""

from typing import Any

from sqlalchemy import event

from app.db.models import CacheLookup, Evaluation, GuardrailEvent
from app.observability import metrics


def _guardrail(_mapper: Any, _conn: Any, row: GuardrailEvent) -> None:
    metrics.GUARDRAIL_EVENTS_TOTAL.labels(row.stage, row.action).inc()


def _cache_lookup(_mapper: Any, _conn: Any, row: CacheLookup) -> None:
    metrics.CACHE_LOOKUPS_TOTAL.labels(row.decision, row.reason or "").inc()
    if row.top_similarity is not None:
        metrics.CACHE_SIMILARITY.observe(float(row.top_similarity))


def _evaluation(_mapper: Any, _conn: Any, row: Evaluation) -> None:
    if row.overall_score is not None:
        metrics.EVALUATION_OVERALL_SCORE.observe(float(row.overall_score))


HOOKS = ((GuardrailEvent, _guardrail), (CacheLookup, _cache_lookup), (Evaluation, _evaluation))


def install() -> None:
    """Register the row hooks (idempotent; called by the api and the worker at start)."""
    for model, hook in HOOKS:
        if not event.contains(model, "after_insert", hook):
            event.listen(model, "after_insert", hook)

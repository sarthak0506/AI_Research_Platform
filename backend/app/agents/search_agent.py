"""search_subquestion (spec §5.1): search, fetch safely, extract, chunk, embed and store sources.

Sources are shared across runs (keyed on canonical URL); a source already stored with embedded
chunks is reused instead of fetched again. Fetched text goes to Postgres only, never into state.
"""

import asyncio
import hashlib
import uuid
from collections import Counter
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit

import httpx
import structlog
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from app.db.models import RunSource, Source, SourceChunk, SubQuestion
from app.guardrails import GuardContext
from app.guardrails.text import sanitize_retrieved
from app.guardrails.tools import (
    ToolRefusal,
    authorize_tool,
    fetch_refusal,
    host_of,
    refusal_rows,
)
from app.observability import metrics
from app.research.credibility import SourceMeta, score_credibility
from app.tools.extract import chunk_text, extract_text
from app.tools.fetch import FetchRefused
from app.tools.ml_client import MlServiceError
from app.tools.search.base import SearchHit, search_all
from app.tools.url_policy import canonicalize_url, check_url
from app.workflows.control import ensure_not_cancelled
from app.workflows.deps import GraphDeps
from app.workflows.state import ResearchState

log = structlog.get_logger(__name__)

HITS_PER_PROVIDER = 5
MAX_CHUNKS_PER_SOURCE = 40
MIN_ABSTRACT_CHARS = 200
# extract.py page quality below this reads as a listing/SEO page, not an article (builder's call:
# little prose and no metadata; an API abstract has no page quality and is never a listing)
LISTING_QUALITY = 0.35


async def load_sub_questions(deps: GraphDeps, run_id: str) -> list[SubQuestion]:
    async with deps.sessions() as session:
        rows = await session.scalars(
            select(SubQuestion)
            .where(SubQuestion.run_id == uuid.UUID(run_id))
            .order_by(SubQuestion.ordinal)
        )
        return list(rows)


async def _candidates(
    deps: GraphDeps,
    sq: SubQuestion,
    failures: Counter[str],
    queries: list[str] | None = None,
    refused: list[ToolRefusal] | None = None,
) -> list[tuple[str, SearchHit]]:
    """Search hits as (canonical URL, hit), deduplicated; a URL the static policy refuses is
    dropped and, when ``refused`` is given, recorded there."""
    authorize_tool("search", "web_search")
    hits: list[SearchHit] = []
    for query in queries or sq.queries:
        found, failed = await search_all(deps.providers, query, HITS_PER_PROVIDER)
        hits += found
        failures.update(f"{provider}:{reason}" for provider, reason in failed)
    seen: set[str] = set()
    out: list[tuple[str, SearchHit]] = []
    for hit in hits:
        try:
            canonical = canonicalize_url(hit.url)
        except ValueError:
            continue
        if canonical in seen:
            continue
        decision = check_url(canonical)
        if not decision.allowed:
            if refused is not None:
                refused.append(
                    ToolRefusal("search", "fetch_url", decision.reason, host_of(hit.url))
                )
            continue
        seen.add(canonical)
        out.append((canonical, hit))
    return out


async def _existing_sources(deps: GraphDeps, urls: list[str]) -> dict[str, uuid.UUID]:
    """Sources already stored with embedded chunks: reused without fetching."""
    async with deps.sessions() as session:
        rows = await session.execute(
            select(Source.canonical_url, Source.id).where(
                Source.canonical_url.in_(urls),
                select(SourceChunk.id)
                .where(SourceChunk.source_id == Source.id, SourceChunk.embedding.is_not(None))
                .exists(),
            )
        )
        return {url: sid for url, sid in rows.all()}


async def _store(
    deps: GraphDeps, canonical: str, hit: SearchHit, text: str, meta: dict[str, Any]
) -> uuid.UUID:
    text, removed = sanitize_retrieved(text)  # before chunking: hidden content never stored
    chunks = chunk_text(text)[:MAX_CHUNKS_PER_SOURCE]
    vectors = await deps.ml.embed([c.text for c in chunks])
    values = {
        "canonical_url": canonical,
        "url": meta.get("final_url") or hit.url,
        "domain": (urlsplit(canonical).hostname or "").removeprefix("www."),
        "title": meta.get("title") or hit.title or None,
        "authors": meta.get("authors", []),
        "published_at": meta.get("published_at") or hit.published_at,
        "fetched_at": datetime.now(UTC),
        "content_hash": hashlib.sha256(text.encode()).hexdigest(),
        "source_type": hit.source_type,
        "language": meta.get("language"),
        "doi": hit.doi,
        "citation_count": hit.citation_count,
        "http_status": meta.get("status"),
        "extraction_quality": meta.get("quality"),
        "metadata": {
            "provider": hit.provider,
            "text_from": meta.get("text_from", "page"),
            **({"sanitized": removed} if removed else {}),
        },
    }
    values["credibility_score"] = score_credibility(
        SourceMeta(
            domain=values["domain"],
            source_type=hit.source_type,
            published_at=values["published_at"],
            citation_count=hit.citation_count,
            has_author=bool(values["authors"]),
            has_date=bool(values["published_at"]),
            text_chars=len(text),
            is_listing=meta.get("quality") is not None and meta["quality"] < LISTING_QUALITY,
        ),
        deps.credibility,
        datetime.now(UTC),
    )
    async with deps.sessions() as session:
        source_id: uuid.UUID = (
            await session.execute(
                insert(Source)
                .values(values)
                .on_conflict_do_update(
                    index_elements=[Source.canonical_url],
                    set_={
                        "fetched_at": values["fetched_at"],
                        "http_status": values["http_status"],
                        "credibility_score": values["credibility_score"],
                    },
                )
                .returning(Source.id)
            )
        ).scalar_one()
        await session.execute(
            insert(SourceChunk)
            .values(
                [
                    {
                        "source_id": source_id,
                        "ordinal": c.ordinal,
                        "text": c.text,
                        "token_count": c.token_count,
                        "embedding": v,
                        "char_start": c.char_start,
                        "char_end": c.char_end,
                    }
                    for c, v in zip(chunks, vectors, strict=True)
                ]
            )
            .on_conflict_do_nothing()
        )
        await session.commit()
    metrics.RETRIEVED_CHUNKS_TOTAL.inc(len(chunks))
    return source_id


async def _ingest(
    deps: GraphDeps, canonical: str, hit: SearchHit, sem: asyncio.Semaphore, skipped: Counter[str]
) -> uuid.UUID | None:
    text, meta, reason = None, {}, "empty"
    async with sem:
        try:
            fetched = await deps.fetcher.fetch(canonical)
            doc = await asyncio.to_thread(
                extract_text, fetched.body, fetched.content_type, fetched.final_url
            )
            if doc is not None:
                text = doc.text
                meta = {
                    "final_url": fetched.final_url,
                    "title": doc.title,
                    "authors": doc.authors,
                    "published_at": doc.published_at,
                    "language": doc.language,
                    "quality": doc.quality,
                    "status": fetched.status,
                }
        except FetchRefused as exc:
            reason = exc.reason
        except httpx.HTTPError as exc:
            reason = type(exc).__name__
    if text is None and hit.source_type != "web" and len(hit.snippet) >= MIN_ABSTRACT_CHARS:
        text, meta = f"{hit.title}\n\n{hit.snippet}", {"text_from": "abstract"}  # API abstract
    if text is None:
        skipped[reason] += 1
        return None
    try:
        return await _store(deps, canonical, hit, text, meta)
    except MlServiceError:
        skipped["embedding_failed"] += 1
        return None


async def search_subquestion(state: ResearchState, deps: GraphDeps) -> dict[str, Any]:
    """One branch per sub-question (``Send``); ``page_budget`` is this branch's share of pages."""
    run_id = uuid.UUID(state["run_id"])
    sq_id = uuid.UUID(state["sq_id"])
    async with deps.sessions() as session:
        sq = await session.get(SubQuestion, sq_id)
    if sq is None:
        raise LookupError(f"sub-question {sq_id} missing; plan_research writes it first")
    failures: Counter[str] = Counter()
    refused: list[ToolRefusal] = []
    candidates = await _candidates(deps, sq, failures, state.get("queries"), refused)
    order = candidates[: state["page_budget"]]
    allowed = {canonical for canonical, _ in candidates}

    existing = await _existing_sources(deps, [c for c, _ in order])
    skipped: Counter[str] = Counter()

    async def one(canonical: str, hit: SearchHit) -> uuid.UUID | None:
        if canonical in existing:
            return existing[canonical]
        await ensure_not_cancelled(deps.events.client, state["run_id"])  # before every fetch
        authorize_tool("search", "fetch_url")
        if refusal := fetch_refusal(canonical, allowed):
            refused.append(refusal)
            return None
        async with deps.url_lock(canonical):
            if found := await _existing_sources(deps, [canonical]):
                return found[canonical]
            return await _ingest(deps, canonical, hit, deps.fetch_semaphore(), skipped)

    source_ids = await asyncio.gather(*(one(c, h) for c, h in order))
    stored = list(dict.fromkeys(s for s in source_ids if s is not None))
    if refused:
        async with deps.sessions() as session:
            session.add_all(refusal_rows(refused, GuardContext(run_id=state["run_id"])))
            await session.commit()
    if stored:
        async with deps.sessions() as session:
            await session.execute(
                insert(RunSource)
                .values(  # key order: parallel branches that share sources cannot deadlock
                    [
                        {"run_id": run_id, "source_id": s, "sub_question_id": sq_id}
                        for s in sorted(stored)
                    ]
                )
                .on_conflict_do_nothing()
            )
            await session.commit()
    warnings: list[dict[str, Any]] = []
    if skipped:
        warnings.append(
            {
                "code": "pages_skipped",
                "sub_question": sq.sq_key,
                "count": sum(skipped.values()),
                "reasons": dict(skipped),
            }
        )
    if refused:
        warnings.append(
            {
                "code": "urls_refused",
                "sub_question": sq.sq_key,
                "count": len(refused),
                "reasons": dict(Counter(r.reason for r in refused)),
            }
        )
    if failures:
        warnings.append(
            {"code": "search_provider_errors", "sub_question": sq.sq_key, "errors": dict(failures)}
        )
    return {
        "source_ids": [str(s) for s in stored],
        "candidates_by_sq": {str(sq_id): [str(s) for s in stored]},
        "warnings": warnings,
        "_details": {
            "gap_loop": bool(state.get("queries")),
            "candidates": len(order),
            "reused": len(existing),
            "sources": len(stored),
            "skipped": dict(skipped),
        },
    }

"""search_subquestion (spec §5.1): search, fetch safely, extract, chunk, embed and store sources.

Sources are shared across runs (keyed on canonical URL); a source already stored with embedded
chunks is reused instead of fetched again. Fetched text goes to Postgres only, never into state.
"""

import asyncio
import hashlib
import uuid
from collections import Counter
from datetime import UTC, datetime
from itertools import zip_longest
from typing import Any
from urllib.parse import urlsplit

import httpx
import structlog
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from app.db.models import RunSource, Source, SourceChunk, SubQuestion
from app.tools.extract import chunk_text, extract_text
from app.tools.fetch import FetchRefused
from app.tools.ml_client import MlServiceError
from app.tools.search.base import SearchHit, search_all
from app.tools.url_policy import canonicalize_url, check_url
from app.workflows.deps import GraphDeps
from app.workflows.state import ResearchState

log = structlog.get_logger(__name__)

HITS_PER_PROVIDER = 5
MAX_CHUNKS_PER_SOURCE = 40
MIN_ABSTRACT_CHARS = 200


async def load_sub_questions(deps: GraphDeps, run_id: str) -> list[SubQuestion]:
    async with deps.sessions() as session:
        rows = await session.scalars(
            select(SubQuestion)
            .where(SubQuestion.run_id == uuid.UUID(run_id))
            .order_by(SubQuestion.ordinal)
        )
        return list(rows)


async def _candidates(
    deps: GraphDeps, sq: SubQuestion, failures: Counter[str]
) -> list[tuple[str, SearchHit]]:
    hits: list[SearchHit] = []
    for query in sq.queries:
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
        if canonical in seen or not check_url(canonical).allowed:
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
        "metadata": {"provider": hit.provider, "text_from": meta.get("text_from", "page")},
    }
    async with deps.sessions() as session:
        source_id: uuid.UUID = (
            await session.execute(
                insert(Source)
                .values(values)
                .on_conflict_do_update(
                    index_elements=[Source.canonical_url],
                    set_={"fetched_at": values["fetched_at"], "http_status": values["http_status"]},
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
    limits = deps.limits(state["mode"])
    run_id = uuid.UUID(state["run_id"])
    sub_questions = await load_sub_questions(deps, state["run_id"])
    failures: Counter[str] = Counter()
    per_sq = {sq.id: await _candidates(deps, sq, failures) for sq in sub_questions}

    # interleave sub-questions so the page budget is shared fairly, then cap pages (spec §4.5)
    order: list[tuple[uuid.UUID, str, SearchHit]] = []
    seen: set[str] = set()
    for row in zip_longest(*[[(sq_id, c, h) for c, h in items] for sq_id, items in per_sq.items()]):
        for item in row:
            if item is not None and item[1] not in seen:
                seen.add(item[1])
                order.append(item)
    order = order[: limits.max_pages_fetched]

    existing = await _existing_sources(deps, [c for _, c, _ in order])
    sem = asyncio.Semaphore(deps.fetch_concurrency)
    skipped: Counter[str] = Counter()

    async def one(canonical: str, hit: SearchHit) -> uuid.UUID | None:
        if canonical in existing:
            return existing[canonical]
        return await _ingest(deps, canonical, hit, sem, skipped)

    source_ids = await asyncio.gather(*(one(c, h) for _, c, h in order))
    by_sq: dict[str, list[str]] = {str(sq.id): [] for sq in sub_questions}
    links = []
    for (sq_id, _, _), source_id in zip(order, source_ids, strict=True):
        if source_id is not None:
            by_sq[str(sq_id)].append(str(source_id))
            links.append({"run_id": run_id, "source_id": source_id, "sub_question_id": sq_id})
    if links:
        async with deps.sessions() as session:
            await session.execute(insert(RunSource).values(links).on_conflict_do_nothing())
            await session.commit()

    warnings: list[dict[str, Any]] = []
    if skipped:
        warnings.append(
            {"code": "pages_skipped", "count": sum(skipped.values()), "reasons": dict(skipped)}
        )
    if failures:
        warnings.append({"code": "search_provider_errors", "errors": dict(failures)})
    stored = [s for s in dict.fromkeys(str(s) for s in source_ids if s is not None)]
    return {
        "source_ids": stored,
        "candidates_by_sq": by_sq,
        "warnings": warnings,
        "_details": {
            "candidates": len(order),
            "reused": len(existing),
            "sources": len(stored),
            "skipped": dict(skipped),
        },
    }

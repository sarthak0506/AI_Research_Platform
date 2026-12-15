"""Admin read models (spec §18.4-18.7, plan T9.5). Every figure comes from the app's own tables and
Valkey, so the admin pages work without Langfuse or Prometheus. Nothing here returns a prompt,
a model answer, a password hash, a token or a Valkey value."""

import hashlib
import uuid
from collections import Counter
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy import Float, and_, cast, desc, func, literal_column, select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config_files import ConfigError
from app.db.models import (
    AgentExecution,
    AuditLog,
    CacheLookup,
    Evaluation,
    EvaluationMetric,
    GuardrailEvent,
    LlmAliasOverride,
    LlmCall,
    ResearchRun,
    SemanticCacheEntry,
    User,
)
from app.llm.aliases import AliasDisabled, AliasOverride, LlmConfig, resolve_alias
from app.llm.breaker import CircuitBreaker
from app.llm.overrides import load_overrides

ACTIVE = ("queued", "running", "awaiting_input")
VALKEY_SCAN_LIMIT = 50_000  # keys counted per request at most; the count says if it was cut


def utcnow() -> datetime:
    return datetime.now(UTC)


def ip_hash(ip: str) -> str:
    return hashlib.sha256(ip.encode()).hexdigest() if ip else ""


# --- response models ------------------------------------------------------------------------


class OverviewOut(BaseModel):
    users: int
    active_runs: int
    runs_24h: dict[str, int]  # status -> count
    llm_calls_24h: int
    llm_errors_24h: int
    tokens_24h: int
    est_cost_usd_24h: float
    cache_hit_rate_7d: float | None
    avg_overall_score_7d: float | None
    guardrail_events_24h: int
    failed_runs_24h: int


class ActiveRunOut(BaseModel):
    run_id: uuid.UUID
    user_id: uuid.UUID
    topic: str
    mode: str
    status: str
    current_node: str | None
    created_at: datetime
    started_at: datetime | None
    llm_calls: int
    input_tokens: int
    output_tokens: int


class RunRowOut(BaseModel):
    run_id: uuid.UUID
    user_id: uuid.UUID
    topic: str
    mode: str
    status: str
    cache_hit: bool
    fallback_used: bool
    llm_calls: int
    tokens: int
    est_cost_usd: float
    created_at: datetime
    finished_at: datetime | None
    error_code: str | None


class AgentStepOut(BaseModel):
    node: str
    agent: str
    branch_key: str | None
    attempt: int
    status: str
    started_at: datetime
    duration_ms: int | None
    input_tokens: int
    output_tokens: int
    llm_calls: int
    error: str | None


class LlmCallOut(BaseModel):
    node: str
    alias: str
    provider: str
    model: str
    prompt_name: str | None
    prompt_version: str | None
    status: str
    http_status: int | None
    attempt: int
    fallback_used: bool
    input_tokens: int
    output_tokens: int
    latency_ms: int
    est_cost_usd: float
    created_at: datetime


class RunDetailOut(BaseModel):
    run: RunRowOut
    trace_id: str | None
    trace_url: str | None  # only when tracing is on
    warnings: list[dict[str, Any]]
    error_message: str | None
    agents: list[AgentStepOut]
    llm_calls: list[LlmCallOut]


class AgentPerfOut(BaseModel):
    agent: str
    executions: int
    failures: int
    retries: int
    p50_ms: float | None
    p95_ms: float | None
    avg_tokens: float
    llm_calls: int


class ValkeyStatsOut(BaseModel):
    used_memory: int
    used_memory_human: str
    maxmemory: int
    maxmemory_policy: str
    evicted_keys: int
    keyspace_hits: int
    keyspace_misses: int
    keys_by_prefix: dict[str, int]
    keys_scanned: int
    scan_truncated: bool


class CacheStatsAdminOut(BaseModel):
    days: int
    entries_active: int
    entries_invalidated: int
    entries_expired: int
    lookups: dict[str, int]  # decision -> count
    hit_ratio: float | None
    near_miss_ratio: float | None
    reasons: dict[str, int]
    similarity_histogram: dict[str, int]  # bucket lower bound (0.05 steps from 0.5) -> count


class MemoryStatsOut(BaseModel):
    stm_recent_query_lists: int
    ltm_items: dict[str, int]  # kind -> count; long-term memory is not built yet
    cache: CacheStatsAdminOut
    storage_bytes: dict[str, int]  # table -> total size


class GuardrailEventOut(BaseModel):
    id: uuid.UUID
    run_id: uuid.UUID | None
    stage: str
    action: str
    detector: str
    rule: str
    score: float | None
    severity: str | None
    environment: str
    excerpt: str | None
    created_at: datetime


class GuardrailEventsOut(BaseModel):
    total: int
    by_stage: dict[str, int]
    by_action: dict[str, int]
    by_detector: dict[str, int]
    events: list[GuardrailEventOut]


class ErrorOut(BaseModel):
    kind: str  # run | agent | llm
    at: datetime
    run_id: uuid.UUID | None
    code: str
    message: str


class AuditOut(BaseModel):
    id: uuid.UUID
    actor_user_id: uuid.UUID | None
    actor_email: str | None
    action: str
    entity_type: str
    entity_id: str | None
    details: dict[str, Any]
    created_at: datetime


class EvaluationsAdminOut(BaseModel):
    days: int
    count: int
    distribution: dict[str, int]  # "0-9" ... "90-100" -> count
    bands: dict[str, int]
    daily_avg: list[dict[str, Any]]  # {day, avg, count}
    failing_metrics: list[dict[str, Any]]  # {name, label, failed, total}


class ProfileStatusOut(BaseModel):
    profile: str
    model: str
    provider: str
    local: bool
    breaker: str
    breaker_open_until: float | None
    requests_today: int
    tokens_today: int
    limits: dict[str, int]
    remaining_reported: dict[str, float]
    last_call_status: str | None
    last_call_at: datetime | None


class GatewayStatusOut(BaseModel):
    profiles: list[ProfileStatusOut]
    calls_24h: int
    fallback_rate_24h: float | None


class UsageRowOut(BaseModel):
    day: str
    alias: str
    model: str
    calls: int
    errors: int
    input_tokens: int
    output_tokens: int
    est_cost_usd: float
    p50_ms: float | None
    p95_ms: float | None


class AliasOut(BaseModel):
    alias: str
    enabled: bool
    chain: list[dict[str, str]]  # [{profile, model, provider}]
    overridden: bool
    override: dict[str, Any] | None
    error: str | None = None


class AliasPatchIn(BaseModel):
    """Profile names from the LLM config only; ``reset`` drops the override."""

    primary: str | None = Field(default=None, max_length=64)
    fallbacks: list[str] | None = Field(default=None, max_length=8)
    enabled: bool = True
    reset: bool = False


# --- service --------------------------------------------------------------------------------


def _score_buckets(rows: Any) -> dict[str, int]:
    """Every 10-point range from 0-9 to 90-100, empty ones too (a histogram shows its gaps)."""
    counts = {int(b): int(n) for b, n in rows}
    return {(f"{b * 10}-{b * 10 + 9}" if b < 9 else "90-100"): counts.get(b, 0) for b in range(10)}


def _similarity_buckets(rows: Any) -> dict[str, int]:
    """Buckets of 0.05 from 0.50 (everything lower is counted there) to 1.00, empty ones too."""
    counts = {int(b): int(n) for b, n in rows}
    return {f"{b / 20:.2f}": counts.get(b, 0) for b in range(10, 21)}


def _f(value: Any) -> float:
    return float(value) if value is not None else 0.0


def _provider(model_id: str) -> str:
    return model_id.split("/", 1)[0] if "/" in model_id else "unknown"


class AdminService:
    def __init__(self, session: AsyncSession, valkey: Any = None) -> None:
        self.session = session
        self.valkey = valkey

    async def overview(self) -> OverviewOut:
        s, now = self.session, utcnow()
        day, week = now - timedelta(days=1), now - timedelta(days=7)
        users = await s.scalar(
            select(func.count()).select_from(User).where(User.deleted_at.is_(None))
        )
        active = await s.scalar(select(func.count()).where(ResearchRun.status.in_(ACTIVE)))
        runs = dict(
            (
                await s.execute(
                    select(ResearchRun.status, func.count())
                    .where(ResearchRun.created_at >= day)
                    .group_by(ResearchRun.status)
                )
            ).all()
        )
        llm = (
            await s.execute(
                select(
                    func.count(),
                    func.count().filter(LlmCall.status != "ok"),
                    func.coalesce(func.sum(LlmCall.input_tokens + LlmCall.output_tokens), 0),
                    func.coalesce(func.sum(LlmCall.est_cost_usd), 0),
                ).where(LlmCall.created_at >= day)
            )
        ).one()
        lookups = (
            await s.execute(
                select(func.count(), func.count().filter(CacheLookup.decision == "hit")).where(
                    CacheLookup.created_at >= week
                )
            )
        ).one()
        score = await s.scalar(
            select(func.avg(Evaluation.overall_score)).where(Evaluation.created_at >= week)
        )
        guard = await s.scalar(select(func.count()).where(GuardrailEvent.created_at >= day))
        return OverviewOut(
            users=users or 0,
            active_runs=active or 0,
            runs_24h={str(k): int(v) for k, v in runs.items()},
            llm_calls_24h=int(llm[0]),
            llm_errors_24h=int(llm[1]),
            tokens_24h=int(llm[2]),
            est_cost_usd_24h=round(_f(llm[3]), 6),
            cache_hit_rate_7d=(lookups[1] / lookups[0]) if lookups[0] else None,
            avg_overall_score_7d=round(float(score), 1) if score is not None else None,
            guardrail_events_24h=guard or 0,
            failed_runs_24h=int(runs.get("failed", 0)),
        )

    async def active_runs(self) -> list[ActiveRunOut]:
        latest = (
            select(AgentExecution.run_id, AgentExecution.node)
            .ext(distinct_on(AgentExecution.run_id))
            .order_by(AgentExecution.run_id, desc(AgentExecution.started_at))
            .subquery()
        )
        rows = await self.session.execute(
            select(ResearchRun, latest.c.node)
            .outerjoin(latest, latest.c.run_id == ResearchRun.id)
            .where(ResearchRun.status.in_(ACTIVE))
            .order_by(ResearchRun.created_at)
            .limit(200)
        )
        return [
            ActiveRunOut(
                run_id=run.id,
                user_id=run.user_id,
                topic=run.topic_masked[:200],
                mode=run.mode,
                status=run.status,
                current_node=node,
                created_at=run.created_at,
                started_at=run.started_at,
                llm_calls=run.llm_calls,
                input_tokens=run.input_tokens,
                output_tokens=run.output_tokens,
            )
            for run, node in rows.all()
        ]

    @staticmethod
    def _run_row(run: ResearchRun) -> RunRowOut:
        return RunRowOut(
            run_id=run.id,
            user_id=run.user_id,
            topic=run.topic_masked[:200],
            mode=run.mode,
            status=run.status,
            cache_hit=run.cache_hit,
            fallback_used=run.fallback_used,
            llm_calls=run.llm_calls,
            tokens=run.input_tokens + run.output_tokens,
            est_cost_usd=_f(run.est_cost_usd),
            created_at=run.created_at,
            finished_at=run.finished_at,
            error_code=run.error_code,
        )

    async def runs(
        self, status: str | None, mode: str | None, limit: int, offset: int
    ) -> list[RunRowOut]:
        q = select(ResearchRun).order_by(desc(ResearchRun.created_at)).limit(limit).offset(offset)
        if status:
            q = q.where(ResearchRun.status == status)
        if mode:
            q = q.where(ResearchRun.mode == mode)
        return [self._run_row(r) for r in await self.session.scalars(q)]

    async def run_detail(self, run_id: uuid.UUID) -> RunDetailOut | None:
        run = await self.session.get(ResearchRun, run_id)
        if run is None:
            return None
        agents = await self.session.scalars(
            select(AgentExecution)
            .where(AgentExecution.run_id == run_id)
            .order_by(AgentExecution.started_at)
        )
        calls = await self.session.scalars(
            select(LlmCall).where(LlmCall.run_id == run_id).order_by(LlmCall.created_at)
        )
        return RunDetailOut(
            run=self._run_row(run),
            trace_id=run.trace_id,
            trace_url=None,  # the route adds the Langfuse link when tracing is on
            warnings=run.warnings or [],
            error_message=run.error_message,
            agents=[
                AgentStepOut(
                    node=a.node,
                    agent=a.agent,
                    branch_key=a.branch_key,
                    attempt=a.attempt,
                    status=a.status,
                    started_at=a.started_at,
                    duration_ms=a.duration_ms,
                    input_tokens=a.input_tokens,
                    output_tokens=a.output_tokens,
                    llm_calls=a.llm_calls,
                    error=(a.error or None) and a.error[:500],
                )
                for a in agents
            ],
            llm_calls=[
                LlmCallOut(
                    node=c.node,
                    alias=c.alias,
                    provider=c.provider,
                    model=c.model,
                    prompt_name=c.prompt_name,
                    prompt_version=c.prompt_version,
                    status=c.status,
                    http_status=c.http_status,
                    attempt=c.attempt,
                    fallback_used=c.fallback_used,
                    input_tokens=c.input_tokens,
                    output_tokens=c.output_tokens,
                    latency_ms=c.latency_ms,
                    est_cost_usd=_f(c.est_cost_usd),
                    created_at=c.created_at,
                )
                for c in calls
            ],
        )

    async def agent_performance(self, days: int) -> list[AgentPerfOut]:
        since = utcnow() - timedelta(days=days)
        a = AgentExecution
        rows = await self.session.execute(
            select(
                a.agent,
                func.count(),
                func.count().filter(a.status == "failed"),
                func.count().filter(a.attempt > 1),
                func.percentile_cont(0.5).within_group(a.duration_ms),
                func.percentile_cont(0.95).within_group(a.duration_ms),
                func.avg(a.input_tokens + a.output_tokens),
                func.coalesce(func.sum(a.llm_calls), 0),
            )
            .where(a.started_at >= since)
            .group_by(a.agent)
            .order_by(a.agent)
        )
        return [
            AgentPerfOut(
                agent=agent,
                executions=n,
                failures=failed,
                retries=retried,
                p50_ms=round(float(p50), 1) if p50 is not None else None,
                p95_ms=round(float(p95), 1) if p95 is not None else None,
                avg_tokens=round(_f(tokens), 1),
                llm_calls=int(calls),
            )
            for agent, n, failed, retried, p50, p95, tokens, calls in rows.all()
        ]

    async def valkey_stats(self) -> ValkeyStatsOut:
        memory = await self.valkey.info("memory")
        stats = await self.valkey.info("stats")
        prefixes: Counter[str] = Counter()
        scanned, truncated = 0, False
        async for key in self.valkey.scan_iter(count=1000):
            name = key.decode() if isinstance(key, bytes) else str(key)
            prefixes[name.split(":", 1)[0] if ":" in name else "(none)"] += 1
            scanned += 1
            if scanned >= VALKEY_SCAN_LIMIT:
                truncated = True
                break
        return ValkeyStatsOut(
            used_memory=int(memory.get("used_memory", 0)),
            used_memory_human=str(memory.get("used_memory_human", "")),
            maxmemory=int(memory.get("maxmemory", 0)),
            maxmemory_policy=str(memory.get("maxmemory_policy", "")),
            evicted_keys=int(stats.get("evicted_keys", 0)),
            keyspace_hits=int(stats.get("keyspace_hits", 0)),
            keyspace_misses=int(stats.get("keyspace_misses", 0)),
            keys_by_prefix=dict(prefixes.most_common()),
            keys_scanned=scanned,
            scan_truncated=truncated,
        )

    async def cache_stats(self, days: int) -> CacheStatsAdminOut:
        s, now = self.session, utcnow()
        since = now - timedelta(days=days)
        e = SemanticCacheEntry
        entries = (
            await s.execute(
                select(
                    func.count().filter(and_(e.invalidated_at.is_(None), e.expires_at > now)),
                    func.count().filter(e.invalidated_at.is_not(None)),
                    func.count().filter(and_(e.invalidated_at.is_(None), e.expires_at <= now)),
                )
            )
        ).one()
        lookups = dict(
            (
                await s.execute(
                    select(CacheLookup.decision, func.count())
                    .where(CacheLookup.created_at >= since)
                    .group_by(CacheLookup.decision)
                )
            ).all()
        )
        reasons = dict(
            (
                await s.execute(
                    select(CacheLookup.reason, func.count())
                    .where(CacheLookup.created_at >= since)
                    .group_by(CacheLookup.reason)
                )
            ).all()
        )
        bucket = func.least(
            func.greatest(func.floor(cast(CacheLookup.top_similarity, Float) * 20), 10), 20
        )
        hist = (
            await s.execute(
                select(bucket, func.count())
                .where(CacheLookup.created_at >= since, CacheLookup.top_similarity.is_not(None))
                .group_by(bucket)
            )
        ).all()
        total = sum(lookups.values())
        return CacheStatsAdminOut(
            days=days,
            entries_active=entries[0],
            entries_invalidated=entries[1],
            entries_expired=entries[2],
            lookups={str(k): int(v) for k, v in lookups.items()},
            hit_ratio=lookups.get("hit", 0) / total if total else None,
            near_miss_ratio=lookups.get("near_miss", 0) / total if total else None,
            reasons={str(k): int(v) for k, v in reasons.items()},
            similarity_histogram=_similarity_buckets(hist),
        )

    async def memory_stats(self) -> MemoryStatsOut:
        recent = 0
        async for _ in self.valkey.scan_iter(match="stm:*:recent", count=1000):
            recent += 1
        sizes: dict[str, int] = {}
        for table in ("semantic_cache_entries", "cache_lookups", "reports", "source_chunks"):
            size = await self.session.scalar(  # fixed table names, not user input
                select(func.pg_total_relation_size(literal_column(f"'{table}'::regclass")))
            )
            sizes[table] = int(size or 0)
        return MemoryStatsOut(
            stm_recent_query_lists=recent,
            ltm_items={},
            cache=await self.cache_stats(30),
            storage_bytes=sizes,
        )

    async def guardrail_events(
        self,
        *,
        stage: str | None,
        detector: str | None,
        action: str | None,
        severity: str | None,
        days: int,
        limit: int,
        offset: int,
    ) -> GuardrailEventsOut:
        g = GuardrailEvent
        where = [g.created_at >= utcnow() - timedelta(days=days)]
        if stage:
            where.append(g.stage == stage)
        if detector:
            where.append(g.detector == detector)
        if action:
            where.append(g.action == action)
        if severity:
            where.append(g.details["severity"].astext == severity)

        async def counts(column: Any) -> dict[str, int]:
            rows = await self.session.execute(
                select(column, func.count()).where(*where).group_by(column)
            )
            return {str(k): int(v) for k, v in rows.all()}

        total = await self.session.scalar(select(func.count()).select_from(g).where(*where))
        events = await self.session.scalars(
            select(g).where(*where).order_by(desc(g.created_at)).limit(limit).offset(offset)
        )
        return GuardrailEventsOut(
            total=total or 0,
            by_stage=await counts(g.stage),
            by_action=await counts(g.action),
            by_detector=await counts(g.detector),
            events=[
                GuardrailEventOut(
                    id=ev.id,
                    run_id=ev.run_id,
                    stage=ev.stage,
                    action=ev.action,
                    detector=ev.detector,
                    rule=ev.rule,
                    score=ev.score,
                    severity=str((ev.details or {}).get("severity") or "") or None,
                    environment=ev.environment,
                    excerpt=(ev.excerpt or None) and ev.excerpt[:300],
                    created_at=ev.created_at,
                )
                for ev in events
            ],
        )

    async def errors(self, limit: int) -> list[ErrorOut]:
        s = self.session
        runs = await s.execute(
            select(
                ResearchRun.id,
                ResearchRun.finished_at,
                ResearchRun.error_code,
                ResearchRun.error_message,
            )
            .where(ResearchRun.status == "failed", ResearchRun.finished_at.is_not(None))
            .order_by(desc(ResearchRun.finished_at))
            .limit(limit)
        )
        agents = await s.execute(
            select(
                AgentExecution.run_id,
                AgentExecution.started_at,
                AgentExecution.node,
                AgentExecution.error,
            )
            .where(AgentExecution.status == "failed")
            .order_by(desc(AgentExecution.started_at))
            .limit(limit)
        )
        calls = await s.execute(
            select(
                LlmCall.run_id,
                LlmCall.created_at,
                LlmCall.status,
                LlmCall.alias,
                LlmCall.provider,
                LlmCall.http_status,
            )
            .where(LlmCall.status != "ok")
            .order_by(desc(LlmCall.created_at))
            .limit(limit)
        )
        out = [
            ErrorOut(
                kind="run",
                at=at or utcnow(),  # never None: the query keeps finished runs only
                run_id=rid,
                code=code or "failed",
                message=(msg or "")[:300],
            )
            for rid, at, code, msg in runs.all()
        ]
        out += [
            ErrorOut(kind="agent", at=at, run_id=rid, code=node, message=(err or "")[:300])
            for rid, at, node, err in agents.all()
        ]
        out += [
            ErrorOut(
                kind="llm",
                at=at,
                run_id=rid,
                code=status,
                message=f"{alias} via {provider}" + (f" (HTTP {http})" if http else ""),
            )
            for rid, at, status, alias, provider, http in calls.all()
        ]
        return sorted(out, key=lambda e: e.at, reverse=True)[:limit]

    async def audit_log(self, action: str | None, limit: int, offset: int) -> list[AuditOut]:
        q = (
            select(AuditLog, User.email)
            .outerjoin(User, User.id == AuditLog.actor_user_id)
            .order_by(desc(AuditLog.created_at))
            .limit(limit)
            .offset(offset)
        )
        if action:
            q = q.where(AuditLog.action == action)
        return [
            AuditOut(
                id=row.id,
                actor_user_id=row.actor_user_id,
                actor_email=email,
                action=row.action,
                entity_type=row.entity_type,
                entity_id=row.entity_id,
                details=row.details or {},
                created_at=row.created_at,
            )
            for row, email in (await self.session.execute(q)).all()
        ]

    async def evaluations(self, days: int) -> EvaluationsAdminOut:
        s, since = self.session, utcnow() - timedelta(days=days)
        ev = Evaluation
        bucket = func.least(func.floor(ev.overall_score / 10), 9)
        dist = (
            await s.execute(
                select(bucket, func.count())
                .where(ev.created_at >= since, ev.overall_score.is_not(None))
                .group_by(bucket)
            )
        ).all()
        bands = (
            await s.execute(
                select(ev.band, func.count()).where(ev.created_at >= since).group_by(ev.band)
            )
        ).all()
        day = func.date_trunc("day", ev.created_at)
        daily = (
            await s.execute(
                select(day, func.avg(ev.overall_score), func.count())
                .where(ev.created_at >= since)
                .group_by(day)
                .order_by(day)
            )
        ).all()
        m = EvaluationMetric
        failing = (
            await s.execute(
                select(m.name, m.label, func.count().filter(m.passed.is_(False)), func.count())
                .join(ev, ev.id == m.evaluation_id)
                .where(ev.created_at >= since)
                .group_by(m.name, m.label)
                .order_by(desc(func.count().filter(m.passed.is_(False))))
            )
        ).all()
        return EvaluationsAdminOut(
            days=days,
            count=sum(int(n) for _, n in bands),
            distribution=_score_buckets(dist),
            bands={str(b): int(n) for b, n in bands},
            daily_avg=[
                {"day": d.date().isoformat(), "avg": round(_f(a), 1), "count": int(n)}
                for d, a, n in daily
            ],
            failing_metrics=[
                {"name": n, "label": label, "failed": int(f), "total": int(t)}
                for n, label, f, t in failing
                if f
            ],
        )

    async def gateway_status(self, config: LlmConfig) -> GatewayStatusOut:
        breaker = CircuitBreaker(self.valkey)
        today = utcnow().strftime("%Y%m%d")
        last = {
            model: (status, at)
            for model, status, at in (
                await self.session.execute(
                    select(LlmCall.model, LlmCall.status, LlmCall.created_at)
                    .ext(distinct_on(LlmCall.model))
                    .order_by(LlmCall.model, desc(LlmCall.created_at))
                )
            ).all()
        }
        profiles = []
        for name, profile in config.models.items():
            state = await breaker.state(name)
            day = await self.valkey.hgetall(f"quota:model:{name}:{today}")
            hdr = await self.valkey.hgetall(f"quota:model:{name}:hdr")
            status, at = last.get(profile.id, (None, None))
            profiles.append(
                ProfileStatusOut(
                    profile=name,
                    model=profile.id,
                    provider=_provider(profile.id),
                    local=profile.local,
                    breaker=state.status,
                    breaker_open_until=state.open_until or None,
                    requests_today=int(day.get("req", 0)),
                    tokens_today=int(day.get("tok", 0)),
                    limits={k: int(v) for k, v in (profile.quota or {}).items()},
                    remaining_reported={
                        k: float(v) for k, v in hdr.items() if k.startswith("remaining_")
                    },
                    last_call_status=status,
                    last_call_at=at,
                )
            )
        since = utcnow() - timedelta(days=1)
        ok = (
            await self.session.execute(
                select(func.count(), func.count().filter(LlmCall.fallback_used.is_(True))).where(
                    LlmCall.created_at >= since, LlmCall.status == "ok"
                )
            )
        ).one()
        calls = await self.session.scalar(select(func.count()).where(LlmCall.created_at >= since))
        return GatewayStatusOut(
            profiles=profiles,
            calls_24h=calls or 0,
            fallback_rate_24h=(ok[1] / ok[0]) if ok[0] else None,
        )

    async def llm_usage(self, days: int) -> list[UsageRowOut]:
        c = LlmCall
        day = func.date_trunc("day", c.created_at)
        rows = await self.session.execute(
            select(
                day,
                c.alias,
                c.model,
                func.count(),
                func.count().filter(c.status != "ok"),
                func.coalesce(func.sum(c.input_tokens), 0),
                func.coalesce(func.sum(c.output_tokens), 0),
                func.coalesce(func.sum(c.est_cost_usd), Decimal(0)),
                func.percentile_cont(0.5).within_group(c.latency_ms),
                func.percentile_cont(0.95).within_group(c.latency_ms),
            )
            .where(c.created_at >= utcnow() - timedelta(days=days))
            .group_by(day, c.alias, c.model)
            .order_by(desc(day), c.alias, c.model)
        )
        return [
            UsageRowOut(
                day=d.date().isoformat(),
                alias=alias,
                model=model,
                calls=n,
                errors=errors,
                input_tokens=int(tin),
                output_tokens=int(tout),
                est_cost_usd=round(_f(cost), 6),
                p50_ms=round(float(p50), 1) if p50 is not None else None,
                p95_ms=round(float(p95), 1) if p95 is not None else None,
            )
            for d, alias, model, n, errors, tin, tout, cost, p50, p95 in rows.all()
        ]

    async def aliases(self, config: LlmConfig) -> list[AliasOut]:
        overrides = await load_overrides(self.session)
        out = []
        for alias in config.aliases:
            override = overrides.get(alias)
            entry = AliasOut(
                alias=alias,
                enabled=override.enabled if override else True,
                chain=[],
                overridden=override is not None,
                override=override.model_dump() if override else None,
            )
            try:
                resolved = resolve_alias(config, alias, {alias: override} if override else None)
                entry.chain = [
                    {"profile": p.name, "model": p.id, "provider": _provider(p.id)}
                    for p in resolved.chain
                ]
            except AliasDisabled:
                entry.error = "disabled by an admin override"
            except ConfigError as exc:  # an override naming a profile no longer in the config
                entry.error = str(exc)
            out.append(entry)
        return out

    async def set_alias_override(
        self, config: LlmConfig, alias: str, body: AliasPatchIn, actor: User, ip: str
    ) -> None:
        """Validate against the LLM config, write (or drop) the override and audit it in one
        transaction. Raises KeyError for an unknown alias and ConfigError for a bad chain."""
        if alias not in config.aliases:
            raise KeyError(alias)
        row = await self.session.get(LlmAliasOverride, alias)
        before = (
            {"primary": row.primary, "fallbacks": row.fallbacks, "enabled": row.enabled}
            if row
            else None
        )
        if body.reset:
            if row is not None:
                await self.session.delete(row)
            after = None
        else:
            override = AliasOverride(
                primary=body.primary, fallbacks=body.fallbacks, enabled=body.enabled
            )
            if override.enabled:
                resolve_alias(config, alias, {alias: override})  # raises on unknown profiles
            if row is None:
                row = LlmAliasOverride(alias=alias)
                self.session.add(row)
            row.primary, row.fallbacks, row.enabled = body.primary, body.fallbacks, body.enabled
            row.updated_by = actor.id
            after = override.model_dump()
        await audit(
            self.session,
            actor,
            "llm_alias_override" if after else "llm_alias_override_reset",
            "llm_alias",
            alias,
            ip,
            {"before": before, "after": after},
        )
        await self.session.commit()


async def audit(
    session: AsyncSession,
    actor: User | None,
    action: str,
    entity_type: str,
    entity_id: str | None,
    ip: str,
    details: dict[str, Any] | None = None,
) -> None:
    """Add one audit row to the session (the caller commits with its own change)."""
    session.add(
        AuditLog(
            actor_user_id=actor.id if actor else None,
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            ip_hash=ip_hash(ip),
            details=details or {},
        )
    )

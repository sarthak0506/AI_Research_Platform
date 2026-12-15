"""The research graph end to end on real Postgres (pgvector, checkpoints) and Valkey.

Only the edges are stubbed: a scripted LLM (it copies real quotes from the chunks it is given),
a fixed search provider, a fetcher serving generated HTML and a hashing embedder. Extraction,
chunking, storage, ranking, quote validation, verification, citations and checkpoints are real.
"""

import hashlib
import json
import math
import os
import re
import uuid
from collections import Counter
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

import pytest
import pytest_asyncio
from app.cache.keys import load_cache_config
from app.cache.semantic_cache import SemanticCache, run_versions
from app.core.errors import ApiError
from app.core.settings import Settings
from app.db.models import (
    AgentExecution,
    Claim,
    Evaluation,
    EvaluationMetric,
    Finding,
    GuardrailEvent,
    LlmCall,
    Report,
    ResearchRun,
    RunSource,
    Source,
    SourceChunk,
    User,
)
from app.db.models import SubQuestion as SubQuestionRow
from app.db.session import make_engine, make_session_factory
from app.evaluation.config import load_evaluation_config
from app.guardrails.providers import LocalGuardrailProvider
from app.llm.aliases import load_llm_config
from app.llm.client import LlmClient, LlmResult
from app.llm.usage import current_execution_id
from app.observability.events import RunEventStream
from app.observability.tracing import NOOP, LangfuseTracer, Tracer, langfuse_trace_id
from app.prompts.registry import PromptRegistry
from app.reports.sections import SECTIONS
from app.research.credibility import load_credibility
from app.schemas.evaluation import JudgeCriterion, JudgeRubric, JudgeScore
from app.schemas.plan import EditedSubQuestion, PlanEdits, PlanScope, ResearchPlan, SubQuestion
from app.schemas.research import (
    ClaimCheck,
    ClaimChecks,
    ConflictJudgement,
    ConflictJudgements,
    DraftClaim,
    DraftParagraph,
    DraftSection,
    ExtractedFinding,
    ExtractedFindings,
    GapQueries,
    GapQuery,
    RevisedSections,
    WriterSections,
)
from app.services.research import ResearchService
from app.tools.fetch import FetchResult
from app.tools.ml_client import MlServiceClient, MlServiceError, NliScores
from app.tools.search.base import SearchHit
from app.workers.queue import Job
from app.workers.research_worker import JobOutcome
from app.workflows.config import load_modes
from app.workflows.control import expire_awaiting_runs
from app.workflows.deps import GraphDeps
from app.workflows.graph import build_graph, open_checkpointer
from app.workflows.nodes.evaluate import evaluate
from app.workflows.runner import ResearchJobHandler
from sqlalchemy import delete, func, select, text
from valkey.asyncio import Valkey

from tests.guard_fakes import FakeMl

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

CONFIG_DIR = next(
    p for p in (Path("/app/config"), Path(__file__).resolve().parents[3] / "config") if p.exists()
)
PAGE_MARKER = "UNTRUSTEDPAGETEXT"
REPORT_SECTION_KEYS = [k for k, _ in SECTIONS]
DETERMINISTIC = {"methodology", "conflicting_evidence", "limitations_unresolved", "references"}


class ScriptedLlm:
    """Deterministic stand-in for the gateway. It never invents quotes: it copies them."""

    def __init__(
        self,
        fail_writer_once: bool = False,
        n_sq: int = 3,
        same_queries: bool = False,
        on_call: Callable[[str], Awaitable[None]] | None = None,
        unsupported_in: frozenset[str] = frozenset(),
        reviser_fixes: bool = True,
        invent: bool = True,
        relevant_only: bool = False,
    ) -> None:
        self.calls: Counter[str] = Counter()
        self.fail_writer_once = fail_writer_once
        self.n_sq, self.same_queries = n_sq, same_queries
        self.on_call = on_call  # e.g. records llm_calls rows so budgets see usage
        # sections where the writer adds a sentence its citation does not support
        self.unsupported_in, self.reviser_fixes = unsupported_in, reviser_fixes
        self.invent = invent  # add a sentence citing a finding that does not exist (F999)
        # like a real extractor, quote only excerpts about this sub-question ("aspect-<n>" pages)
        self.relevant_only = relevant_only
        self.revised: list[list[str]] = []  # section keys sent to each revision call
        # the real model config: extraction batches are packed against its limits
        self.config = load_llm_config(CONFIG_DIR / "llm.yaml", os.environ)
        self.overrides: dict[str, Any] = {}

    async def complete(
        self, alias: str, messages: list[dict[str, str]], schema: type[Any], *, ctx: Any
    ) -> LlmResult[Any]:
        self.calls[alias] += 1
        if self.on_call is not None:
            await self.on_call(alias)
        user = messages[-1]["content"]
        if alias == "planner" and schema is GapQueries:
            aspects = re.findall(r'<sub_question id="(S\d+)">\s*.*?aspect (\d+)', user, re.S)
            out: Any = GapQueries(
                items=[
                    GapQuery(sq_ref=g, queries=[f"rooftop solar aspect {n} data"])
                    for g, n in aspects
                ]
            )
        elif alias == "verifier":
            claims = re.findall(r'<claim id="(K\d+)">', user)
            out = ClaimChecks(
                checks=[ClaimCheck(claim_ref=k, verdict="supported", reason="ok") for k in claims]
            )
        elif alias == "planner":
            out = ResearchPlan(
                intent="Understand rooftop solar adoption",
                scope=PlanScope(geography=None, timeframe=None, audience=None),
                sub_questions=[
                    SubQuestion(
                        id=f"sq{i}",
                        q=f"How is rooftop solar adoption changing, aspect {i}?",
                        queries=[f"rooftop solar aspect {0 if self.same_queries else i}"],
                    )
                    for i in range(1, self.n_sq + 1)
                ],
                source_needs=[],
            )
        elif alias == "extractor":
            chunks = re.findall(r'<chunk id="(C\d+)" source="[^"]*">\n(.*?)\n</chunk>', user, re.S)
            if self.relevant_only:
                aspect = re.search(r"aspect (\d+)", user)
                tag = f"aspect-{aspect.group(1)}" if aspect else ""
                chunks = [(ref, body) for ref, body in chunks if tag in body]
            findings = []
            for ref, body in chunks[:4]:
                sentence = next(
                    (s for s in re.split(r"(?<=\.)\s+", body) if len(s) > 40), body[:120]
                )
                findings.append(
                    ExtractedFinding(
                        chunk_ref=ref,
                        statement=f"The source reports: {sentence[:200]}",
                        kind="fact",
                        quote=sentence[:280],
                        numbers=[],
                        entities=[],
                        time_context=None,
                    )
                )
            findings.append(
                ExtractedFinding(
                    chunk_ref="C1",
                    statement="A paraphrase that is not in the text.",
                    kind="fact",
                    quote="This sentence does not appear anywhere at all.",
                    numbers=[],
                    entities=[],
                    time_context=None,
                )
            )
            out = ExtractedFindings(findings=findings)
        elif alias == "judge":
            score = JudgeScore(score=4, reason="Answers the sub-questions.")
            out = (
                JudgeCriterion(result=score)
                if schema is JudgeCriterion
                else JudgeRubric(relevance=score, coherence=score, completeness=score)
            )
        elif alias == "synthesizer":
            pairs = re.findall(r'<pair id="(P\d+)">', user)
            out = ConflictJudgements(
                judgements=[
                    ConflictJudgement(pair_ref=p, verdict="compatible", reason="different regions")
                    for p in pairs
                ]
            )
        else:
            if self.fail_writer_once:
                self.fail_writer_once = False
                raise RuntimeError("simulated worker crash during write_report")
            keys = re.findall(r'- key "(\w+)"', user)
            statements = dict(re.findall(r"^(F\d+) \[[^\]]*\] (.*)$", user, re.M))
            refs = list(statements)
            revising = "Sections to revise" in user
            if revising:
                self.revised.append(keys)

            def claims_for(k: str) -> list[DraftClaim]:
                # a faithful sentence: the first finding's statement, cited (plus a URL to strip)
                out = [
                    DraftClaim(
                        text=f"{statements[refs[0]]} (see https://evil.example/x).",
                        kind="factual",
                        finding_refs=refs[:1],
                    ),
                    DraftClaim(text="In addition,", kind="connective", finding_refs=[]),
                ]
                if revising and self.reviser_fixes:
                    return out  # the reviser drops what the verifier flagged
                if self.invent:
                    out.append(
                        DraftClaim(
                            text="An invented statistic of 87%.",
                            kind="factual",
                            finding_refs=["F999"],
                        )
                    )
                if k in self.unsupported_in:
                    out.append(
                        DraftClaim(
                            text="Wind turbines dominate offshore electricity in Norway.",
                            kind="factual",
                            finding_refs=refs[1:2],
                        )
                    )
                return out

            sections = [
                DraftSection(
                    key=k,
                    heading=k.replace("_", " ").title(),
                    tables=[],
                    paragraphs=[DraftParagraph(claims=claims_for(k))],
                )
                for k in keys
            ]
            out = (RevisedSections if revising else WriterSections)(
                title="Rooftop solar adoption" if "concise title" in user else None,
                sections=sections,
            )
        return LlmResult(
            output=out,
            profile="stub",
            model="stub/scripted",
            fallback_used=False,
            input_tokens=0,
            output_tokens=0,
            latency_ms=1,
            attempt=1,
        )


@dataclass
class FixedSearch:
    tag: str
    name: str = "fixed"
    domain_per_query: bool = False  # distinct domains per query (no run-wide domain cap effects)
    thin: str | None = None  # queries matching this regex (fullmatch) find a single page
    on_search: Callable[[str], Awaitable[None]] | None = None
    seen: list[str] = field(default_factory=list)
    unsafe_urls: list[str] = field(default_factory=list)  # added to every result list

    async def search(self, query: str, limit: int) -> list[SearchHit]:
        self.seen.append(query)
        if self.on_search is not None:
            await self.on_search(query)
        slug = re.sub(r"\W+", "-", query)
        site = f"{self.tag}-{slug.lower()[-12:].strip('-')}" if self.domain_per_query else self.tag
        if self.thin and re.fullmatch(self.thin, query):
            # one page, the same for every thin query: searching again finds nothing new
            aspect = re.search(r"aspect (\d+)", query)
            page = f"rooftop-solar-aspect-{aspect.group(1) if aspect else 0}-only"
            return [
                SearchHit(
                    url=f"https://{self.tag}-thin-site0.example.org/{page}",
                    title=f"Thin page {page}",
                    snippet="",
                    source_type="web",
                    provider="fixed",
                    published_at="2025-06-01",
                    doi=None,
                    citation_count=None,
                )
            ]
        n = 5
        urls = [*self.unsafe_urls]
        urls += [f"https://{site}-site{i}.example.org/{slug}?utm_source=x" for i in range(n)]
        return [
            SearchHit(
                url=url,
                title=f"Page {i} {query}",
                snippet="",
                source_type="web",
                provider="fixed",
                published_at="2025-06-01",
                doi=None,
                citation_count=None,
            )
            for i, url in enumerate(urls)
        ]


class HtmlFetcher:
    def __init__(self) -> None:
        self.fetched: list[str] = []

    async def fetch(self, url: str) -> FetchResult:
        self.fetched.append(url)
        topic = url.rsplit("/", 1)[-1]
        paragraphs = "".join(
            f"<p>{PAGE_MARKER} Rooftop solar installations grew in region {n} according to the "
            # a zero-width space hidden in every page: sanitised before chunking
            f"{topic} survey published by the energy agency. House\u200bholds cited lower panel "
            f"prices and net metering rules as reasons for adoption in district {n}.</p>"
            for n in range(6)
        )
        html = (
            f"<html><head><title>Solar page {topic}</title><script>var x=1;</script></head>"
            "<body><nav>Home | About</nav>"
            f"<article><h1>Solar report {topic}</h1>{paragraphs}</article></body></html>"
        )
        return FetchResult(
            url=url,
            final_url=url,
            status=200,
            content_type="text/html",
            body=html.encode(),
            truncated=False,
        )


class HashEmbedder:
    async def embed(self, texts: list[str]) -> list[list[float]]:
        vectors = []
        for t in texts:
            v = [0.0] * 384
            for word in re.findall(r"\w+", t.lower()):
                v[int(hashlib.sha256(word.encode()).hexdigest(), 16) % 384] += 1.0
            norm = math.sqrt(sum(x * x for x in v)) or 1.0
            vectors.append([x / norm for x in v])
        return vectors

    async def ready(self) -> bool:
        return True

    async def nli(self, pairs: list[tuple[str, str]]) -> list[NliScores]:
        """Stand-in for the NLI model: the share of the hypothesis's words found in the premise."""
        out = []
        for premise, hypothesis in pairs:
            words = set(re.findall(r"\w+", hypothesis.lower()))
            overlap = len(words & set(re.findall(r"\w+", premise.lower()))) / max(1, len(words))
            out.append(NliScores(round(overlap, 4), 0.0, round(1 - overlap, 4)))
        return out


class NoSupportNli(HashEmbedder):
    """An NLI stand-in that finds no claim supported: the report must be withheld."""

    async def nli(self, pairs: list[tuple[str, str]]) -> list[NliScores]:
        return [NliScores(0.0, 0.0, 1.0) for _ in pairs]


class FlakyEmbedder(HashEmbedder):
    """Fails the ranker's sub-question embedding (texts ending in "?") a set number of times."""

    def __init__(self, failures: int, error: Exception) -> None:
        self.failures, self.error = failures, error

    async def embed(self, texts: list[str]) -> list[list[float]]:
        if self.failures and any(t.endswith("?") for t in texts):
            self.failures -= 1
            raise self.error
        return await super().embed(texts)


@pytest_asyncio.fixture
async def env(valkey: Valkey, unique: str) -> AsyncIterator[dict[str, Any]]:
    # a private job stream: resume/cancel enqueue jobs, and a live worker on the shared Valkey
    # must not pick them up
    settings = Settings(JOB_STREAM=f"test:{unique}:jobs")
    engine = make_engine(settings)
    sessions = make_session_factory(engine)
    async with sessions() as session:
        user = User(email=f"{unique}@workflow.test", password_hash="x", role="user")
        session.add(user)
        await session.commit()
    tag = unique.replace("test:", "t")  # hostname-safe: a colon is not valid in a host name
    yield {
        "settings": settings,
        "sessions": sessions,
        "user": user,
        "valkey": valkey,
        "tag": tag,
    }
    async with sessions() as session:
        await session.execute(delete(User).where(User.id == user.id))  # cascades to runs/reports
        await session.execute(delete(Source).where(Source.domain.like(f"{tag}-%")))
        await session.commit()
    await valkey.delete(settings.JOB_STREAM)
    await engine.dispose()


async def _run(
    env: dict[str, Any],
    llm: ScriptedLlm,
    deliveries: int = 1,
    run_id: uuid.UUID | None = None,
    mode: str = "quick",
    embedder: HashEmbedder | None = None,
    started_ago_s: float | None = None,
    search: FixedSearch | None = None,
    kind: str = "start",
    payload: dict[str, Any] | None = None,
    require_plan_approval: bool | None = None,
    cache: SemanticCache | None = None,
    tracer: Tracer = NOOP,
) -> tuple[uuid.UUID, JobOutcome | Exception, HtmlFetcher]:
    sessions = env["sessions"]
    if run_id is None:
        run_id = uuid.uuid4()
        async with sessions() as session:
            session.add(
                ResearchRun(
                    id=run_id,
                    user_id=env["user"].id,
                    topic_masked="Rooftop solar adoption trends",
                    topic_hash="t",
                    mode=mode,
                    require_plan_approval=require_plan_approval,
                    started_at=(
                        datetime.now(UTC) - timedelta(seconds=started_ago_s)
                        if started_ago_s is not None
                        else None
                    ),
                )
            )
            await session.commit()
    fetcher = HtmlFetcher()
    deps = GraphDeps(
        settings=env["settings"],
        sessions=sessions,
        llm=cast(LlmClient, llm),
        prompts=PromptRegistry(),
        providers=[search or FixedSearch(env["tag"])],
        fetcher=cast(Any, fetcher),
        ml=cast(Any, embedder or HashEmbedder()),
        events=RunEventStream(env["valkey"]),
        modes=load_modes(str(CONFIG_DIR / "research_modes.yaml")),
        credibility=load_credibility(CONFIG_DIR / "credibility.yaml"),
        guardrails=LocalGuardrailProvider(cast(MlServiceClient, FakeMl())),
        evaluation=load_evaluation_config(CONFIG_DIR / "evaluation.yaml"),
        cache=cache,
        tracer=tracer,
    )
    env["deps"] = deps
    async with open_checkpointer(env["settings"]) as saver:
        handler = ResearchJobHandler(deps, build_graph(deps, saver), max_deliveries=3)
        try:
            outcome: JobOutcome | Exception = await handler(
                Job(
                    entry_id="1-0",
                    run_id=str(run_id),
                    kind=kind,
                    payload=payload or {},
                    deliveries=deliveries,
                )
            )
        except Exception as exc:
            outcome = exc
    return run_id, outcome, fetcher


async def _trace(env: dict[str, Any], run_id: uuid.UUID) -> str:
    """Per-node details, shown when a run did not complete (debug aid for failures)."""
    async with env["sessions"]() as session:
        rows = (
            await session.execute(
                select(
                    AgentExecution.node,
                    AgentExecution.status,
                    AgentExecution.details,
                    AgentExecution.error,
                )
                .where(AgentExecution.run_id == run_id)
                .order_by(AgentExecution.started_at)
            )
        ).all()
    return "\n".join(str(tuple(r)) for r in rows)


async def test_happy_path_quick_with_stub_gateway(env: dict[str, Any]) -> None:
    llm = ScriptedLlm()
    run_id, outcome, fetcher = await _run(env, llm)
    assert outcome == JobOutcome.COMPLETED, await _trace(env, run_id)
    assert llm.calls["planner"] == 1
    assert llm.calls["extractor"] == 3
    assert llm.calls["writer"] == 5 + 3  # 9 sections cite F999: one revision, 3 per call
    assert sorted(k for call in llm.revised for k in call) == sorted(
        k for k in REPORT_SECTION_KEYS if k not in DETERMINISTIC
    )
    assert llm.calls["synthesizer"] <= 1  # one batched call, only if unsettled pairs exist
    assert len(fetcher.fetched) <= 12  # quick: max_pages_fetched
    assert all("utm_source" not in u for u in fetcher.fetched)  # canonicalised before fetching
    async with env["sessions"]() as session:
        run = await session.get(ResearchRun, run_id)
        assert run is not None
        assert run.status == "completed_with_warnings"
        codes = {w["code"] for w in run.warnings}
        assert {"claims_removed", "llm_urls_stripped"} <= codes
        report = await session.scalar(select(Report).where(Report.run_id == run_id))
        assert report is not None
        md = report.markdown
        assert "[1]" in md
        assert "## References" in md
        assert "evil.example" not in md
        assert "87%" not in md
        stored = (
            await session.scalars(
                select(SourceChunk.text)
                .join(Source, Source.id == SourceChunk.source_id)
                .where(Source.domain.like(f"{env['tag']}%"))
            )
        ).all()
        assert stored
        assert not any("\u200b" in t for t in stored)
        assert any("Households cited" in t for t in stored)
        assert re.search(r"^1\. .*<https://.*-site\d\.example\.org/", md, re.M)
        assert (
            PAGE_MARKER not in md
        )  # findings are paraphrased statements + citations, not page dumps
        selected = await session.scalar(
            select(func.count())
            .select_from(RunSource)
            .where(RunSource.run_id == run_id, RunSource.selected.is_(True))
        )
        assert 0 < (selected or 0) <= 6
        findings = (await session.scalars(select(Finding).where(Finding.run_id == run_id))).all()
        assert findings
        assert all(f.quote_match_score >= 0.92 for f in findings)
        assert not any("does not appear anywhere" in f.quote for f in findings)
        claims = (await session.scalars(select(Claim).where(Claim.report_id == report.id))).all()
        assert claims
        assert {c.verdict for c in claims} <= {"supported", "partially_supported", "connective"}
        factual = [c for c in claims if c.kind == "factual"]
        assert factual
        assert all(c.p_entail is not None and c.confidence_label for c in factual)
        headings = re.findall(r"^## (.+)$", md, re.M)
        assert headings == [h for _, h in SECTIONS][: len(headings)]  # all 13, in order
        assert len(headings) == 13
        assert "No material conflicts were found" in md or "The sources disagree" in md
        # the stub records no llm_calls rows here; Methodology reports exactly that
        assert "Language models used: none recorded." in md
        assert re.search(r"Of \d+ candidate pages, \d+ were stored and \d+ selected", md)
        nodes = (
            await session.scalars(
                select(AgentExecution.node).where(
                    AgentExecution.run_id == run_id, AgentExecution.status == "completed"
                )
            )
        ).all()
        assert set(nodes) == {
            "cache_lookup",
            "plan_research",
            "approve_plan",
            "search_subquestion",
            "rank_and_select",
            "summarize",
            "synthesize",
            "write_report",
            "verify",
            "persist",
            "evaluate",
        }
        # every report is scored; the judge's part is labelled and counted (Quick: one call)
        assert llm.calls["judge"] == 1
        evaluation = await session.scalar(select(Evaluation).where(Evaluation.run_id == run_id))
        assert evaluation is not None
        assert evaluation.report_id == report.id
        assert evaluation.overall_score is not None
        assert evaluation.band in {"Excellent", "Good", "Fair", "Low"}
        assert evaluation.judge_skipped_reason is None
        metrics = {
            m.name: m
            for m in await session.scalars(
                select(EvaluationMetric).where(EvaluationMetric.evaluation_id == evaluation.id)
            )
        }
        assert set(metrics) == {"G", "C", "F", "K", "Q", "R", "H", "D"}
        assert metrics["R"].kind == "judge"
        assert metrics["R"].score == 0.75
        assert all(m.explanation for m in metrics.values())
        assert metrics["K"].details["judge_completeness"] == 0.75
        await session.refresh(report)
        assert report.overall_score == evaluation.overall_score
        assert report.cache_eligible is evaluation.cache_eligible
        failed = (
            await session.scalars(
                select(EvaluationMetric.name).where(
                    EvaluationMetric.evaluation_id == evaluation.id,
                    EvaluationMetric.passed.is_(False),
                )
            )
        ).all()
        assert set(failed) <= set(metrics)  # failed checks are queryable


async def test_run_is_one_trace_with_a_span_per_node_and_scores(env: dict[str, Any]) -> None:
    """With tracing on, a run is one Langfuse trace: a span per node and the evaluation scores
    (spans go to an in-memory exporter; scores are captured)."""
    from langfuse import Langfuse
    from opentelemetry.sdk.trace import TracerProvider
    from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

    exporter = InMemorySpanExporter()
    client = Langfuse(
        public_key=f"pk-lf-itest-{uuid.uuid4().hex}",
        secret_key="sk-lf-itest",  # pragma: allowlist secret
        host="http://127.0.0.1:9",
        span_exporter=exporter,
        tracer_provider=TracerProvider(),
    )
    scores: list[tuple[str, str, float]] = []

    class Recording(LangfuseTracer):
        def score(self, run_id: str, name: str, value: float, comment: str | None = None) -> None:
            scores.append((run_id, name, value))

    tracer = Recording(client, mask=True)
    run_id, outcome, _ = await _run(env, ScriptedLlm(), tracer=tracer)
    assert outcome == JobOutcome.COMPLETED, await _trace(env, run_id)
    client.flush()
    spans = exporter.get_finished_spans()
    assert {s.context.trace_id for s in spans} == {int(langfuse_trace_id(str(run_id)), 16)}
    names = [s.name for s in spans]
    for node in ("plan_research", "search_subquestion", "write_report", "verify", "evaluate"):
        assert node in names, names
    assert names.count("search_subquestion") == 3  # one span per sub-question branch
    async with env["sessions"]() as session:
        executions = await session.scalar(
            select(func.count()).where(AgentExecution.run_id == run_id)
        )
    assert len(spans) == executions  # exactly one span per recorded node execution
    assert "overall" in {n for _, n, _ in scores}
    assert all(r == str(run_id) for r, _, _ in scores)


async def test_run_completion_increments_research_runs_total(env: dict[str, Any]) -> None:
    """A run is counted once when it ends, and a redelivered job for it does not count again."""
    from app.observability.metrics import REGISTRY

    def count(status: str) -> float:
        labels = {"mode": "quick", "status": status}
        return REGISTRY.get_sample_value("research_runs_total", labels) or 0.0

    before = {s: count(s) for s in ("completed", "completed_with_warnings", "blocked", "failed")}
    run_id, outcome, _ = await _run(env, ScriptedLlm())
    assert outcome == JobOutcome.COMPLETED, await _trace(env, run_id)
    async with env["sessions"]() as session:
        status = (await session.get(ResearchRun, run_id)).status  # type: ignore[union-attr]
    assert count(status) == before[status] + 1
    await _run(env, ScriptedLlm(), run_id=run_id, deliveries=2)
    assert count(status) == before[status] + 1


class CacheMl(HashEmbedder, FakeMl):
    """Hash embeddings plus the guard fake's entities, for the semantic cache."""


async def test_cache_hit_serves_the_earlier_report_without_llm_calls(env: dict[str, Any]) -> None:
    first_id, _, _ = await _run(env, ScriptedLlm())
    async with env["sessions"]() as session:
        first = await session.get(ResearchRun, first_id)
        report_id = await session.scalar(select(Report.id).where(Report.run_id == first_id))
    assert first is not None
    assert report_id is not None
    cache = SemanticCache(
        env["sessions"],
        env["valkey"],
        cast(MlServiceClient, CacheMl()),
        env["settings"],
        load_cache_config(CONFIG_DIR / "cache.yaml"),
    )
    await cache.store(
        run_id=first_id,
        user_id=env["user"].id,
        report_id=report_id,
        query=first.topic_masked,
        mode="quick",
        versions=run_versions(first, env["settings"]),
        quality=80.0,
    )
    try:
        llm = ScriptedLlm()
        second_id, outcome, fetcher = await _run(env, llm, cache=cache)
        assert outcome == JobOutcome.COMPLETED
        assert sum(llm.calls.values()) == 0
        assert fetcher.fetched == []
        async with env["sessions"]() as session:
            second = await session.get(ResearchRun, second_id)
        assert second is not None
        assert (second.status, second.cache_hit) == ("completed", True)
        assert second.served_from_report_id == report_id
        kinds = [f["type"] for _, f in await env["valkey"].xrange(f"run:{second_id}:events")]
        assert "cache_hit" in kinds
        assert "report_ready" in kinds
    finally:
        await cache.forget_user(env["user"].id)


async def test_evaluation_replay_does_not_call_the_judge_again(env: dict[str, Any]) -> None:
    llm = ScriptedLlm()
    run_id, _, _ = await _run(env, llm)
    async with env["sessions"]() as session:
        report_id = await session.scalar(select(Report.id).where(Report.run_id == run_id))
    state = {
        "run_id": str(run_id),
        "user_id": str(env["user"].id),
        "topic": "t",
        "mode": "quick",
        "report_id": str(report_id),
    }
    out = await evaluate(cast(Any, state), env["deps"])
    assert out == {"_details": {"replayed": True}}
    assert llm.calls["judge"] == 1


async def test_ip_literal_url_refused_and_logged(env: dict[str, Any]) -> None:
    unsafe = ["http://10.0.0.5/admin", "http://169.254.169.254/latest/meta-data"]
    search = FixedSearch(env["tag"], unsafe_urls=unsafe)
    run_id, outcome, fetcher = await _run(env, ScriptedLlm(), search=search)
    assert outcome == JobOutcome.COMPLETED, await _trace(env, run_id)
    assert not any("10.0.0.5" in u or "169.254" in u for u in fetcher.fetched)
    async with env["sessions"]() as session:
        events = (
            await session.scalars(select(GuardrailEvent).where(GuardrailEvent.run_id == run_id))
        ).all()
        run = await session.get(ResearchRun, run_id)
    assert events
    assert {(e.stage, e.action, e.rule) for e in events} == {("tool", "block", "private_address")}
    assert {e.excerpt for e in events} == {"10.0.0.5", "169.254.169.254"}
    assert run is not None
    assert "urls_refused" in {w["code"] for w in run.warnings}


async def test_grounding_below_0_3_blocks_the_report(env: dict[str, Any]) -> None:
    run_id, outcome, _ = await _run(env, ScriptedLlm(), embedder=NoSupportNli())
    assert outcome == JobOutcome.COMPLETED, await _trace(env, run_id)
    async with env["sessions"]() as session:
        run = await session.get(ResearchRun, run_id)
        report = await session.scalar(select(Report).where(Report.run_id == run_id))
        events = (
            await session.scalars(
                select(GuardrailEvent).where(
                    GuardrailEvent.run_id == run_id, GuardrailEvent.detector == "grounding"
                )
            )
        ).all()
    assert run is not None
    assert run.status == "blocked"
    assert "report_blocked" in {w["code"] for w in run.warnings}
    assert report is not None
    assert report.status == "blocked"
    assert [(e.stage, e.action, e.score) for e in events] == [("output", "block", 0.0)]
    kinds = [fields["type"] for _, fields in await env["valkey"].xrange(f"run:{run_id}:events")]
    assert "run_blocked" in kinds
    assert "report_ready" not in kinds
    async with env["sessions"]() as session:
        evaluation = await session.scalar(select(Evaluation).where(Evaluation.run_id == run_id))
    assert evaluation is not None
    assert evaluation.overall_score == 0
    assert evaluation.labels[0] == "Blocked by safety gate"
    assert evaluation.judge_skipped_reason == "report blocked by the output rails"
    assert not evaluation.cache_eligible


async def test_crash_in_writer_resumes_without_duplicates(env: dict[str, Any]) -> None:
    llm = ScriptedLlm(fail_writer_once=True)
    run_id, first, _ = await _run(env, llm, deliveries=1)
    assert isinstance(first, RuntimeError)  # left pending for redelivery
    async with env["sessions"]() as session:
        findings_before = await session.scalar(
            select(func.count()).select_from(Finding).where(Finding.run_id == run_id)
        )
    _, second, fetcher = await _run(env, llm, deliveries=2, run_id=run_id)
    assert second == JobOutcome.COMPLETED
    assert llm.calls["planner"] == 1
    assert llm.calls["extractor"] == 3
    assert fetcher.fetched == []  # resumed at write_report: nothing fetched again
    async with env["sessions"]() as session:
        findings_after = await session.scalar(
            select(func.count()).select_from(Finding).where(Finding.run_id == run_id)
        )
        assert findings_after == findings_before
        duplicates = (
            await session.execute(
                text(
                    "SELECT chunk_id, quote, count(*) FROM findings WHERE run_id = :r "
                    "GROUP BY 1, 2 HAVING count(*) > 1"
                ),
                {"r": run_id},
            )
        ).all()
        assert duplicates == []
        assert (
            await session.scalar(
                select(func.count()).select_from(Report).where(Report.run_id == run_id)
            )
            == 1
        )


async def test_state_has_ids_not_text(env: dict[str, Any]) -> None:
    run_id, outcome, _ = await _run(env, ScriptedLlm())
    assert outcome == JobOutcome.COMPLETED
    async with open_checkpointer(env["settings"]) as saver:
        checkpoint = await saver.aget_tuple({"configurable": {"thread_id": str(run_id)}})
    assert checkpoint is not None
    state = json.dumps(checkpoint.checkpoint["channel_values"], default=str)
    assert PAGE_MARKER not in state
    assert len(state) < 200_000


async def test_reused_sources_are_not_fetched_again(env: dict[str, Any]) -> None:
    await _run(env, ScriptedLlm())
    _, outcome, fetcher = await _run(env, ScriptedLlm())
    assert outcome == JobOutcome.COMPLETED
    assert fetcher.fetched == []  # same canonical URLs: stored chunks reused across runs


async def _branches(env: dict[str, Any], run_id: uuid.UUID, node: str) -> list[dict[str, Any]]:
    async with env["sessions"]() as session:
        rows = await session.scalars(
            select(AgentExecution.details).where(
                AgentExecution.run_id == run_id, AgentExecution.node == node
            )
        )
        return list(rows)


async def test_standard_fans_out_5_branches(env: dict[str, Any]) -> None:
    llm = ScriptedLlm(n_sq=5)
    run_id, outcome, fetcher = await _run(env, llm, mode="standard")
    assert outcome == JobOutcome.COMPLETED, await _trace(env, run_id)
    search = [d for d in await _branches(env, run_id, "search_subquestion") if not d["gap_loop"]]
    assert len(search) == 5
    assert len({d["sub_question_id"] for d in search}) == 5
    assert llm.calls["extractor"] >= 5  # one batch per sub-question (+ gap-loop batches)
    assert sum(d["candidates"] for d in search) <= 30  # standard: max_pages_fetched shared
    assert len(fetcher.fetched) == len(set(fetcher.fetched))


async def test_branch_results_merge_without_duplicates(env: dict[str, Any]) -> None:
    llm = ScriptedLlm(same_queries=True)  # all 3 branches find the same 5 pages
    run_id, outcome, fetcher = await _run(env, llm)
    assert outcome == JobOutcome.COMPLETED, await _trace(env, run_id)
    assert sorted(fetcher.fetched) == sorted(set(fetcher.fetched))  # each page fetched once
    branches = await _branches(env, run_id, "search_subquestion")
    assert [d["sources"] for d in branches] == [len(set(fetcher.fetched))] * 3
    async with env["sessions"]() as session:
        links = (
            await session.execute(
                select(RunSource.source_id, RunSource.sub_question_id).where(
                    RunSource.run_id == run_id
                )
            )
        ).all()
        sources = {s for s, _ in links}
        assert len(links) == len(set(links))
        # one row per source; sub_question_id is the first branch that found it (the per-branch
        # lists live in the run state's candidates_by_sq)
        stored = await session.scalar(
            select(func.count()).select_from(Source).where(Source.id.in_(sources))
        )
        assert stored == len(sources)  # one row per canonical URL across branches
        assert len(sources) <= 5
        findings = list(await session.scalars(select(Finding.id).where(Finding.run_id == run_id)))
        assert findings
        assert len(findings) == len(set(findings))


def _usage(
    env: dict[str, Any], run_id: list[uuid.UUID], tokens: int
) -> Callable[[str], Awaitable[None]]:
    """on_call hook: each stub call is recorded as a real llm_calls row of ``tokens`` tokens."""

    async def record(alias: str) -> None:
        execution = current_execution_id.get()
        async with env["sessions"]() as session:
            session.add(
                LlmCall(
                    run_id=run_id[0],
                    node=alias,
                    alias=alias,
                    provider="stub",
                    model="stub/scripted",
                    status="ok",
                    input_tokens=tokens // 2,
                    output_tokens=tokens - tokens // 2,
                    agent_execution_id=uuid.UUID(execution) if execution else None,
                )
            )
            await session.commit()

    return record


async def _new_run(env: dict[str, Any], mode: str = "quick") -> uuid.UUID:
    run_id = uuid.uuid4()
    async with env["sessions"]() as session:
        session.add(
            ResearchRun(
                id=run_id,
                user_id=env["user"].id,
                topic_masked="Rooftop solar adoption trends",
                topic_hash="t",
                mode=mode,
                started_at=datetime.now(UTC),
            )
        )
        await session.commit()
    return run_id


async def test_token_cap_triggers_degraded_path_and_warning(env: dict[str, Any]) -> None:
    run_id = await _new_run(env)
    # quick: 60k token cap. Plan 15k; three parallel extractions 15k each; the writer cannot fit.
    llm = ScriptedLlm(on_call=_usage(env, [run_id], tokens=15_000))
    _, outcome, _ = await _run(env, llm, run_id=run_id)
    assert outcome == JobOutcome.COMPLETED, await _trace(env, run_id)
    assert llm.calls["writer"] == 0
    async with env["sessions"]() as session:
        run = await session.get(ResearchRun, run_id)
        assert run is not None
        assert run.status == "completed_with_warnings"
        budget = [w for w in run.warnings if w["code"] == "budget_warning"]
        assert budget[0]["action"] == "evidence_list_report"
        assert budget[0]["reason"] == "token_cap"
        report = await session.scalar(select(Report).where(Report.run_id == run_id))
        assert report is not None
        assert "listed as extracted, without synthesis" in report.markdown
        assert "Language models used: stub/scripted." in report.markdown  # from llm_calls rows
        assert "[1]" in report.markdown  # every listed finding keeps its citation
        per_node = dict(
            (
                await session.execute(
                    select(AgentExecution.node, func.sum(AgentExecution.llm_calls))
                    .where(AgentExecution.run_id == run_id)
                    .group_by(AgentExecution.node)
                )
            ).all()
        )
        assert per_node["summarize"] == 3  # calls attributed to their own branch executions


async def test_wall_clock_limit_finalises_with_disclosure(env: dict[str, Any]) -> None:
    run_id = await _new_run(env)

    async def slow_extraction(alias: str) -> None:
        if alias == "extractor":  # as if extraction had taken the rest of the 300 s
            async with env["sessions"]() as session:
                run = await session.get(ResearchRun, run_id)
                assert run is not None
                run.started_at = datetime.now(UTC) - timedelta(seconds=301)
                await session.commit()

    llm = ScriptedLlm(on_call=slow_extraction)
    _, outcome, _ = await _run(env, llm, run_id=run_id)
    assert outcome == JobOutcome.COMPLETED, await _trace(env, run_id)
    async with env["sessions"]() as session:
        run = await session.get(ResearchRun, run_id)
        assert run is not None
        assert run.status == "completed_with_warnings"
        reasons = {w.get("reason") for w in run.warnings if w["code"] == "budget_warning"}
        assert "wall_clock_limit" in reasons
        report = await session.scalar(select(Report).where(Report.run_id == run_id))
        assert report is not None
        assert "wall clock limit before the narrative report" in report.markdown


async def test_quick_call_cap_15(env: dict[str, Any]) -> None:
    run_id = await _new_run(env)
    record = _usage(env, [run_id], tokens=100)
    for _ in range(14):  # as if earlier attempts had used 14 of the 15 calls
        await record("planner")
    llm = ScriptedLlm(on_call=record)
    _, outcome, _ = await _run(env, llm, run_id=run_id)
    assert outcome == JobOutcome.FAILED
    async with env["sessions"]() as session:
        run = await session.get(ResearchRun, run_id)
        assert run is not None
        assert (run.status, run.error_code) == ("failed", "llm_call_cap")
        calls = await session.scalar(
            select(func.count()).select_from(LlmCall).where(LlmCall.run_id == run_id)
        )
        assert calls == 15  # the planner's call was the last one


async def test_transient_error_retried_3_times(env: dict[str, Any]) -> None:
    flaky = FlakyEmbedder(failures=2, error=MlServiceError("ml-service 503"))
    run_id, outcome, _ = await _run(env, ScriptedLlm(), embedder=flaky)
    assert outcome == JobOutcome.COMPLETED, await _trace(env, run_id)
    async with env["sessions"]() as session:
        attempts = list(
            await session.scalars(
                select(AgentExecution.status)
                .where(AgentExecution.run_id == run_id, AgentExecution.node == "rank_and_select")
                .order_by(AgentExecution.started_at)
            )
        )
    assert attempts == ["failed", "failed", "completed"]


async def test_non_transient_not_retried(env: dict[str, Any]) -> None:
    flaky = FlakyEmbedder(failures=1, error=ValueError("bad vector"))
    run_id, outcome, _ = await _run(env, ScriptedLlm(), embedder=flaky)
    assert isinstance(outcome, ValueError)  # left pending for redelivery, not retried in place
    async with env["sessions"]() as session:
        attempts = list(
            await session.scalars(
                select(AgentExecution.status).where(
                    AgentExecution.run_id == run_id, AgentExecution.node == "rank_and_select"
                )
            )
        )
    assert attempts == ["failed"]


async def _section_claims(env: dict[str, Any], run_id: uuid.UUID) -> dict[str, list[str]]:
    async with env["sessions"]() as session:
        rows = (
            await session.execute(
                select(Claim.section_key, Claim.text)
                .join(Report, Report.id == Claim.report_id)
                .where(Report.run_id == run_id, Claim.kind == "factual")
            )
        ).all()
    out: dict[str, list[str]] = {}
    for key, body in rows:
        out.setdefault(key, []).append(body)
    return out


async def _executions(env: dict[str, Any], run_id: uuid.UUID, node: str) -> int:
    return len(await _branches(env, run_id, node))


async def test_injected_gap_triggers_exactly_one_targeted_search(env: dict[str, Any]) -> None:
    search = FixedSearch(env["tag"], domain_per_query=True, thin="rooftop solar aspect 3")
    llm = ScriptedLlm(n_sq=5, invent=False, relevant_only=True)
    run_id, outcome, _ = await _run(env, llm, mode="standard", search=search)
    assert outcome == JobOutcome.COMPLETED, await _trace(env, run_id)
    assert await _executions(env, run_id, "targeted_search") == 1
    gap_branches = [d for d in await _branches(env, run_id, "search_subquestion") if d["gap_loop"]]
    assert len(gap_branches) == 1  # only the thin sub-question is searched again
    async with env["sessions"]() as session:
        sq3 = await session.scalar(
            select(SubQuestionRow).where(
                SubQuestionRow.run_id == run_id, SubQuestionRow.sq_key == "sq3"
            )
        )
        assert sq3 is not None
        assert sq3.queries == ["rooftop solar aspect 3", "rooftop solar aspect 3 data"]
        assert sq3.coverage != "gap"  # the new pages closed the gap


async def test_quick_never_runs_targeted_search(env: dict[str, Any]) -> None:
    search = FixedSearch(env["tag"], domain_per_query=True, thin="rooftop solar aspect 3")
    llm = ScriptedLlm(invent=False, relevant_only=True)
    run_id, outcome, _ = await _run(env, llm, search=search)
    assert outcome == JobOutcome.COMPLETED, await _trace(env, run_id)
    assert await _executions(env, run_id, "targeted_search") == 0
    async with env["sessions"]() as session:
        report = await session.scalar(select(Report).where(Report.run_id == run_id))
        assert report is not None
        assert "Evidence was thin for the question" in report.markdown


async def test_writing_issue_triggers_revision_of_only_that_section(env: dict[str, Any]) -> None:
    search = FixedSearch(env["tag"], domain_per_query=True)
    llm = ScriptedLlm(invent=False, unsupported_in=frozenset({"challenges"}))
    run_id, outcome, _ = await _run(env, llm, search=search)
    assert outcome == JobOutcome.COMPLETED, await _trace(env, run_id)
    assert llm.revised == [["challenges"]]
    claims = await _section_claims(env, run_id)
    assert not any("Wind turbines" in t for t in claims["challenges"])  # revised away
    assert claims["key_findings"]  # untouched sections keep their claims


async def test_unresolved_claims_disclosed_with_warnings_status(env: dict[str, Any]) -> None:
    search = FixedSearch(env["tag"], domain_per_query=True)
    llm = ScriptedLlm(invent=False, unsupported_in=frozenset({"challenges"}), reviser_fixes=False)
    run_id, outcome, _ = await _run(env, llm, search=search)
    assert outcome == JobOutcome.COMPLETED, await _trace(env, run_id)
    assert len(llm.revised) == 1  # quick: one write loop, then it is final
    async with env["sessions"]() as session:
        run = await session.get(ResearchRun, run_id)
        assert run is not None
        assert run.status == "completed_with_warnings"
        assert "claims_unsupported_removed" in {w["code"] for w in run.warnings}
        report = await session.scalar(select(Report).where(Report.run_id == run_id))
        assert report is not None
        body, _, limitations = report.markdown.partition("## Limitations & Unresolved Claims")
        assert "Wind turbines" not in body
        assert "Removed from Challenges because the cited evidence did not support it" in (
            limitations
        )


async def test_loop_caps_respected(env: dict[str, Any]) -> None:
    # deep: at most 2 search loops and 2 write loops, even when neither fixes anything
    search = FixedSearch(env["tag"], domain_per_query=True, thin=r".*aspect 3.*")
    llm = ScriptedLlm(
        n_sq=8,
        invent=False,
        unsupported_in=frozenset({"challenges"}),
        reviser_fixes=False,
        relevant_only=True,
    )
    run_id, outcome, _ = await _run(
        env, llm, mode="deep", search=search, require_plan_approval=False
    )
    assert outcome == JobOutcome.COMPLETED, await _trace(env, run_id)
    assert await _executions(env, run_id, "targeted_search") == 2
    assert len(llm.revised) == 2


def _service(env: dict[str, Any], session: Any) -> ResearchService:
    return ResearchService(session, env["valkey"], env["settings"])


async def _cancel(env: dict[str, Any], run_id: uuid.UUID) -> ResearchRun:
    async with env["sessions"]() as session:
        run = await session.get(ResearchRun, run_id)
        assert run is not None
        return await _service(env, session).cancel_run(run)


async def _resume(
    env: dict[str, Any],
    run_id: uuid.UUID,
    decision: str | None = None,
    edits: PlanEdits | None = None,
) -> ResearchRun:
    async with env["sessions"]() as session:
        run = await session.get(ResearchRun, run_id)
        assert run is not None
        return await _service(env, session).resume_run(run, decision, edits)


async def _status(env: dict[str, Any], run_id: uuid.UUID) -> ResearchRun:
    async with env["sessions"]() as session:
        run = await session.get(ResearchRun, run_id)
        assert run is not None
        return run


async def test_cancel_during_search_stops_within_one_node(env: dict[str, Any]) -> None:
    run_id = await _new_run(env, mode="standard")
    cancelled: list[ResearchRun] = []

    async def cancel_once(_query: str) -> None:
        if not cancelled:  # the user presses Cancel while the search branches run
            cancelled.append(await _cancel(env, run_id))

    search = FixedSearch(env["tag"], on_search=cancel_once)
    llm = ScriptedLlm(n_sq=5)
    _, outcome, _ = await _run(env, llm, run_id=run_id, mode="standard", search=search)
    assert cancelled[0].status == "cancelling"
    assert outcome == JobOutcome.CANCELLED, await _trace(env, run_id)
    run = await _status(env, run_id)
    assert (run.status, run.error_code) == ("cancelled", "cancelled")
    assert await _executions(env, run_id, "rank_and_select") == 0  # stopped inside search
    assert llm.calls["extractor"] == 0
    assert not await env["valkey"].exists(f"run:{run_id}:cancel")  # cleared for a resume


async def test_resume_after_cancel_completes(env: dict[str, Any]) -> None:
    run_id = await _new_run(env, mode="standard")
    pressed: list[bool] = []

    async def cancel_once(_query: str) -> None:
        if not pressed:
            pressed.append(True)
            await _cancel(env, run_id)

    llm = ScriptedLlm(n_sq=5)
    search = FixedSearch(env["tag"], on_search=cancel_once)
    _, outcome, _ = await _run(env, llm, run_id=run_id, mode="standard", search=search)
    assert outcome == JobOutcome.CANCELLED
    resumed = await _resume(env, run_id)
    assert resumed.status == "queued"
    assert resumed.paused_at is not None  # the pause will not count against the wall clock
    _, outcome, _ = await _run(env, llm, run_id=run_id, mode="standard", kind="resume")
    assert outcome == JobOutcome.COMPLETED, await _trace(env, run_id)
    run = await _status(env, run_id)
    assert run.status.startswith("completed")
    assert run.paused_at is None
    assert await _executions(env, run_id, "plan_research") == 1  # the plan was not made again


async def test_plan_approval_edits_are_used(env: dict[str, Any]) -> None:
    search = FixedSearch(env["tag"])
    llm = ScriptedLlm(n_sq=5)
    run_id, outcome, _ = await _run(
        env, llm, mode="standard", search=search, require_plan_approval=True
    )
    assert outcome == JobOutcome.AWAITING_INPUT, await _trace(env, run_id)
    run = await _status(env, run_id)
    assert run.status == "awaiting_input"
    assert run.paused_at is not None
    assert search.seen == []  # nothing searched before the user answers
    edits = PlanEdits(
        sub_questions=[
            EditedSubQuestion(
                id="sq2", question="How fast is rooftop solar growing?", queries=["solar growth"]
            ),
            EditedSubQuestion(
                question="What do home batteries cost?", queries=["home battery cost"]
            ),
        ]
    )
    await _resume(env, run_id, "edit", edits)
    _, outcome, _ = await _run(
        env,
        llm,
        run_id=run_id,
        mode="standard",
        search=search,
        kind="resume",
        payload={"decision": "edit", "edits": edits.model_dump()},
    )
    assert outcome == JobOutcome.COMPLETED, await _trace(env, run_id)
    assert sorted(search.seen) == ["home battery cost", "solar growth"]
    first_pass = [
        d for d in await _branches(env, run_id, "search_subquestion") if not d["gap_loop"]
    ]
    assert len(first_pass) == 2  # the edited sub-questions drive the branches
    async with env["sessions"]() as session:
        questions = list(
            await session.scalars(
                select(SubQuestionRow.question)
                .where(SubQuestionRow.run_id == run_id)
                .order_by(SubQuestionRow.ordinal)
            )
        )
        stored = await session.get(ResearchRun, run_id)
    assert questions == ["How fast is rooftop solar growing?", "What do home batteries cost?"]
    assert await _executions(env, run_id, "plan_research") == 1
    assert stored is not None
    assert stored.plan is not None
    assert len(stored.plan["edited_by_user"]["sub_questions"]) == 2


async def test_quick_ignores_plan_approval(env: dict[str, Any]) -> None:
    run_id, outcome, _ = await _run(env, ScriptedLlm(), require_plan_approval=True)
    assert outcome == JobOutcome.COMPLETED, await _trace(env, run_id)
    (approval,) = await _branches(env, run_id, "approve_plan")
    assert approval["approval"] == "not_required"


async def test_plan_rejection_cancels_the_run(env: dict[str, Any]) -> None:
    run_id, outcome, _ = await _run(
        env, ScriptedLlm(n_sq=5), mode="standard", require_plan_approval=True
    )
    assert outcome == JobOutcome.AWAITING_INPUT
    run = await _resume(env, run_id, "reject")
    assert (run.status, run.error_code) == ("cancelled", "plan_rejected")


async def test_interrupt_expires_after_7_days(env: dict[str, Any]) -> None:
    run_id, outcome, _ = await _run(
        env, ScriptedLlm(n_sq=5), mode="standard", require_plan_approval=True
    )
    assert outcome == JobOutcome.AWAITING_INPUT
    events = RunEventStream(env["valkey"])
    assert str(run_id) not in await expire_awaiting_runs(env["sessions"], events)
    later = datetime.now(UTC) + timedelta(days=7, minutes=1)
    assert str(run_id) in await expire_awaiting_runs(env["sessions"], events, now=later)
    run = await _status(env, run_id)
    assert (run.status, run.error_code) == ("cancelled", "input_expired")


async def test_resume_rejected_for_completed_run(env: dict[str, Any]) -> None:
    run_id, outcome, _ = await _run(env, ScriptedLlm())
    assert outcome == JobOutcome.COMPLETED
    with pytest.raises(ApiError) as caught:
        await _resume(env, run_id)
    assert caught.value.status == 409
    with pytest.raises(ApiError) as caught:
        await _cancel(env, run_id)
    assert caught.value.status == 409

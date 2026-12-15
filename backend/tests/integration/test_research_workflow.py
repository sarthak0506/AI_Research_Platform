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
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

import pytest
import pytest_asyncio
from app.core.settings import Settings
from app.db.models import (
    AgentExecution,
    Claim,
    Finding,
    LlmCall,
    Report,
    ResearchRun,
    RunSource,
    Source,
    User,
)
from app.db.session import make_engine, make_session_factory
from app.llm.aliases import load_llm_config
from app.llm.client import LlmClient, LlmResult
from app.llm.usage import current_execution_id
from app.observability.events import RunEventStream
from app.prompts.registry import PromptRegistry
from app.research.credibility import load_credibility
from app.schemas.plan import PlanScope, ResearchPlan, SubQuestion
from app.schemas.research import (
    ConflictJudgement,
    ConflictJudgements,
    DraftClaim,
    DraftParagraph,
    DraftSection,
    ExtractedFinding,
    ExtractedFindings,
    WriterSections,
)
from app.tools.fetch import FetchResult
from app.tools.ml_client import MlServiceError
from app.tools.search.base import SearchHit
from app.workers.queue import Job
from app.workers.research_worker import JobOutcome
from app.workflows.config import load_modes
from app.workflows.deps import GraphDeps
from app.workflows.graph import build_graph, open_checkpointer
from app.workflows.runner import ResearchJobHandler
from sqlalchemy import delete, func, select, text
from valkey.asyncio import Valkey

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

CONFIG_DIR = next(
    p for p in (Path("/app/config"), Path(__file__).resolve().parents[3] / "config") if p.exists()
)
PAGE_MARKER = "UNTRUSTEDPAGETEXT"


class ScriptedLlm:
    """Deterministic stand-in for the gateway. It never invents quotes: it copies them."""

    def __init__(
        self,
        fail_writer_once: bool = False,
        n_sq: int = 3,
        same_queries: bool = False,
        on_call: Callable[[str], Awaitable[None]] | None = None,
    ) -> None:
        self.calls: Counter[str] = Counter()
        self.fail_writer_once = fail_writer_once
        self.n_sq, self.same_queries = n_sq, same_queries
        self.on_call = on_call  # e.g. records llm_calls rows so budgets see usage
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
        if alias == "planner":
            out: Any = ResearchPlan(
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
            refs = re.findall(r"^(F\d+) ", user, re.M)
            sections = [
                DraftSection(
                    key=k,
                    heading=k.replace("_", " ").title(),
                    tables=[],
                    paragraphs=[
                        DraftParagraph(
                            claims=[
                                DraftClaim(
                                    text=f"Evidence on {k} (see https://evil.example/x).",
                                    kind="factual",
                                    finding_refs=refs[:2],
                                ),
                                DraftClaim(text="In addition,", kind="connective", finding_refs=[]),
                                DraftClaim(
                                    text="An invented statistic of 87%.",
                                    kind="factual",
                                    finding_refs=["F999"],
                                ),
                            ]
                        )
                    ],
                )
                for k in keys
            ]
            out = WriterSections(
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

    async def search(self, query: str, limit: int) -> list[SearchHit]:
        slug = re.sub(r"\W+", "-", query)
        return [
            SearchHit(
                url=f"https://{self.tag}-site{i}.example.org/{slug}?utm_source=x",
                title=f"Page {i} {query}",
                snippet="",
                source_type="web",
                provider="fixed",
                published_at="2025-06-01",
                doi=None,
                citation_count=None,
            )
            for i in range(5)
        ]


class HtmlFetcher:
    def __init__(self) -> None:
        self.fetched: list[str] = []

    async def fetch(self, url: str) -> FetchResult:
        self.fetched.append(url)
        topic = url.rsplit("/", 1)[-1]
        paragraphs = "".join(
            f"<p>{PAGE_MARKER} Rooftop solar installations grew in region {n} according to the "
            f"{topic} survey published by the energy agency. Households cited lower panel prices "
            f"and net metering rules as reasons for adoption in district {n}.</p>"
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
    settings = Settings()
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
    await engine.dispose()


async def _run(
    env: dict[str, Any],
    llm: ScriptedLlm,
    deliveries: int = 1,
    run_id: uuid.UUID | None = None,
    mode: str = "quick",
    embedder: HashEmbedder | None = None,
    started_ago_s: float | None = None,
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
        providers=[FixedSearch(env["tag"])],
        fetcher=cast(Any, fetcher),
        ml=cast(Any, embedder or HashEmbedder()),
        events=RunEventStream(env["valkey"]),
        modes=load_modes(str(CONFIG_DIR / "research_modes.yaml")),
        credibility=load_credibility(CONFIG_DIR / "credibility.yaml"),
    )
    async with open_checkpointer(env["settings"]) as saver:
        handler = ResearchJobHandler(deps, build_graph(deps, saver), max_deliveries=3)
        try:
            outcome: JobOutcome | Exception = await handler(
                Job(entry_id="1-0", run_id=str(run_id), kind="start", deliveries=deliveries)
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
    assert llm.calls["writer"] == 5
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
        assert {c.verdict for c in claims} <= {"cited", "connective"}
        nodes = (
            await session.scalars(
                select(AgentExecution.node).where(
                    AgentExecution.run_id == run_id, AgentExecution.status == "completed"
                )
            )
        ).all()
        assert set(nodes) == {
            "plan_research",
            "search_subquestion",
            "rank_and_select",
            "summarize",
            "synthesize",
            "write_report",
            "verify",
            "persist",
        }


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
    search = await _branches(env, run_id, "search_subquestion")
    summarize = await _branches(env, run_id, "summarize")
    assert len(search) == 5
    assert len({d["sub_question_id"] for d in search}) == 5
    assert len(summarize) == 5
    assert llm.calls["extractor"] == 5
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

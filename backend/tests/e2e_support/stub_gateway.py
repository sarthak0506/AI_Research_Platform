"""An OpenAI-compatible stand-in for the gateway, for end-to-end tests only.

Each agent is recognised by the name of the JSON schema it asks for. Answers are derived from the
prompt and never invent evidence: findings quote a sentence of the chunk verbatim, and report
claims repeat a finding's statement and cite that finding. Run:
``uvicorn tests.e2e_support.stub_gateway:app --host 0.0.0.0 --port 8080``.
"""

import itertools
import json
import re
import time
from typing import Any

from app.reports.sections import SECTIONS
from app.schemas.evaluation import JudgeCriterion, JudgeRubric, JudgeScore
from app.schemas.plan import PlanScope, ResearchPlan, SubQuestion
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
from fastapi import FastAPI, Request
from pydantic import BaseModel

app = FastAPI(title="ResearchOS stub gateway (tests only)")
_ids = itertools.count(1)
ASPECTS = ("current adoption", "costs and benefits", "barriers and risks")
HEADINGS = dict(SECTIONS)


def _plan(prompt: str) -> ResearchPlan:
    found = re.search(r"<topic>\s*(.*?)\s*</topic>", prompt, re.S)
    topic = (found.group(1) if found else "the topic")[:200]
    return ResearchPlan(
        intent=f"Summarise the evidence on {topic}",
        scope=PlanScope(geography=None, timeframe=None, audience=None),
        sub_questions=[
            SubQuestion(
                id=f"sq{i}",
                q=f"What is known about {topic}: {aspect}?",
                queries=[f"{topic} {aspect}"],
            )
            for i, aspect in enumerate(ASPECTS, start=1)
        ],
        source_needs=[],
    )


def _sentences(body: str) -> list[str]:
    """Single-line sentences long enough to state something (headings and the notice skipped)."""
    out = []
    for line in body.splitlines():
        for sentence in re.split(r"(?<=\.)\s+", line.strip()):
            if len(sentence) > 40 and sentence.endswith(".") and "fixture" not in sentence:
                out.append(sentence[:280])
    return out


def _findings(prompt: str) -> ExtractedFindings:
    chunks = re.findall(r'<chunk id="(C\d+)" source="[^"]*"[^>]*>\n(.*?)\n</chunk>', prompt, re.S)
    findings = [
        ExtractedFinding(
            chunk_ref=ref,
            statement=sentence,
            kind="fact",
            quote=sentence,
            numbers=[],
            entities=[],
            time_context=None,
        )
        for ref, body in chunks[:4]
        for sentence in _sentences(body)[:2]
    ]
    return ExtractedFindings(findings=findings)


def _sections(prompt: str, revising: bool) -> WriterSections | RevisedSections:
    keys = re.findall(r'- key "(\w+)"', prompt)
    statements = re.findall(r"^(F\d+) \[[^\]]*\] (.*)$", prompt, re.M)
    sections = []
    for i, key in enumerate(keys):
        claims: list[DraftClaim] = []
        for j in range(min(2, len(statements))):
            ref, text = statements[(2 * i + j) % len(statements)]
            if j:
                claims.append(DraftClaim(text="In addition,", kind="connective", finding_refs=[]))
            claims.append(DraftClaim(text=text[:700], kind="factual", finding_refs=[ref]))
        if not claims:
            claims = [
                DraftClaim(text="No findings were available.", kind="connective", finding_refs=[])
            ]
        sections.append(
            DraftSection(
                key=key,
                heading=HEADINGS.get(key, key.replace("_", " ").title()),
                tables=[],
                paragraphs=[DraftParagraph(claims=claims)],
            )
        )
    title = None
    if "concise title" in prompt:
        title = "Evidence summary (end-to-end test fixture)"
    model = RevisedSections if revising else WriterSections
    return model(title=title, sections=sections)


def answer(schema: str, prompt: str) -> BaseModel:
    if schema == "planner_plan":
        return _plan(prompt)
    if schema == "planner_gap_queries":
        gaps = re.findall(r'<sub_question id="(S\d+)">\s*(.*?)\s*<', prompt, re.S)
        return GapQueries(items=[GapQuery(sq_ref=g, queries=[q[:120]]) for g, q in gaps])
    if schema == "extractor_findings":
        return _findings(prompt)
    if schema == "verifier_claims":
        return ClaimChecks(
            checks=[
                ClaimCheck(claim_ref=k, verdict="supported", reason="The quote states it.")
                for k in re.findall(r'<claim id="(K\d+)">', prompt)
            ]
        )
    if schema == "synthesizer_conflicts":
        return ConflictJudgements(
            judgements=[
                ConflictJudgement(pair_ref=p, verdict="compatible", reason="Different aspects.")
                for p in re.findall(r'<pair id="(P\d+)">', prompt)
            ]
        )
    if schema in ("writer_sections", "writer_revise"):
        return _sections(prompt, revising=schema == "writer_revise")
    if schema == "judge_criterion":
        return JudgeCriterion(result=JudgeScore(score=4, reason="Covers the sub-questions."))
    if schema == "judge_rubric":
        score = JudgeScore(score=4, reason="Covers the sub-questions.")
        return JudgeRubric(relevance=score, coherence=score, completeness=score)
    raise ValueError(f"unknown schema {schema!r}")


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/v1/chat/completions")
async def chat_completions(request: Request) -> dict[str, Any]:
    body = await request.json()
    schema = body["response_format"]["json_schema"]["name"]
    prompt = "\n".join(str(m.get("content", "")) for m in body["messages"])
    content = answer(schema, prompt).model_dump_json()
    prompt_tokens, completion_tokens = len(prompt) // 4, len(content) // 4
    return {
        "id": f"stub-{next(_ids)}",
        "object": "chat.completion",
        "created": int(time.time()),
        "model": body.get("model", "stub"),
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": content},
                "finish_reason": "stop",
            }
        ],
        "usage": {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": prompt_tokens + completion_tokens,
        },
    }


if __name__ == "__main__":  # pragma: no cover - manual check of one schema
    print(json.dumps(answer("planner_plan", "<topic>x</topic>").model_dump(), indent=2))

"""Admin API in-process against real Postgres and Valkey (plan T9.5): the RBAC matrix over every
admin route, audited alias overrides that reach the next LLM call, usage percentiles, and Valkey
stats that never return values. The LLM config is a test-only YAML whose alias and profile names
are unique to the test, so an override written here never changes what the real worker calls."""

import json
import tempfile
import uuid
from collections.abc import AsyncIterator
from datetime import timedelta
from pathlib import Path
from typing import Any, cast

import httpx
import pytest
import pytest_asyncio
from app.core.security import create_access_token
from app.core.settings import Settings
from app.db.models import AuditLog, LlmAliasOverride, LlmCall, User
from app.db.session import make_engine, make_session_factory
from app.guardrails.providers import LocalGuardrailProvider
from app.llm.aliases import load_llm_config
from app.llm.breaker import CircuitBreaker
from app.llm.client import CallContext, LlmClient
from app.llm.overrides import DbOverrideSource
from app.llm.quota import QuotaManager
from app.main import create_app
from app.schemas.plan import ResearchPlan
from app.tools.ml_client import MlServiceClient
from pydantic import SecretStr
from sqlalchemy import delete, select
from valkey.asyncio import Valkey

from tests.guard_fakes import FakeMl

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
SECRET = "integration-test-jwt-secret-0123456789abcdef"  # pragma: allowlist secret

ADMIN_GETS = [
    "/api/v1/admin/overview",
    "/api/v1/admin/runs/active",
    "/api/v1/admin/runs",
    "/api/v1/admin/agents/performance",
    "/api/v1/admin/system/valkey",
    "/api/v1/admin/system/links",
    "/api/v1/admin/system/health",
    "/api/v1/admin/memory/stats",
    "/api/v1/admin/cache/stats",
    "/api/v1/admin/cache/entries",
    "/api/v1/admin/errors",
    "/api/v1/admin/audit-log",
    "/api/v1/admin/evaluations",
    "/api/v1/admin/gateway/status",
    "/api/v1/admin/llm/usage",
    "/api/v1/users",
]
ANALYST_GETS = ["/api/v1/admin/guardrails/events"]
PLAN = {
    "intent": "test",
    "scope": {"geography": None, "timeframe": None, "audience": None},
    "sub_questions": [{"id": "sq1", "q": "What is tested?", "queries": ["test"]}],
    "source_needs": [],
}


def _yaml(tag: str) -> str:
    return f"""
version: 4
defaults: {{ temperature: 0.2, timeout_s: 30 }}
models:
  {tag}_a: {{ id: "groq/itest-a" }}
  {tag}_b: {{ id: "openai/itest-b" }}
aliases:
  {tag}_alias: {{ primary: {tag}_a, fallbacks: [{tag}_b], params: {{ max_tokens: 100 }} }}
"""


@pytest_asyncio.fixture
async def admin_api(valkey: Valkey) -> AsyncIterator[dict[str, Any]]:
    tag = f"itest{uuid.uuid4().hex[:8]}"
    config_path = Path(tempfile.mkdtemp(prefix="llmcfg-")) / "llm.yaml"
    config_path.write_text(_yaml(tag))
    settings = Settings(
        JWT_SECRET=SecretStr(SECRET),
        LOG_FORMAT="console",
        LLM_CONFIG_PATH=str(config_path),
        EXPORT_DIR=tempfile.mkdtemp(prefix="exports-"),
    )
    engine = make_engine(settings)
    sessions = make_session_factory(engine)
    users = {
        role: User(email=f"{tag}-{role}@admin.test", password_hash="x", role=role)
        for role in ("user", "admin", "security_analyst")
    }
    async with sessions() as session:
        session.add_all(users.values())
        await session.commit()

    def auth(role: str) -> dict[str, str]:
        u = users[role]
        t = create_access_token(u.id, u.role, SECRET, "HS256", timedelta(minutes=5))
        return {"Authorization": f"Bearer {t}"}

    app = create_app(settings, guardrails=LocalGuardrailProvider(cast(MlServiceClient, FakeMl())))
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            yield {
                "client": client,
                "auth": auth,
                "users": users,
                "tag": tag,
                "sessions": sessions,
                "config": load_llm_config(config_path, {}),
            }
    ids = [u.id for u in users.values()]
    async with sessions() as session:
        await session.execute(
            delete(LlmAliasOverride).where(LlmAliasOverride.alias.like(f"{tag}%"))
        )
        await session.execute(delete(AuditLog).where(AuditLog.actor_user_id.in_(ids)))
        await session.execute(delete(LlmCall).where(LlmCall.alias.like(f"{tag}%")))
        await session.execute(delete(User).where(User.id.in_(ids)))
        await session.commit()
    await valkey.delete(*[f"cb:{tag}_{p}" for p in "ab"], *[f"cb:{tag}_{p}:probe" for p in "ab"])
    await engine.dispose()


async def test_rbac_matrix(admin_api: dict[str, Any]) -> None:
    client, auth = admin_api["client"], admin_api["auth"]
    for path in ADMIN_GETS + ANALYST_GETS:
        assert (await client.get(path)).status_code == 401, path
        assert (await client.get(path, headers=auth("user"))).status_code == 403, path
        analyst = (await client.get(path, headers=auth("security_analyst"))).status_code
        assert analyst == (200 if path in ANALYST_GETS else 403), path
        admin = await client.get(path, headers=auth("admin"))
        assert admin.status_code == 200, (path, admin.text)
    alias = f"/api/v1/admin/models/aliases/{admin_api['tag']}_alias"
    for role in ("user", "security_analyst"):
        r = await client.patch(alias, json={"enabled": False}, headers=auth(role))
        assert r.status_code == 403
    victim = admin_api["users"]["user"].id
    r = await client.patch(
        f"/api/v1/users/{victim}", json={"role": "admin"}, headers=auth("security_analyst")
    )
    assert r.status_code == 403
    run = f"/api/v1/admin/runs/{uuid.uuid4()}"
    assert (await client.get(run, headers=auth("user"))).status_code == 403
    assert (await client.get(run, headers=auth("admin"))).status_code == 404
    # any signed-in user can read the effective alias mapping
    assert (await client.get("/api/v1/models/aliases", headers=auth("user"))).status_code == 200


async def test_alias_override_is_audited_and_applied_to_next_call(
    admin_api: dict[str, Any], valkey: Valkey
) -> None:
    client, auth, tag = admin_api["client"], admin_api["auth"], admin_api["tag"]
    config = admin_api["config"]
    seen: list[str] = []

    def gateway(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content)["model"])
        content = json.dumps(PLAN)
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"role": "assistant", "content": content}}],
                "usage": {"prompt_tokens": 5, "completion_tokens": 5},
            },
        )

    http = httpx.AsyncClient(transport=httpx.MockTransport(gateway), base_url="http://gw")
    llm = LlmClient(
        config,
        QuotaManager(valkey, config),
        CircuitBreaker(valkey),
        http,
        "test-key",
        override_source=DbOverrideSource(admin_api["sessions"], ttl_s=0),
    )
    messages = [{"role": "user", "content": "plan"}]
    ctx = CallContext(node="plan", run_id=None)
    alias = f"{tag}_alias"
    await llm.complete(alias, messages, ResearchPlan, ctx=ctx)
    assert seen[-1] == "groq/itest-a"

    bad = await client.patch(
        f"/api/v1/admin/models/aliases/{alias}",
        json={"primary": "no_such_profile"},
        headers=auth("admin"),
    )
    assert bad.status_code == 422
    missing = await client.patch(
        "/api/v1/admin/models/aliases/no_such_alias", json={}, headers=auth("admin")
    )
    assert missing.status_code == 404

    r = await client.patch(
        f"/api/v1/admin/models/aliases/{alias}",
        json={"primary": f"{tag}_b", "fallbacks": []},
        headers=auth("admin"),
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["overridden"] is True
    assert [c["profile"] for c in body["chain"]] == [f"{tag}_b"]
    await llm.complete(alias, messages, ResearchPlan, ctx=ctx)
    assert seen[-1] == "openai/itest-b"

    r = await client.patch(
        f"/api/v1/admin/models/aliases/{alias}", json={"reset": True}, headers=auth("admin")
    )
    assert r.status_code == 200
    assert r.json()["overridden"] is False
    await llm.complete(alias, messages, ResearchPlan, ctx=ctx)
    assert seen[-1] == "groq/itest-a"
    await http.aclose()

    admin_id = admin_api["users"]["admin"].id
    async with admin_api["sessions"]() as session:
        rows = list(
            await session.scalars(
                select(AuditLog)
                .where(AuditLog.actor_user_id == admin_id, AuditLog.entity_id == alias)
                .order_by(AuditLog.created_at)
            )
        )
    assert [r.action for r in rows] == ["llm_alias_override", "llm_alias_override_reset"]
    assert rows[0].details["before"] is None
    assert rows[0].details["after"]["primary"] == f"{tag}_b"
    assert rows[1].details["before"]["primary"] == f"{tag}_b"
    assert len(rows[0].ip_hash) == 64  # the IP is stored hashed, never in clear
    log = await client.get("/api/v1/admin/audit-log", headers=auth("admin"))
    assert alias in {e["entity_id"] for e in log.json()}


async def test_llm_usage_p95_computed(admin_api: dict[str, Any]) -> None:
    tag = admin_api["tag"]
    async with admin_api["sessions"]() as session:
        session.add_all(
            LlmCall(
                node="plan",
                alias=f"{tag}_alias",
                provider="groq",
                model="groq/itest-a",
                status="ok" if ms < 100 else "timeout",
                latency_ms=ms * 10,
                input_tokens=10,
                output_tokens=5,
            )
            for ms in range(1, 101)  # 10 ms .. 1000 ms
        )
        await session.commit()
    r = await admin_api["client"].get("/api/v1/admin/llm/usage", headers=admin_api["auth"]("admin"))
    assert r.status_code == 200
    row = next(x for x in r.json() if x["alias"] == f"{tag}_alias")
    assert row["calls"] == 100
    assert row["errors"] == 1
    assert row["input_tokens"] == 1000
    assert row["output_tokens"] == 500
    assert row["p50_ms"] == pytest.approx(505.0)
    assert row["p95_ms"] == pytest.approx(950.5)


async def test_valkey_stats_never_returns_values(admin_api: dict[str, Any], valkey: Valkey) -> None:
    marker = f"secret-value-{uuid.uuid4().hex}"
    key = f"{admin_api['tag']}:probe"
    await valkey.set(key, marker, ex=60)
    try:
        r = await admin_api["client"].get(
            "/api/v1/admin/system/valkey", headers=admin_api["auth"]("admin")
        )
    finally:
        await valkey.delete(key)
    assert r.status_code == 200
    assert marker not in r.text
    assert key not in r.text  # keys are counted by prefix, never listed
    body = r.json()
    assert body["keys_by_prefix"].get(admin_api["tag"], 0) >= 1
    assert body["used_memory"] > 0


async def test_user_role_change_is_audited_and_self_change_refused(
    admin_api: dict[str, Any],
) -> None:
    client, auth, users = admin_api["client"], admin_api["auth"], admin_api["users"]
    me = users["admin"].id
    r = await client.patch(f"/api/v1/users/{me}", json={"role": "user"}, headers=auth("admin"))
    assert r.status_code == 409
    target = users["user"].id
    r = await client.patch(
        f"/api/v1/users/{target}", json={"is_active": False}, headers=auth("admin")
    )
    assert r.status_code == 200
    assert r.json()["is_active"] is False
    # the deactivated user's token is refused at once
    assert (await client.get("/api/v1/research", headers=auth("user"))).status_code == 401
    async with admin_api["sessions"]() as session:
        row = await session.scalar(select(AuditLog).where(AuditLog.entity_id == str(target)))
    assert row is not None
    assert row.action == "user_updated"
    assert row.details == {
        "before": {"role": "user", "is_active": True},
        "after": {"role": "user", "is_active": False},
    }

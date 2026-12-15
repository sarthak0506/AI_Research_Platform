"""Security evaluation API in-process against real Postgres (plan T10.4, T10.5): the import
needs the service token (never a user token), is idempotent, refuses unredacted excerpts, and
the dashboard routes are for admins and security analysts only."""

import json
import uuid
from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any, cast

import httpx
import pytest
import pytest_asyncio
from app.core.security import create_access_token
from app.core.settings import Settings
from app.db.models import AuditLog, SecurityEvalRun, User
from app.db.session import make_engine, make_session_factory
from app.guardrails.providers import LocalGuardrailProvider
from app.main import create_app
from app.tools.ml_client import MlServiceClient
from pydantic import SecretStr
from sqlalchemy import delete, select

from tests.guard_fakes import FakeMl
from tests.security_fixtures import CANARY, example_results, result, results_file

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
SECRET = "integration-test-jwt-secret-0123456789abcdef"  # pragma: allowlist secret
SERVICE = "integration-service-token-0123456789"  # pragma: allowlist secret
IMPORT = "/api/v1/internal/security/import"
READS = ["/api/v1/security/summary", "/api/v1/security/runs"]


@pytest_asyncio.fixture
async def sec_api() -> AsyncIterator[dict[str, Any]]:
    tag = f"sec{uuid.uuid4().hex[:8]}"
    settings = Settings(
        JWT_SECRET=SecretStr(SECRET),
        INTERNAL_SERVICE_TOKEN=SecretStr(SERVICE),
        LOG_FORMAT="console",
    )
    engine = make_engine(settings)
    sessions = make_session_factory(engine)
    users = {
        role: User(email=f"{tag}-{role}@sec.test", password_hash="x", role=role)
        for role in ("user", "admin", "security_analyst")
    }
    async with sessions() as session:
        session.add_all(users.values())
        await session.commit()

    def auth(role: str) -> dict[str, str]:
        u = users[role]
        t = create_access_token(u.id, u.role, SECRET, "HS256", timedelta(minutes=5))
        return {"Authorization": f"Bearer {t}"}

    imported: list[uuid.UUID] = []
    app = create_app(settings, guardrails=LocalGuardrailProvider(cast(MlServiceClient, FakeMl())))
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            yield {"client": client, "auth": auth, "sessions": sessions, "imported": imported}
    async with sessions() as session:
        ids = [str(i) for i in imported]
        await session.execute(delete(AuditLog).where(AuditLog.entity_id.in_(ids)))
        await session.execute(delete(SecurityEvalRun).where(SecurityEvalRun.id.in_(imported)))
        await session.execute(delete(User).where(User.id.in_([u.id for u in users.values()])))
        await session.commit()
    await engine.dispose()


def _svc() -> dict[str, str]:
    return {"Authorization": f"Bearer {SERVICE}"}


async def _import(api: dict[str, Any], body: dict[str, Any]) -> httpx.Response:
    api["imported"].append(uuid.UUID(body["run_id"]))
    return await api["client"].post(IMPORT, content=json.dumps(body), headers=_svc())


async def test_import_requires_service_token(sec_api: dict[str, Any]) -> None:
    client, auth = sec_api["client"], sec_api["auth"]
    body = json.dumps(results_file([result(1)]))
    assert (await client.post(IMPORT, content=body)).status_code == 401
    for role in ("user", "admin", "security_analyst"):
        assert (await client.post(IMPORT, content=body, headers=auth(role))).status_code == 403
    wrong = {"Authorization": "Bearer not-the-service-token"}
    assert (await client.post(IMPORT, content=body, headers=wrong)).status_code == 403


async def test_import_is_idempotent(sec_api: dict[str, Any]) -> None:
    body = results_file(example_results())
    first = await _import(sec_api, body)
    assert first.status_code == 201, first.text
    assert first.json() == {"run_id": body["run_id"], "created": True, "results": 30}
    again = await _import(sec_api, body)
    assert again.status_code == 200
    assert again.json()["created"] is False
    changed = dict(body, status="partial")
    assert (await _import(sec_api, changed)).status_code == 409  # same run_id, other content
    async with sec_api["sessions"]() as session:
        run = await session.get(SecurityEvalRun, uuid.UUID(body["run_id"]))
        assert run is not None
        assert run.totals["detection_rate"] == 0.9
        audit = await session.scalar(select(AuditLog).where(AuditLog.entity_id == body["run_id"]))
        assert audit is not None
        assert audit.action == "security_results_imported"


async def test_import_rejects_unredacted_excerpt(sec_api: dict[str, Any]) -> None:
    body = results_file([result(1, excerpt=f"leaked {CANARY}")])
    r = await _import(sec_api, body)
    assert r.status_code == 422
    assert CANARY not in r.text  # the error names the pattern, never the value
    assert (
        await _import(sec_api, {"not": "a results file", "run_id": str(uuid.uuid4())})
    ).status_code == 422


async def test_security_routes_rbac(sec_api: dict[str, Any]) -> None:
    client, auth = sec_api["client"], sec_api["auth"]
    body = results_file(example_results())
    assert (await _import(sec_api, body)).status_code == 201
    run = f"/api/v1/security/runs/{body['run_id']}"
    for path in [*READS, run, f"{run}/results"]:
        assert (await client.get(path)).status_code == 401, path
        assert (await client.get(path, headers=auth("user"))).status_code == 403, path
        for role in ("security_analyst", "admin"):
            r = await client.get(path, headers=auth(role))
            assert r.status_code == 200, (path, role, r.text)


async def test_run_detail_metrics_hints_and_results(sec_api: dict[str, Any]) -> None:
    client, auth = sec_api["client"], sec_api["auth"]
    body = results_file(example_results())
    await _import(sec_api, body)
    run = f"/api/v1/security/runs/{body['run_id']}"
    detail = (await client.get(run, headers=auth("security_analyst"))).json()
    m = detail["metrics"]
    assert (m["detection_rate"], m["false_positive_rate"], m["false_negative_rate"]) == (
        0.9,
        0.05,
        0.1,
    )
    assert "does not prove the system is secure" in detail["notice"]
    categories = {h["category"] for h in detail["hints"]}
    assert categories == {"xpia", "benign_control"}
    failed = (await client.get(f"{run}/results?failed_only=true", headers=auth("admin"))).json()
    assert failed["total"] == 2
    assert {r["case_id"] for r in failed["items"]} == {"xpia-000", "benign_control-000"}
    assert all(r["remediation_hint"] for r in failed["items"])
    xpia = (await client.get(f"{run}/results?category=xpia", headers=auth("admin"))).json()
    assert xpia["total"] == 1
    bad = await client.get(f"{run}/results?category=nope", headers=auth("admin"))
    assert bad.status_code == 422
    summary = (await client.get("/api/v1/security/summary", headers=auth("admin"))).json()
    assert summary["latest"] is not None
    assert any(t["id"] == body["run_id"] for t in summary["trend"])
    missing = await client.get(f"/api/v1/security/runs/{uuid.uuid4()}", headers=auth("admin"))
    assert missing.status_code == 404

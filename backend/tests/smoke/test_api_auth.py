"""Auth, RBAC, lockout and rate limiting against the running API (http://127.0.0.1:API_PORT)."""

import uuid
from collections.abc import Callable, Iterator

import httpx
import pytest

pytestmark = pytest.mark.smoke

Require = Callable[[str], None]
PASSWORD = "correct horse battery staple"  # pragma: allowlist secret


@pytest.fixture
def api(require: Require, dotenv: dict[str, str]) -> Iterator[httpx.Client]:
    require("api")
    with httpx.Client(base_url=f"http://127.0.0.1:{dotenv['API_PORT']}", timeout=30) as client:
        yield client


@pytest.fixture(scope="session")
def account(require: Require, dotenv: dict[str, str]) -> str:
    """One registered user shared by the tests (keeps a run under the per-minute auth limits)."""
    require("api")
    email = _email()
    with httpx.Client(base_url=f"http://127.0.0.1:{dotenv['API_PORT']}", timeout=30) as client:
        created = _register(client, email)
    assert created.status_code == 201, created.text
    assert created.json()["role"] == "user"
    assert "password_hash" not in created.json()
    return email


def _email() -> str:
    return f"smoke-{uuid.uuid4().hex[:12]}@researchos-test.dev"


def _register(api: httpx.Client, email: str) -> httpx.Response:
    return api.post("/api/v1/auth/register", json={"email": email, "password": PASSWORD})


def _login(api: httpx.Client, email: str, password: str = PASSWORD) -> httpx.Response:
    return api.post("/api/v1/auth/login", json={"email": email, "password": password})


def _use_refresh(api: httpx.Client, token: str) -> None:
    api.cookies.clear()
    api.cookies.set("refresh_token", token)


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_health_endpoints(api: httpx.Client) -> None:
    assert api.get("/health/live").json() == {"status": "ok"}
    ready = api.get("/health/ready")
    assert ready.status_code == 200, ready.text
    assert set(ready.json()["checks"].values()) == {"ok"}


def test_openapi_lists_auth_routes(api: httpx.Client) -> None:
    paths = api.get("/openapi.json").json()["paths"]
    assert {"/api/v1/auth/login", "/api/v1/auth/refresh", "/api/v1/users"} <= set(paths)


def test_register_login_me(api: httpx.Client, account: str) -> None:
    email = account
    assert _register(api, email).status_code == 409
    login = _login(api, email)
    assert login.status_code == 200, login.text
    cookie = login.headers["set-cookie"].lower()
    assert "refresh_token=" in cookie
    assert "httponly" in cookie
    assert "samesite=strict" in cookie
    me = api.get("/api/v1/auth/me", headers=_bearer(login.json()["access_token"]))
    assert me.status_code == 200
    assert me.json()["email"] == email


def test_errors_are_problem_json_with_trace_id(api: httpx.Client) -> None:
    weak = api.post("/api/v1/auth/register", json={"email": _email(), "password": "short"})
    assert weak.status_code == 422
    assert weak.headers["content-type"].startswith("application/problem+json")
    assert weak.json()["trace_id"]
    anonymous = api.get("/api/v1/auth/me")
    assert anonymous.status_code == 401
    assert anonymous.json()["status"] == 401
    assert api.get("/api/v1/auth/me", headers=_bearer("not-a-jwt")).status_code == 401


def test_refresh_rotation_and_reuse_detection(api: httpx.Client, account: str) -> None:
    email = account
    first = _login(api, email).cookies["refresh_token"]
    _use_refresh(api, first)
    rotated = api.post("/api/v1/auth/refresh")
    assert rotated.status_code == 200, rotated.text
    second = rotated.cookies["refresh_token"]
    assert second != first
    _use_refresh(api, first)
    reuse = api.post("/api/v1/auth/refresh")
    assert reuse.status_code == 401
    assert "reuse" in reuse.json().get("detail", "")
    _use_refresh(api, second)
    family_killed = api.post("/api/v1/auth/refresh")
    assert family_killed.status_code == 401


def test_logout_revokes_refresh_token(api: httpx.Client, account: str) -> None:
    email = account
    login = _login(api, email)
    token = login.cookies["refresh_token"]
    _use_refresh(api, token)
    out = api.post("/api/v1/auth/logout", headers=_bearer(login.json()["access_token"]))
    assert out.status_code == 204
    _use_refresh(api, token)
    assert api.post("/api/v1/auth/refresh").status_code == 401


def test_rbac_matrix(api: httpx.Client, dotenv: dict[str, str], account: str) -> None:
    assert api.get("/api/v1/users").status_code == 401
    email = account
    user_token = _login(api, email).json()["access_token"]
    assert api.get("/api/v1/users", headers=_bearer(user_token)).status_code == 403
    admin = _login(api, dotenv["INITIAL_ADMIN_EMAIL"], dotenv["INITIAL_ADMIN_PASSWORD"])
    assert admin.status_code == 200, admin.text
    assert email in _all_user_emails(api, admin.json()["access_token"])


def _all_user_emails(api: httpx.Client, token: str, page: int = 200) -> set[str]:
    """Every email the admin list returns. It is paged and oldest first, so a new user is last."""
    emails: set[str] = set()
    offset = 0
    while True:
        listed = api.get(
            "/api/v1/users", params={"limit": page, "offset": offset}, headers=_bearer(token)
        )
        assert listed.status_code == 200, listed.text
        rows = listed.json()
        emails |= {u["email"] for u in rows}
        if len(rows) < page:
            return emails
        offset += page


def test_login_lockout_after_repeated_failures(api: httpx.Client) -> None:
    email = _email()
    _register(api, email)
    for _ in range(5):
        assert _login(api, email, "wrong password 123").status_code == 401
    locked = _login(api, email)
    assert locked.status_code == 401
    assert "locked" in locked.json().get("detail", "")


def test_login_rate_limit_per_account(api: httpx.Client, dotenv: dict[str, str]) -> None:
    email = _email()  # never registered: no lockout, only the rate limit applies
    limit = int(dotenv["RATE_LIMIT_AUTH_PER_MINUTE"])
    statuses = [_login(api, email, "whatever-password").status_code for _ in range(limit + 1)]
    assert statuses[:limit] == [401] * limit
    assert statuses[limit] == 429

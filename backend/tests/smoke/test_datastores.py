import subprocess
from collections.abc import Callable

import pytest

from .conftest import compose, compose_exec, project_name

pytestmark = pytest.mark.smoke

Require = Callable[[str], None]


def _psql(sql: str, dotenv: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return compose_exec(
        "postgres",
        "psql",
        "-v",
        "ON_ERROR_STOP=1",
        "-U",
        dotenv["POSTGRES_USER"],
        "-d",
        dotenv["POSTGRES_DB"],
        "-tAc",
        sql,
    )


def _psql_as(role: str, password: str, db: str, sql: str) -> subprocess.CompletedProcess[str]:
    url = f"postgresql://{role}:{password}@postgres:5432/{db}"
    return compose(
        "run",
        "--rm",
        "--no-deps",
        "-T",
        "--entrypoint",
        "psql",
        "postgres",
        url,
        "-v",
        "ON_ERROR_STOP=1",
        "-tAc",
        sql,
    )


def test_postgres_extensions_installed(require: Require, dotenv: dict[str, str]) -> None:
    require("postgres")
    result = _psql("select extname from pg_extension", dotenv)
    assert {"vector", "citext", "pg_trgm"} <= set(result.stdout.split())


def test_app_roles_exist(require: Require, dotenv: dict[str, str]) -> None:
    require("postgres")
    roles = set(_psql("select rolname from pg_roles", dotenv).stdout.split())
    missing = {"app_migrator", "app_rw", "readonly"} - roles
    assert not missing, f"roles missing {missing}: volume predates init script; run `make reset`"


def test_langgraph_schema_owned_by_migrator(require: Require, dotenv: dict[str, str]) -> None:
    require("postgres")
    sql = "select nspowner::regrole from pg_namespace where nspname = 'langgraph'"
    assert _psql(sql, dotenv).stdout.strip() == "app_migrator"


@pytest.mark.parametrize(
    ("role", "var"),
    [
        ("app_migrator", "POSTGRES_MIGRATOR_PASSWORD"),
        ("app_rw", "POSTGRES_APP_PASSWORD"),
        ("readonly", "POSTGRES_READONLY_PASSWORD"),
    ],
)
def test_roles_log_in_over_the_network(
    require: Require, dotenv: dict[str, str], role: str, var: str
) -> None:
    require("postgres")
    result = _psql_as(role, dotenv[var], dotenv["POSTGRES_DB"], "select current_user")
    assert result.stdout.strip() == role, result.stderr[-300:]


def test_app_rw_cannot_create_tables(require: Require, dotenv: dict[str, str]) -> None:
    require("postgres")
    result = _psql_as(
        "app_rw", dotenv["POSTGRES_APP_PASSWORD"], dotenv["POSTGRES_DB"], "create table t (x int)"
    )
    assert result.returncode != 0
    assert "permission denied" in result.stderr


def test_valkey_requires_auth(require: Require) -> None:
    require("valkey")
    result = compose_exec("valkey", "valkey-cli", "ping")
    assert "NOAUTH" in result.stdout + result.stderr


def test_valkey_eviction_and_persistence(require: Require, dotenv: dict[str, str]) -> None:
    require("valkey")
    auth = ["valkey-cli", "--no-auth-warning", "-a", dotenv["VALKEY_PASSWORD"]]
    policy = compose_exec("valkey", *auth, "config", "get", "maxmemory-policy").stdout.split()
    aof = compose_exec("valkey", *auth, "config", "get", "appendonly").stdout.split()
    assert policy[-1] == "volatile-lru"
    assert aof[-1] == "yes"


def test_backend_network_is_internal_at_runtime(require: Require) -> None:
    require("postgres")
    result = subprocess.run(
        ["docker", "network", "inspect", f"{project_name()}_backend", "-f", "{{.Internal}}"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.stdout.strip() == "true"

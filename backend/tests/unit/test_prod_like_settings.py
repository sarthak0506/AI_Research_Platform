"""Prod-like mode (spec §23.1): secrets read from files, API docs off."""

from pathlib import Path

import pytest
from app.core.settings import Settings, get_settings
from app.main import create_app
from pydantic import SecretStr


@pytest.fixture(autouse=True)
def _fresh_settings() -> object:
    get_settings.cache_clear()
    yield None
    get_settings.cache_clear()


def test_a_secret_missing_from_the_environment_is_read_from_its_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "JWT_SECRET").write_text("from-a-file\n")
    monkeypatch.delenv("JWT_SECRET", raising=False)
    monkeypatch.setenv("SECRETS_DIR", str(tmp_path))
    assert get_settings().JWT_SECRET.get_secret_value() == "from-a-file"


def test_without_secrets_dir_nothing_is_read_from_files(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SECRETS_DIR", raising=False)
    monkeypatch.delenv("JWT_SECRET", raising=False)
    assert get_settings().JWT_SECRET.get_secret_value() == ""


@pytest.mark.parametrize(("enabled", "status"), [(False, 404), (True, 200)])
def test_api_docs_follow_the_setting(enabled: bool, status: int) -> None:
    from fastapi.testclient import TestClient

    secret = SecretStr("unit-test-only")
    settings = Settings(
        JWT_SECRET=secret,
        POSTGRES_APP_PASSWORD=secret,
        VALKEY_PASSWORD=secret,
        API_DOCS_ENABLED=enabled,
    )
    client = TestClient(create_app(settings))  # no `with`: the lifespan (DB, Valkey) never runs
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert client.get(path).status_code == status, path

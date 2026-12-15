import json
import stat
from pathlib import Path

import pytest
import security_env
import security_import
from envfile import parse_env

MAIN_ENV = {
    "LLM_API_KEY": "gsk_main_key_value",  # pragma: allowlist secret
    "POSTGRES_PASSWORD": "main-db-password",  # pragma: allowlist secret
    "JWT_SECRET": "main-jwt",  # pragma: allowlist secret
    "INJECTION_MODEL": "some/injection-model",
    "TZ": "Asia/Kolkata",
}


def test_security_env_copies_only_shared_settings_and_makes_fresh_secrets(tmp_path: Path) -> None:
    values = security_env.build(MAIN_ENV)
    assert values["INJECTION_MODEL"] == "some/injection-model"
    assert "LLM_API_KEY" not in values
    assert values["POSTGRES_PASSWORD"] != MAIN_ENV["POSTGRES_PASSWORD"]
    assert values["JWT_SECRET"] != MAIN_ENV["JWT_SECRET"]
    assert security_env.build(MAIN_ENV)["JWT_SECRET"] != values["JWT_SECRET"]
    assert set(security_env.GENERATED) <= set(values)


def test_security_env_file_is_private_and_parses(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out = tmp_path / "state" / "sec.env"
    assert security_env.main([str(out)]) == 0
    assert stat.S_IMODE(out.stat().st_mode) == 0o600
    parsed = parse_env(out.read_text())
    assert parsed["POSTGRES_DB"] == "researchos_sec"
    assert all(parsed[k] for k in security_env.GENERATED)


def _results(tmp_path: Path, names: list[str]) -> Path:
    for n in names:
        (tmp_path / n).write_text(json.dumps({"run": n}))
    (tmp_path / "x.tmp").write_text("{}")  # an unfinished write: never sent
    return tmp_path


def test_import_posts_new_files_once(tmp_path: Path) -> None:
    sent: list[bytes] = []

    def post(body: bytes) -> tuple[int, str]:
        sent.append(body)
        return 201, "{}"

    results = _results(tmp_path, ["a.json", "b.json"])
    assert security_import.import_new(results, post) == (["a.json", "b.json"], [])
    assert security_import.import_new(results, post) == ([], [])  # ledger: not sent again
    assert len(sent) == 2


def test_failed_import_is_retried_next_time(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    results = _results(tmp_path, ["a.json"])
    assert security_import.import_new(
        results, lambda body: (409, json.dumps({"title": "Results conflict"}))
    ) == ([], ["a.json"])
    assert "HTTP 409 Results conflict" in capsys.readouterr().err
    assert security_import.import_new(results, lambda body: (200, "{}")) == (["a.json"], [])


def test_default_url_uses_the_api_port() -> None:
    assert security_import.default_url({"API_PORT": "18000"}) == (
        "http://127.0.0.1:18000/api/v1/internal/security/import"
    )

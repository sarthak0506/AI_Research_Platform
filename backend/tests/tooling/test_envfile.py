import re
import stat
import subprocess
import sys
from pathlib import Path

from envfile import default_token, generate_secrets, parse_env

SCRIPT = Path(__file__).resolve().parents[3] / "scripts" / "envfile.py"


def _run(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args], capture_output=True, text=True, check=False
    )


def test_parse_env_strips_inline_comments() -> None:
    text = "A=1   # c\nB=x#y\n# z\n\nC=\n"
    assert parse_env(text) == {"A": "1", "B": "x#y", "C": ""}


def test_parse_env_handles_crlf_and_quotes() -> None:
    assert parse_env("A=\"q v\"\r\nB='s'\r\n") == {"A": "q v", "B": "s"}


def test_generate_replaces_only_placeholders() -> None:
    text, names = generate_secrets("A=__GENERATE__  # c\nB=keep\n", token=lambda: "T")
    assert text == "A=T  # c\nB=keep\n"
    assert names == ["A"]


def test_generate_prefix_placeholder() -> None:
    text, names = generate_secrets("K=__GENERATE:sk-bf-__\n", token=lambda: "T")
    assert parse_env(text) == {"K": "sk-bf-T"}
    assert names == ["K"]


def test_generate_preserves_existing_values() -> None:
    first, _ = generate_secrets("A=__GENERATE__\nGROQ_API_KEY=gsk_x\n")
    second, names = generate_secrets(first)
    assert second == first
    assert names == []
    assert parse_env(second)["GROQ_API_KEY"] == "gsk_x"


def test_generated_values_are_unique() -> None:
    text, _ = generate_secrets("A=__GENERATE__\nB=__GENERATE__\nC=__GENERATE__\n", default_token)
    values = list(parse_env(text).values())
    assert len(set(values)) == 3
    assert all(re.fullmatch(r"[0-9a-f]{64}", v) for v in values)


def test_cli_generate_creates_env_with_mode_600(tmp_path: Path) -> None:
    example = tmp_path / ".env.example"
    example.write_text("A=__GENERATE__\n")
    env = tmp_path / ".env"
    result = _run("generate", "--env", str(env), "--example", str(example))
    assert result.returncode == 0, result.stderr
    assert stat.S_IMODE(env.stat().st_mode) == 0o600


def test_cli_generate_appends_keys_missing_from_env(tmp_path: Path) -> None:
    example = tmp_path / ".env.example"
    env = tmp_path / ".env"
    example.write_text("A=__GENERATE__\n")
    assert _run("generate", "--env", str(env), "--example", str(example)).returncode == 0
    original = parse_env(env.read_text())["A"]
    example.write_text("A=__GENERATE__\nNEW=__GENERATE__  # added later\n")
    assert _run("generate", "--env", str(env), "--example", str(example)).returncode == 0
    values = parse_env(env.read_text())
    assert values["A"] == original
    assert re.fullmatch(r"[0-9a-f]{64}", values["NEW"])


def test_cli_generate_fills_placeholders_the_example_now_generates(tmp_path: Path) -> None:
    example = tmp_path / ".env.example"
    env = tmp_path / ".env"
    env.write_text("KEY=__FROM_SOME_UI__  # note\nOWN=my-value\nOTHER=__FROM_PROVIDER__\n")
    example.write_text("KEY=__GENERATE:pk-__\nOWN=__GENERATE__\nOTHER=__FROM_PROVIDER__\n")
    assert _run("generate", "--env", str(env), "--example", str(example)).returncode == 0
    values = parse_env(env.read_text())
    assert re.fullmatch(r"pk-[0-9a-f]{64}", values["KEY"])
    assert values["OWN"] == "my-value"  # a filled-in value is never replaced
    assert values["OTHER"] == "__FROM_PROVIDER__"  # still the user's to fill in
    assert "# note" in env.read_text()


def test_cli_generate_never_prints_values(tmp_path: Path) -> None:
    example = tmp_path / ".env.example"
    example.write_text("SECRET_ONE=__GENERATE__\n")
    env = tmp_path / ".env"
    result = _run("generate", "--env", str(env), "--example", str(example))
    value = parse_env(env.read_text())["SECRET_ONE"]
    assert "SECRET_ONE" in result.stdout
    assert value not in result.stdout + result.stderr


def test_cli_check_fails_on_ungenerated_or_missing(tmp_path: Path) -> None:
    example = tmp_path / ".env.example"
    env = tmp_path / ".env"
    example.write_text("A=__GENERATE__\nB=1\n")
    env.write_text("A=__GENERATE__\nB=1\n")
    result = _run("check", "--env", str(env), "--example", str(example))
    assert result.returncode == 1
    assert "A" in result.stderr
    env.write_text("A=x\n")
    result = _run("check", "--env", str(env), "--example", str(example))
    assert result.returncode == 1
    assert "B" in result.stderr


def test_cli_check_warns_on_from_placeholders(tmp_path: Path) -> None:
    example = tmp_path / ".env.example"
    env = tmp_path / ".env"
    example.write_text("GROQ_API_KEY=__FROM_X__\n")
    env.write_text("GROQ_API_KEY=__FROM_X__\n")
    result = _run("check", "--env", str(env), "--example", str(example))
    assert result.returncode == 0
    assert "GROQ_API_KEY" in result.stderr

"""One real planner call through the running stack (spends free-tier quota). `make smoke-live`."""

import json

import pytest

from tests.smoke.conftest import compose

pytestmark = [pytest.mark.smoke, pytest.mark.live]


def test_planner_call_end_to_end(require: object, dotenv: dict[str, str]) -> None:
    key = dotenv.get("GROQ_API_KEY", "")
    if not key or key.startswith("__"):
        pytest.skip("GROQ_API_KEY not set in .env")
    require("api")  # type: ignore[operator]
    result = compose("run", "--rm", "--no-deps", "api", "python", "-m", "app.llm.check")
    assert result.returncode == 0, result.stdout[-2000:] + result.stderr[-2000:]
    report = json.loads(result.stdout[result.stdout.index("{") :])
    assert report["ok"] is True
    assert 1 <= len(report["plan"]["sub_questions"]) <= 3
    assert report["tokens"]["input"] > 0

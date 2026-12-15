import json
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import Any

import pytest

Require = Callable[[str], None]


def _base(dotenv: dict[str, str]) -> str:
    return f"http://127.0.0.1:{dotenv['GATEWAY_ADMIN_PORT']}"


def _chat_body(dotenv: dict[str, str]) -> bytes:
    body = {
        "model": dotenv["LLM_MODEL_SMALL"],
        "messages": [{"role": "user", "content": "Reply with the single word: pong"}],
        "max_tokens": 300,
        "reasoning_effort": "low",
    }
    return json.dumps(body).encode()


def _post(url: str, data: bytes, headers: dict[str, str]) -> tuple[int, dict[str, str], str]:
    request = urllib.request.Request(  # noqa: S310 - fixed http://127.0.0.1 URL
        url, data=data, headers={"Content-Type": "application/json", **headers}, method="POST"
    )
    try:
        with urllib.request.urlopen(request, timeout=120) as response:  # noqa: S310
            return response.status, dict(response.headers), response.read().decode()
    except urllib.error.HTTPError as error:
        return error.code, dict(error.headers), error.read().decode()


@pytest.mark.smoke
def test_gateway_health(require: Require, dotenv: dict[str, str]) -> None:
    require("gateway")
    with urllib.request.urlopen(_base(dotenv) + "/health", timeout=10) as response:  # noqa: S310
        assert response.status == 200


@pytest.mark.smoke
def test_gateway_admin_api_requires_login(require: Require, dotenv: dict[str, str]) -> None:
    require("gateway")
    with pytest.raises(urllib.error.HTTPError) as excinfo:
        urllib.request.urlopen(_base(dotenv) + "/api/providers", timeout=10)  # noqa: S310
    assert excinfo.value.code == 401


@pytest.mark.smoke
def test_gateway_rejects_missing_virtual_key(require: Require, dotenv: dict[str, str]) -> None:
    require("gateway")
    status, _, _ = _post(_base(dotenv) + "/v1/chat/completions", _chat_body(dotenv), {})
    assert status in (401, 403)


@pytest.mark.smoke
def test_gateway_rejects_wrong_virtual_key(require: Require, dotenv: dict[str, str]) -> None:
    require("gateway")
    headers = {"Authorization": "Bearer sk-bf-" + "0" * 64}
    status, _, _ = _post(_base(dotenv) + "/v1/chat/completions", _chat_body(dotenv), headers)
    assert status in (401, 403)


@pytest.mark.live
def test_groq_completion_through_gateway(require: Require, dotenv: dict[str, str]) -> None:
    key = dotenv.get("GROQ_API_KEY", "")
    if not key or key.startswith("__"):
        pytest.skip("GROQ_API_KEY not set in .env")
    require("gateway")
    headers = {"Authorization": f"Bearer {dotenv['GATEWAY_API_KEY']}"}
    status, response_headers, body = _post(
        _base(dotenv) + "/v1/chat/completions", _chat_body(dotenv), headers
    )
    assert status == 200, f"status {status}: {body[:300]}"
    data: dict[str, Any] = json.loads(body)
    choice = data["choices"][0]
    content = choice["message"].get("content")
    assert isinstance(content, str)
    assert content.strip(), (
        f"empty content, finish_reason={choice.get('finish_reason')}: {body[:300]}"
    )
    lowered = {k.lower(): v for k, v in response_headers.items()}
    assert lowered.get("x-bifrost-routing-info-provider") == "groq"

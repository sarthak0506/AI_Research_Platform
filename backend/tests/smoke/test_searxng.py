import json
from collections.abc import Callable

import pytest

from .conftest import compose, compose_exec

pytestmark = pytest.mark.smoke

Require = Callable[[str], None]
QUERY = "generative ai employment india"


def test_searxng_healthz(require: Require) -> None:
    require("searxng")
    result = compose_exec("searxng", "wget", "-q", "-O", "-", "http://127.0.0.1:8080/healthz")
    assert result.returncode == 0, result.stderr


def test_searxng_not_published(require: Require) -> None:
    require("searxng")
    result = compose("ps", "searxng", "--format", "json")
    service = json.loads(result.stdout.splitlines()[0])
    published = [p for p in service.get("Publishers") or [] if p.get("PublishedPort")]
    assert published == []


@pytest.mark.internet
def test_searxng_returns_json(require: Require) -> None:
    require("searxng")
    url = "http://127.0.0.1:8080/search?q=" + QUERY.replace(" ", "+") + "&format=json"
    result = compose_exec("searxng", "wget", "-q", "-O", "-", url)
    assert result.returncode == 0, result.stderr
    data = json.loads(result.stdout)
    assert isinstance(data["results"], list)
    assert data["query"] == QUERY
    print(f"searxng returned {len(data['results'])} results")

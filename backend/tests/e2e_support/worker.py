"""The research worker with fixture search and fetch (docker-compose.ci.yml only).

Everything else is the production worker: queue, graph, guardrails, ml-service, database. LLM
calls go to the gateway URL as usual, which the CI overlay points at the stub gateway.
"""

import asyncio
from dataclasses import replace
from typing import cast

from app.tools.fetch import SafeFetcher
from app.workers.main import run
from app.workflows.deps import GraphDeps

from tests.e2e_support.fixture_web import FixtureFetcher, FixtureSearch


def with_fixtures(deps: GraphDeps) -> GraphDeps:
    return replace(deps, providers=[FixtureSearch()], fetcher=cast(SafeFetcher, FixtureFetcher()))


if __name__ == "__main__":
    asyncio.run(run(customize=with_fixtures))

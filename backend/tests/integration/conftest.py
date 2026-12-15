"""Integration tests run INSIDE the Compose network (`make integration`), against real Valkey."""

import os
import uuid
from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
from valkey.asyncio import Valkey


@pytest_asyncio.fixture
async def valkey() -> AsyncIterator[Valkey]:
    client = Valkey(
        host=os.environ.get("VALKEY_HOST", "valkey"),
        port=6379,
        password=os.environ["VALKEY_PASSWORD"],
        decode_responses=True,
    )
    yield client
    await client.aclose()


@pytest.fixture
def unique() -> str:
    return f"test:{uuid.uuid4().hex[:10]}"

"""User and refresh-token repositories against real Postgres: soft-deleted users are invisible,
listing is ordered and paged, and revoking touches only the intended tokens."""

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import pytest
import pytest_asyncio
from app.core.settings import Settings
from app.db.models import RefreshToken, User
from app.db.repositories.users import RefreshTokenRepository, UserRepository
from app.db.session import make_engine, make_session_factory
from sqlalchemy.ext.asyncio import AsyncSession

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]
NOW = datetime(2026, 12, 16, 9, 0, tzinfo=UTC)


@pytest_asyncio.fixture
async def session() -> AsyncIterator[tuple[AsyncSession, str]]:
    tag = f"repo{uuid.uuid4().hex[:8]}"
    engine = make_engine(Settings())
    factory = make_session_factory(engine)
    async with factory() as s:
        yield s, tag
        await s.rollback()  # nothing is committed: the rows never outlive the test
    await engine.dispose()


async def _user(repo: UserRepository, tag: str, name: str) -> User:
    return await repo.create(f"{name}@{tag}.example", "hash", display_name=name)


async def test_soft_deleted_users_are_invisible(session: tuple[AsyncSession, str]) -> None:
    s, tag = session
    repo = UserRepository(s)
    alive, gone = await _user(repo, tag, "alive"), await _user(repo, tag, "gone")
    assert alive.role == "user"
    gone.deleted_at = NOW
    await s.flush()
    assert (await repo.by_email(f"alive@{tag}.example")) == alive
    assert (await repo.by_id(alive.id)) == alive
    assert await repo.by_email(f"gone@{tag}.example") is None
    assert await repo.by_id(gone.id) is None
    listed = [u.id for u in await repo.list(limit=10_000)]
    assert alive.id in listed
    assert gone.id not in listed


async def test_list_is_paged_in_creation_order(session: tuple[AsyncSession, str]) -> None:
    s, tag = session
    repo = UserRepository(s)
    created = [await _user(repo, tag, f"u{i}") for i in range(3)]
    for i, user in enumerate(created):  # creation order made explicit for the test
        user.created_at = NOW + timedelta(days=3650, seconds=i)
    await s.flush()
    everyone = [u.id for u in await repo.list(limit=10_000)]
    assert everyone[-3:] == [u.id for u in created]
    total = len(everyone)
    assert [u.id for u in await repo.list(limit=1, offset=total - 2)] == [created[1].id]


async def test_revoking_touches_only_the_intended_tokens(
    session: tuple[AsyncSession, str],
) -> None:
    s, tag = session
    users, tokens = UserRepository(s), RefreshTokenRepository(s)
    a, b = await _user(users, tag, "a"), await _user(users, tag, "b")
    fam1, fam2 = uuid.uuid4(), uuid.uuid4()
    later = NOW + timedelta(days=7)

    async def add(user: User, family: uuid.UUID, name: str) -> RefreshToken:
        return await tokens.add(user.id, f"{tag}-{name}", family, later, user_agent="x" * 300)

    a1, a2, a3, b1 = (
        await add(a, fam1, "a1"),
        await add(a, fam1, "a2"),
        await add(a, fam2, "a3"),
        await add(b, uuid.uuid4(), "b1"),
    )
    assert len(a1.user_agent) == 255
    assert (await tokens.by_hash(f"{tag}-a2")) == a2
    assert await tokens.by_hash(f"{tag}-missing") is None

    await tokens.revoke_family(fam1, NOW)
    for t in (a1, a2, a3, b1):
        await s.refresh(t)
    assert (a1.revoked_at, a2.revoked_at) == (NOW, NOW)
    assert a3.revoked_at is None

    await tokens.revoke_all_for_user(a.id, NOW + timedelta(hours=1))
    for t in (a1, a3, b1):
        await s.refresh(t)
    assert a1.revoked_at == NOW  # an already revoked token keeps its first revocation time
    assert a3.revoked_at == NOW + timedelta(hours=1)
    assert b1.revoked_at is None  # another user's tokens are untouched

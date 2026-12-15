"""Create the initial admin from INITIAL_ADMIN_EMAIL / INITIAL_ADMIN_PASSWORD if it does not exist.

Run after migrations: `python -m app.seed_admin`. Prints the email only, never the password.
"""

import asyncio

from app.core.security import hash_password
from app.core.settings import get_settings
from app.db.repositories.users import UserRepository
from app.db.session import make_engine, make_session_factory


async def seed() -> str:
    settings = get_settings()
    email = settings.INITIAL_ADMIN_EMAIL.strip().lower()
    password = settings.INITIAL_ADMIN_PASSWORD.get_secret_value()
    if not email or not password:
        return "initial admin not configured; skipped"
    engine = make_engine(settings)
    try:
        async with make_session_factory(engine)() as session:
            users = UserRepository(session)
            if await users.by_email(email):
                return f"admin {email} already exists"
            await users.create(email, hash_password(password), "Administrator", role="admin")
            await session.commit()
            return f"admin {email} created"
    finally:
        await engine.dispose()


if __name__ == "__main__":
    print(asyncio.run(seed()))

"""Auth use cases: register, login with lockout, refresh-token rotation with reuse detection."""

import hashlib
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ApiError
from app.core.security import (
    create_access_token,
    hash_password,
    hash_token,
    new_refresh_token,
    verify_password,
)
from app.core.settings import Settings
from app.db.models import User
from app.db.repositories.users import RefreshTokenRepository, UserRepository

# Same cost as a real verification, so unknown emails take as long as wrong passwords.
_DUMMY_HASH = hash_password("timing-equaliser-not-a-real-password")


@dataclass(frozen=True)
class TokenPair:
    access_token: str
    expires_in: int
    refresh_token: str
    refresh_expires_at: datetime


def _ip_hash(ip: str) -> str:
    return hashlib.sha256(ip.encode()).hexdigest() if ip else ""


class AuthService:
    def __init__(self, session: AsyncSession, settings: Settings) -> None:
        self.session = session
        self.settings = settings
        self.users = UserRepository(session)
        self.tokens = RefreshTokenRepository(session)

    async def register(self, email: str, password: str, display_name: str = "") -> User:
        if not self.settings.REGISTRATION_ENABLED:
            raise ApiError(403, "Registration disabled")
        if await self.users.by_email(email):
            raise ApiError(409, "Email already registered")
        user = await self.users.create(email, hash_password(password), display_name)
        await self.session.commit()
        return user

    async def login(self, email: str, password: str, ip: str, user_agent: str) -> TokenPair:
        now = datetime.now(UTC)
        user = await self.users.by_email(email)
        if user is None:
            verify_password(password, _DUMMY_HASH)
            raise ApiError(401, "Invalid credentials")
        if user.locked_until and user.locked_until > now:
            raise ApiError(401, "Invalid credentials", "account temporarily locked")
        if not verify_password(password, user.password_hash) or not user.is_active:
            user.failed_login_count += 1
            if user.failed_login_count >= self.settings.LOGIN_MAX_FAILURES:
                user.locked_until = now + timedelta(minutes=self.settings.LOGIN_LOCKOUT_MINUTES)
                user.failed_login_count = 0
            await self.session.commit()
            raise ApiError(401, "Invalid credentials")
        user.failed_login_count = 0
        user.locked_until = None
        user.last_login_at = now
        pair = await self._issue(user, uuid.uuid4(), ip, user_agent, now)
        await self.session.commit()
        return pair

    async def refresh(self, raw_token: str, ip: str, user_agent: str) -> TokenPair:
        now = datetime.now(UTC)
        stored = await self.tokens.by_hash(hash_token(raw_token))
        if stored is None:
            raise ApiError(401, "Invalid refresh token")
        if stored.revoked_at is not None:
            # A rotated token was presented again: assume theft, kill the whole family.
            await self.tokens.revoke_family(stored.family_id, now)
            await self.session.commit()
            raise ApiError(401, "Invalid refresh token", "refresh token reuse detected")
        if stored.expires_at <= now:
            raise ApiError(401, "Invalid refresh token", "refresh token expired")
        user = await self.users.by_id(stored.user_id)
        if user is None or not user.is_active:
            raise ApiError(401, "Invalid refresh token")
        stored.revoked_at = now
        pair = await self._issue(user, stored.family_id, ip, user_agent, now)
        await self.session.commit()
        return pair

    async def logout(self, raw_token: str | None) -> None:
        if not raw_token:
            return
        stored = await self.tokens.by_hash(hash_token(raw_token))
        if stored is not None:
            await self.tokens.revoke_family(stored.family_id, datetime.now(UTC))
            await self.session.commit()

    async def _issue(
        self, user: User, family_id: uuid.UUID, ip: str, user_agent: str, now: datetime
    ) -> TokenPair:
        ttl = timedelta(minutes=self.settings.JWT_ACCESS_TTL_MINUTES)
        access = create_access_token(
            user.id,
            user.role,
            self.settings.JWT_SECRET.get_secret_value(),
            self.settings.JWT_ALGORITHM,
            ttl,
            now,
        )
        raw = new_refresh_token()
        expires = now + timedelta(days=self.settings.JWT_REFRESH_TTL_DAYS)
        await self.tokens.add(
            user.id, hash_token(raw), family_id, expires, _ip_hash(ip), user_agent
        )
        return TokenPair(access, int(ttl.total_seconds()), raw, expires)

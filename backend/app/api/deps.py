"""FastAPI dependencies: settings, DB session, Valkey, current user, roles, rate limits."""

from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Annotated

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession
from valkey.asyncio import Valkey

from app.core.errors import ApiError
from app.core.rate_limit import SlidingWindowLimiter
from app.core.security import InvalidTokenError, decode_access_token
from app.core.settings import Settings
from app.db.models import User
from app.db.repositories.users import UserRepository
from app.guardrails import GuardrailProvider

_bearer = HTTPBearer(auto_error=False)


def get_app_settings(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    async with request.app.state.session_factory() as session:
        yield session


def get_valkey(request: Request) -> Valkey:
    client: Valkey = request.app.state.valkey
    return client


SettingsDep = Annotated[Settings, Depends(get_app_settings)]
SessionDep = Annotated[AsyncSession, Depends(get_session)]
ValkeyDep = Annotated[Valkey, Depends(get_valkey)]


def get_guardrails(request: Request) -> GuardrailProvider:
    provider: GuardrailProvider = request.app.state.guardrails
    return provider


GuardrailsDep = Annotated[GuardrailProvider, Depends(get_guardrails)]


def client_ip(request: Request) -> str:
    return request.client.host if request.client else ""


async def get_current_user(
    session: SessionDep,
    settings: SettingsDep,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> User:
    unauthorized = ApiError(401, "Not authenticated", headers={"WWW-Authenticate": "Bearer"})
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise unauthorized
    try:
        claims = decode_access_token(
            credentials.credentials, settings.JWT_SECRET.get_secret_value(), settings.JWT_ALGORITHM
        )
    except InvalidTokenError:
        raise unauthorized from None
    user = await UserRepository(session).by_id(claims.user_id)
    if user is None or not user.is_active:
        raise unauthorized
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


def require_roles(*roles: str) -> Callable[[User], Awaitable[User]]:
    async def _check(user: CurrentUser) -> User:
        if user.role not in roles:
            raise ApiError(403, "Forbidden", "insufficient role")
        return user

    return _check


def rate_limit(scope: str, per_minute: Callable[[Settings], int]) -> Callable[..., Awaitable[None]]:
    """Per-IP sliding-window limit for one endpoint scope (e.g. "register")."""

    async def _limit(request: Request, settings: SettingsDep, valkey: ValkeyDep) -> None:
        result = await SlidingWindowLimiter(valkey).hit(
            f"{scope}:ip:{client_ip(request)}", per_minute(settings), 60
        )
        if not result.allowed:
            raise ApiError(
                429, "Too many requests", headers={"Retry-After": str(result.retry_after_s)}
            )

    return _limit

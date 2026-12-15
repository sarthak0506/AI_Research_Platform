"""/api/v1/auth: register, login, refresh, logout, me."""

from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Cookie, Depends, Request, Response, status
from pydantic import BaseModel, ConfigDict, EmailStr, Field

from app.api.deps import (
    CurrentUser,
    SessionDep,
    SettingsDep,
    ValkeyDep,
    client_ip,
    rate_limit,
)
from app.core.errors import ApiError
from app.core.rate_limit import SlidingWindowLimiter
from app.core.settings import Settings
from app.services.auth import AuthService, TokenPair

router = APIRouter(prefix="/auth", tags=["auth"])
REFRESH_COOKIE = "refresh_token"
REFRESH_PATH = "/api/v1/auth"


class RegisterIn(BaseModel):
    email: EmailStr
    password: str = Field(min_length=12, max_length=128)
    display_name: str = Field(default="", max_length=120)


class LoginIn(BaseModel):
    # Not EmailStr: login must work for any stored address (e.g. a seeded admin on a .local domain).
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=128)


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: Any
    email: str
    display_name: str
    role: str
    is_active: bool
    created_at: datetime


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"  # noqa: S105 - OAuth2 token type, not a secret
    expires_in: int


def _auth_limit(s: Settings) -> int:
    return s.RATE_LIMIT_AUTH_PER_MINUTE


def _set_refresh_cookie(response: Response, pair: TokenPair, settings: Settings) -> None:
    response.set_cookie(
        REFRESH_COOKIE,
        pair.refresh_token,
        expires=pair.refresh_expires_at,
        httponly=True,
        secure=settings.secure_cookies,
        samesite="strict",
        path=REFRESH_PATH,
    )


@router.post(
    "/register",
    status_code=status.HTTP_201_CREATED,
    response_model=UserOut,
    dependencies=[Depends(rate_limit("register", _auth_limit))],
)
async def register(body: RegisterIn, session: SessionDep, settings: SettingsDep) -> Any:
    return await AuthService(session, settings).register(
        body.email.lower(), body.password, body.display_name
    )


@router.post("/login", response_model=TokenOut)
async def login(
    body: LoginIn,
    request: Request,
    response: Response,
    session: SessionDep,
    settings: SettingsDep,
    valkey: ValkeyDep,
) -> TokenOut:
    email = body.email.lower()
    limited = await SlidingWindowLimiter(valkey).hit(
        f"login:email:{email}", settings.RATE_LIMIT_AUTH_PER_MINUTE, 60
    )
    if not limited.allowed:
        raise ApiError(
            429, "Too many requests", headers={"Retry-After": str(limited.retry_after_s)}
        )
    pair = await AuthService(session, settings).login(
        email, body.password, client_ip(request), request.headers.get("user-agent", "")
    )
    _set_refresh_cookie(response, pair, settings)
    return TokenOut(access_token=pair.access_token, expires_in=pair.expires_in)


@router.post(
    "/refresh",
    response_model=TokenOut,
    dependencies=[Depends(rate_limit("refresh", lambda s: s.RATE_LIMIT_REQUESTS_PER_MINUTE))],
)
async def refresh(
    request: Request,
    response: Response,
    session: SessionDep,
    settings: SettingsDep,
    refresh_token: Annotated[str | None, Cookie(alias=REFRESH_COOKIE)] = None,
) -> TokenOut:
    if not refresh_token:
        raise ApiError(401, "Invalid refresh token")
    pair = await AuthService(session, settings).refresh(
        refresh_token, client_ip(request), request.headers.get("user-agent", "")
    )
    _set_refresh_cookie(response, pair, settings)
    return TokenOut(access_token=pair.access_token, expires_in=pair.expires_in)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(
    _user: CurrentUser,
    response: Response,
    session: SessionDep,
    settings: SettingsDep,
    refresh_token: Annotated[str | None, Cookie(alias=REFRESH_COOKIE)] = None,
) -> Response:
    await AuthService(session, settings).logout(refresh_token)
    response.status_code = status.HTTP_204_NO_CONTENT
    response.delete_cookie(REFRESH_COOKIE, path=REFRESH_PATH)
    return response


@router.get("/me", response_model=UserOut)
async def me(user: CurrentUser) -> Any:
    return user

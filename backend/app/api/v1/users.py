"""/api/v1/users (admin)."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query

from app.api.deps import SessionDep, require_roles
from app.api.v1.auth import UserOut
from app.db.models import User
from app.db.repositories.users import UserRepository

router = APIRouter(prefix="/users", tags=["users"])
AdminUser = Annotated[User, Depends(require_roles("admin"))]


@router.get("", response_model=list[UserOut])
async def list_users(
    _admin: AdminUser,
    session: SessionDep,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> Any:
    return await UserRepository(session).list(limit, offset)

"""Staff & user account management routes (API-003..API-005, REQ-002)."""

from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import require_roles
from app.models.user import User
from app.schemas.common import RoleType
from app.schemas.user import (
    UserCreateRequest,
    UserCreateResponse,
    UserListResponse,
    UserUpdateRequest,
    UserUpdateResponse,
)
from app.services.user_service import create_user, list_users, update_user

router = APIRouter(prefix="/users", tags=["Users"])


@router.get("", response_model=UserListResponse, status_code=status.HTTP_200_OK)
async def get_users(
    role: RoleType | None = Query(default=None),
    is_active: bool | None = Query(default=None),
    search: str | None = Query(default=None, max_length=100),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("admin")),
) -> UserListResponse:
    """List staff and auditor user accounts (REQ-002, REQ-017, API-003)."""
    return await list_users(
        db,
        institute_id=current_user.institute_id,
        role=role,
        is_active=is_active,
        search=search,
        page=page,
        page_size=page_size,
    )


@router.post("", response_model=UserCreateResponse, status_code=status.HTTP_201_CREATED)
async def post_user(
    payload: UserCreateRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("admin")),
) -> UserCreateResponse:
    """Create a new admin, operator, or viewer account (REQ-002, REQ-015, API-004)."""
    return await create_user(db, payload, current_user)


@router.patch("/{user_id}", response_model=UserUpdateResponse, status_code=status.HTTP_200_OK)
async def patch_user(
    user_id: UUID,
    payload: UserUpdateRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("admin")),
) -> UserUpdateResponse:
    """Update user role, profile, password, or active status (REQ-002, REQ-015, API-005)."""
    return await update_user(db, user_id, payload, current_user)

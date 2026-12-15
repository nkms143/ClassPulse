"""Staff & user account management service (REQ-002, REQ-015)."""

from uuid import UUID

from fastapi import status
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppException
from app.core.security import hash_password_async
from app.core.utils import escape_ilike, normalize_whitespace, now_ist
from app.models.user import User
from app.schemas.user import (
    UserCreateRequest,
    UserCreateResponse,
    UserListItem,
    UserListResponse,
    UserUpdateRequest,
    UserUpdateResponse,
)
from app.services.audit_service import add_audit_log


async def list_users(
    db: AsyncSession,
    *,
    institute_id: UUID,
    role: str | None,
    is_active: bool | None,
    search: str | None,
    page: int,
    page_size: int,
) -> UserListResponse:
    """List paginated users scoped to current_user.institute_id."""
    conditions = [User.institute_id == institute_id]
    if role is not None:
        conditions.append(User.role == role)
    if is_active is not None:
        conditions.append(User.is_active == is_active)
    if search:
        term = f"%{escape_ilike(search.strip())}%"
        conditions.append(
            or_(User.full_name.ilike(term, escape="\\"), User.email.ilike(term, escape="\\"))
        )

    count_stmt = select(func.count(User.id)).where(*conditions)
    total = (await db.execute(count_stmt)).scalar_one()

    stmt = (
        select(User)
        .where(*conditions)
        .order_by(User.created_at.desc(), User.full_name.asc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    rows = (await db.execute(stmt)).scalars().all()

    return UserListResponse(
        items=[UserListItem.model_validate(u) for u in rows],
        total=total,
        page=page,
        page_size=page_size,
    )


async def create_user(
    db: AsyncSession, payload: UserCreateRequest, actor: User
) -> UserCreateResponse:
    """Create a new staff/auditor user account atomically with audit trail."""
    normalized_email = payload.email.strip().lower()
    cleaned_name = normalize_whitespace(payload.full_name)

    try:
        async with db.begin():
            existing = (
                await db.execute(select(User.id).where(func.lower(User.email) == normalized_email))
            ).scalar_one_or_none()
            if existing is not None:
                raise AppException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="A user with this email already exists.",
                    error_code="DUPLICATE_EMAIL",
                )

            now = now_ist()
            user = User(
                institute_id=actor.institute_id,
                full_name=cleaned_name,
                email=normalized_email,
                password_hash=await hash_password_async(payload.password),
                role=payload.role,
                is_active=True,
                created_by=actor.id,
                updated_by=actor.id,
                created_at=now,
                updated_at=now,
            )
            db.add(user)
            await db.flush()

            add_audit_log(
                db,
                actor=actor,
                entity_type="user",
                entity_id=user.id,
                action="CREATE",
                metadata={"email": user.email, "role": user.role},
            )
    except IntegrityError as exc:
        raise AppException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A user with this email already exists.",
            error_code="DUPLICATE_EMAIL",
        ) from exc

    return UserCreateResponse.model_validate(user)


async def update_user(
    db: AsyncSession, user_id: UUID, payload: UserUpdateRequest, actor: User
) -> UserUpdateResponse:
    """Update a user's details, role, password, or active status atomically."""
    async with db.begin():
        user = (
            await db.execute(
                select(User).where(User.id == user_id, User.institute_id == actor.institute_id)
            )
        ).scalar_one_or_none()
        if user is None:
            raise AppException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="User not found.",
                error_code="USER_NOT_FOUND",
            )

        if user.id == actor.id and payload.is_active is False:
            raise AppException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Cannot deactivate own currently authenticated admin account.",
                error_code="SELF_DEACTIVATION_FORBIDDEN",
            )

        action = "UPDATE"
        changed_fields: list[str] = []

        if payload.full_name is not None:
            user.full_name = normalize_whitespace(payload.full_name)
            changed_fields.append("full_name")
        if payload.role is not None:
            user.role = payload.role
            changed_fields.append("role")
        if payload.password is not None:
            user.password_hash = await hash_password_async(payload.password)
            user.token_version = (getattr(user, "token_version", 1) or 1) + 1
            changed_fields.append("password")
        if payload.is_active is not None and payload.is_active != user.is_active:
            action = "DEACTIVATE" if payload.is_active is False else "REACTIVATE"
            user.is_active = payload.is_active
            changed_fields.append("is_active")

        user.updated_by = actor.id
        user.updated_at = now_ist()
        await db.flush()

        add_audit_log(
            db,
            actor=actor,
            entity_type="user",
            entity_id=user.id,
            action=action,
            metadata={"changed_fields": changed_fields, "role": user.role, "is_active": user.is_active},
        )

    return UserUpdateResponse.model_validate(user)

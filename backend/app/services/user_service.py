"""Staff & user account management service (REQ-002, REQ-015)."""

from uuid import UUID

from fastapi import status
from sqlalchemy import delete, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppException
from app.core.security import hash_password_async
from app.core.utils import escape_ilike, normalize_whitespace, now_ist
from app.models.teacher_assignment import TeacherClassAssignment, TeacherFeeHeadPermission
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
    if payload.role != "teacher" and (payload.allow_multiple_classes or payload.can_collect_fees):
        raise AppException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="allow_multiple_classes and can_collect_fees can only be enabled for teacher role.",
            error_code="INVALID_TEACHER_FLAGS",
        )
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
                allow_multiple_classes=payload.allow_multiple_classes,
                can_collect_fees=payload.can_collect_fees,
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
        extra_metadata: dict[str, object] = {}

        old_role = user.role
        target_role = payload.role if payload.role is not None else old_role

        if target_role != "teacher" and (
            payload.allow_multiple_classes is True or payload.can_collect_fees is True
        ):
            raise AppException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="allow_multiple_classes and can_collect_fees can only be enabled for teacher role.",
                error_code="INVALID_TEACHER_FLAGS",
            )

        if payload.full_name is not None:
            user.full_name = normalize_whitespace(payload.full_name)
            changed_fields.append("full_name")
        if payload.role is not None:
            user.role = payload.role
            changed_fields.append("role")

        if old_role == "teacher" and target_role != "teacher":
            user.allow_multiple_classes = False
            user.can_collect_fees = False
            changed_fields.extend(["allow_multiple_classes", "can_collect_fees"])

            removed_class_ids = [
                str(rid)
                for rid in (
                    await db.execute(
                        select(TeacherClassAssignment.id).where(
                            TeacherClassAssignment.institute_id == actor.institute_id,
                            TeacherClassAssignment.user_id == user.id,
                        )
                    )
                )
                .scalars()
                .all()
            ]
            removed_perm_ids = [
                str(pid)
                for pid in (
                    await db.execute(
                        select(TeacherFeeHeadPermission.id).where(
                            TeacherFeeHeadPermission.institute_id == actor.institute_id,
                            TeacherFeeHeadPermission.user_id == user.id,
                        )
                    )
                )
                .scalars()
                .all()
            ]
            if removed_class_ids:
                await db.execute(
                    delete(TeacherClassAssignment).where(
                        TeacherClassAssignment.institute_id == actor.institute_id,
                        TeacherClassAssignment.user_id == user.id,
                    )
                )
            if removed_perm_ids:
                await db.execute(
                    delete(TeacherFeeHeadPermission).where(
                        TeacherFeeHeadPermission.institute_id == actor.institute_id,
                        TeacherFeeHeadPermission.user_id == user.id,
                    )
                )
            extra_metadata["reset_teacher_flags"] = True
            extra_metadata["removed_class_assignment_ids"] = removed_class_ids
            extra_metadata["removed_fee_head_permission_ids"] = removed_perm_ids
            action = "TEACHER_FLAGS_UPDATED"

        if payload.allow_multiple_classes is not None:
            if payload.allow_multiple_classes is False and target_role == "teacher":
                assigned_count = (
                    await db.execute(
                        select(func.count(TeacherClassAssignment.id)).where(
                            TeacherClassAssignment.institute_id == actor.institute_id,
                            TeacherClassAssignment.user_id == user.id,
                        )
                    )
                ).scalar_one()
                if int(assigned_count) >= 2:
                    raise AppException(
                        status_code=status.HTTP_409_CONFLICT,
                        detail="Cannot disable allow_multiple_classes while 2 or more classes are assigned.",
                        error_code="TEACHER_MULTIPLE_CLASSES_ASSIGNED",
                    )
            if payload.allow_multiple_classes != getattr(user, "allow_multiple_classes", False):
                action = "TEACHER_FLAGS_UPDATED"
            user.allow_multiple_classes = payload.allow_multiple_classes
            if "allow_multiple_classes" not in changed_fields:
                changed_fields.append("allow_multiple_classes")
        if payload.can_collect_fees is not None:
            if payload.can_collect_fees != getattr(user, "can_collect_fees", False):
                action = "TEACHER_FLAGS_UPDATED"
            user.can_collect_fees = payload.can_collect_fees
            if "can_collect_fees" not in changed_fields:
                changed_fields.append("can_collect_fees")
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
            metadata={
                "changed_fields": changed_fields,
                "role": user.role,
                "is_active": user.is_active,
                **extra_metadata,
            },
        )

    return UserUpdateResponse.model_validate(user)

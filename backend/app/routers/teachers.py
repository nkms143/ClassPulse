"""Teacher assignments, fee-head permissions, and dedicated teacher portal routes (API-062..API-065, API-067, API-068)."""

from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import require_roles
from app.models.user import User
from app.schemas.v3 import (
    TeacherClassesReplaceRequest,
    TeacherClassesReplaceResponse,
    TeacherClassesResponse,
    TeacherDashboardResponse,
    TeacherFeeHeadPermsReplaceRequest,
    TeacherFeeHeadPermsReplaceResponse,
    TeacherFeeHeadPermsResponse,
    TeacherStudentListResponse,
)
from app.services.teacher_service import (
    get_teacher_classes,
    get_teacher_dashboard,
    get_teacher_fee_head_permissions,
    get_teacher_students,
    replace_teacher_classes,
    replace_teacher_fee_head_permissions,
)

router = APIRouter(tags=["Teachers"])


@router.get(
    "/teachers/{user_id}/classes",
    response_model=TeacherClassesResponse,
    status_code=status.HTTP_200_OK,
)
async def get_classes_for_teacher(
    user_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("admin", "teacher")),
) -> TeacherClassesResponse:
    """List teacher_class_assignments for a teacher (teacher can only view own) (API-062)."""
    return await get_teacher_classes(db, user_id=user_id, actor=current_user)


@router.put(
    "/teachers/{user_id}/classes",
    response_model=TeacherClassesReplaceResponse,
    status_code=status.HTTP_200_OK,
)
async def put_classes_for_teacher(
    user_id: UUID,
    payload: TeacherClassesReplaceRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("admin")),
) -> TeacherClassesReplaceResponse:
    """Atomically replace teacher class assignments (admin-only) (API-063)."""
    return await replace_teacher_classes(db, user_id=user_id, payload=payload, actor=current_user)


@router.get(
    "/teachers/{user_id}/fee-head-permissions",
    response_model=TeacherFeeHeadPermsResponse,
    status_code=status.HTTP_200_OK,
)
async def get_fee_head_permissions_for_teacher(
    user_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("admin", "teacher")),
) -> TeacherFeeHeadPermsResponse:
    """List permitted fee heads for a teacher (teacher can only view own) (API-064)."""
    return await get_teacher_fee_head_permissions(db, user_id=user_id, actor=current_user)


@router.put(
    "/teachers/{user_id}/fee-head-permissions",
    response_model=TeacherFeeHeadPermsReplaceResponse,
    status_code=status.HTTP_200_OK,
)
async def put_fee_head_permissions_for_teacher(
    user_id: UUID,
    payload: TeacherFeeHeadPermsReplaceRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("admin")),
) -> TeacherFeeHeadPermsReplaceResponse:
    """Atomically replace teacher fee-head permissions (admin-only) (API-065)."""
    return await replace_teacher_fee_head_permissions(
        db, user_id=user_id, payload=payload, actor=current_user
    )


@router.get(
    "/teacher/dashboard",
    response_model=TeacherDashboardResponse,
    response_model_exclude_none=True,
    status_code=status.HTTP_200_OK,
)
async def get_teacher_portal_dashboard(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("teacher")),
) -> TeacherDashboardResponse:
    """Dedicated TeacherDashboardResponse strictly omitting fee fields when can_collect_fees=False (API-067)."""
    return await get_teacher_dashboard(db, actor=current_user)


@router.get(
    "/teacher/students",
    response_model=TeacherStudentListResponse,
    response_model_exclude_none=True,
    status_code=status.HTTP_200_OK,
)
async def get_teacher_portal_students(
    batch_id: UUID | None = Query(default=None),
    search: str | None = Query(default=None, max_length=120),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("teacher")),
) -> TeacherStudentListResponse:
    """Dedicated TeacherStudentResponse list strictly omitting fee fields when can_collect_fees=False (API-068)."""
    return await get_teacher_students(db, actor=current_user, batch_id=batch_id, search=search)

"""Fee heads and student fee overrides routes (API-056..API-061)."""

from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import require_roles
from app.models.user import User
from app.schemas.v3 import (
    FeeHeadCreateRequest,
    FeeHeadCreateResponse,
    FeeHeadListResponse,
    FeeHeadUpdateRequest,
    FeeHeadUpdateResponse,
    StudentFeeOverrideCreateRequest,
    StudentFeeOverrideCreateResponse,
    StudentFeeOverrideListResponse,
    StudentFeeOverrideUpdateRequest,
    StudentFeeOverrideUpdateResponse,
)
from app.services.fee_head_service import (
    create_fee_head,
    create_student_fee_override,
    list_fee_heads,
    list_student_fee_overrides,
    update_fee_head,
    update_student_fee_override,
)

router = APIRouter(tags=["Fee Heads & Overrides"])


@router.get("/fee-heads", response_model=FeeHeadListResponse, status_code=status.HTTP_200_OK)
async def get_fee_heads(
    is_active: bool | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("admin", "operator", "viewer", "teacher")),
) -> FeeHeadListResponse:
    """List institute-scoped fee heads (teacher requires can_collect_fees=True) (API-056)."""
    return await list_fee_heads(db, actor=current_user, is_active=is_active)


@router.post("/fee-heads", response_model=FeeHeadCreateResponse, status_code=status.HTTP_201_CREATED)
async def post_fee_head(
    payload: FeeHeadCreateRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("admin")),
) -> FeeHeadCreateResponse:
    """Create a configurable fee head (school mode only, admin-only) (API-057)."""
    return await create_fee_head(db, payload, current_user)


@router.patch(
    "/fee-heads/{fee_head_id}",
    response_model=FeeHeadUpdateResponse,
    status_code=status.HTTP_200_OK,
)
async def patch_fee_head(
    fee_head_id: UUID,
    payload: FeeHeadUpdateRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("admin")),
) -> FeeHeadUpdateResponse:
    """Update or soft-deactivate a fee head (admin-only) (API-058)."""
    return await update_fee_head(db, fee_head_id, payload, current_user)


@router.get(
    "/student-fee-overrides",
    response_model=StudentFeeOverrideListResponse,
    status_code=status.HTTP_200_OK,
)
async def get_student_fee_overrides(
    student_id: UUID | None = Query(default=None),
    fee_head_id: UUID | None = Query(default=None),
    is_enrolled: bool | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("admin")),
) -> StudentFeeOverrideListResponse:
    """List effective-dated student_fee_overrides (admin-only) (API-059)."""
    return await list_student_fee_overrides(
        db,
        institute_id=current_user.institute_id,
        student_id=student_id,
        fee_head_id=fee_head_id,
        is_enrolled=is_enrolled,
    )


@router.post(
    "/student-fee-overrides",
    response_model=StudentFeeOverrideCreateResponse,
    status_code=status.HTTP_201_CREATED,
)
async def post_student_fee_override(
    payload: StudentFeeOverrideCreateRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("admin")),
) -> StudentFeeOverrideCreateResponse:
    """Create opt-in monthly non-Tuition fee override (admin-only) (API-060)."""
    return await create_student_fee_override(db, payload, current_user)


@router.patch(
    "/student-fee-overrides/{override_id}",
    response_model=StudentFeeOverrideUpdateResponse,
    status_code=status.HTTP_200_OK,
)
async def patch_student_fee_override(
    override_id: UUID,
    payload: StudentFeeOverrideUpdateRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("admin")),
) -> StudentFeeOverrideUpdateResponse:
    """Update is_enrolled or snapshot amount on a student_fee_overrides row (admin-only) (API-061)."""
    return await update_student_fee_override(db, override_id, payload, current_user)

"""Platform Super Admin routes for Flow A provisioning & institute lifecycle (API-035..API-038)."""

from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import require_roles
from app.models.user import User
from app.schemas.common import PlanStatusType
from app.schemas.super_admin import (
    SuperAdminCreateInstituteRequest,
    SuperAdminCreateInstituteResponse,
    SuperAdminExtendTrialRequest,
    SuperAdminExtendTrialResponse,
    SuperAdminInstituteListResponse,
    SuperAdminInstituteStatusRequest,
    SuperAdminInstituteStatusResponse,
)
from app.schemas.v3 import InstituteTypeUpdateRequest, InstituteTypeUpdateResponse
from app.services.fee_head_service import update_institute_type
from app.services.super_admin_service import (
    create_institute_with_admin,
    extend_institute_trial,
    list_super_admin_institutes,
    update_institute_status,
)

router = APIRouter(prefix="/super-admin", tags=["Super Admin"])


@router.get(
    "/institutes",
    response_model=SuperAdminInstituteListResponse,
    status_code=status.HTTP_200_OK,
)
async def get_super_admin_institutes(
    plan_status: PlanStatusType | None = Query(default=None),
    is_active: bool | None = Query(default=None),
    search: str | None = Query(default=None, max_length=150),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    _current_user: User = Depends(require_roles("super_admin")),
) -> SuperAdminInstituteListResponse:
    """List enrolled institutes with privacy-safe aggregated counts (REQ-018, API-035)."""
    return await list_super_admin_institutes(
        db,
        plan_status=plan_status,
        is_active=is_active,
        search=search,
        page=page,
        page_size=page_size,
    )


@router.post(
    "/institutes",
    response_model=SuperAdminCreateInstituteResponse,
    status_code=status.HTTP_201_CREATED,
)
async def post_super_admin_institute(
    payload: SuperAdminCreateInstituteRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("super_admin")),
) -> SuperAdminCreateInstituteResponse:
    """Flow A: Atomically create an institute and its initial admin user (REQ-019, API-036)."""
    return await create_institute_with_admin(db, payload, current_user)


@router.patch(
    "/institutes/{institute_id}/status",
    response_model=SuperAdminInstituteStatusResponse,
    status_code=status.HTTP_200_OK,
)
async def patch_super_admin_institute_status(
    institute_id: UUID,
    payload: SuperAdminInstituteStatusRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("super_admin")),
) -> SuperAdminInstituteStatusResponse:
    """Activate, suspend, or update institute plan_status and is_active (REQ-018, REQ-021, API-037)."""
    return await update_institute_status(db, institute_id, payload, current_user)


@router.patch(
    "/institutes/{institute_id}/extend-trial",
    response_model=SuperAdminExtendTrialResponse,
    status_code=status.HTTP_200_OK,
)
async def patch_super_admin_extend_trial(
    institute_id: UUID,
    payload: SuperAdminExtendTrialRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("super_admin")),
) -> SuperAdminExtendTrialResponse:
    """Extend an institute's trial_ends_at by extend_days (REQ-018, REQ-021, API-038)."""
    return await extend_institute_trial(db, institute_id, payload, current_user)


@router.patch(
    "/institutes/{institute_id}/type",
    response_model=InstituteTypeUpdateResponse,
    status_code=status.HTTP_200_OK,
)
async def patch_institute_type(
    institute_id: UUID,
    payload: InstituteTypeUpdateRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("super_admin")),
) -> InstituteTypeUpdateResponse:
    """Switch institute_type between 'tuition' and 'school' (super_admin only) (API-055)."""
    return await update_institute_type(db, institute_id, payload, current_user)

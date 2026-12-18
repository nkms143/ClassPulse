"""Institute settings routes (API-006, API-007, REQ-003)."""

from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import require_roles
from app.models.user import User
from app.schemas.common import ACADEMIC_YEAR_REGEX
from app.schemas.institute_settings import (
    InstituteSettingsGetResponse,
    InstituteSettingsUpdateRequest,
    InstituteSettingsUpdateResponse,
)
from app.schemas.rollover import (
    NonBillingMonthsListResponse,
    NonBillingMonthsReplaceRequest,
    NonBillingMonthsReplaceResponse,
)
from app.services.rollover_service import list_non_billing_months, replace_non_billing_months
from app.services.settings_service import (
    get_institute_settings_response,
    update_institute_settings,
)

router = APIRouter(prefix="/settings", tags=["Institute Settings"])


@router.get(
    "/institute",
    response_model=InstituteSettingsGetResponse,
    status_code=status.HTTP_200_OK,
)
async def get_institute_settings(
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("admin", "operator", "viewer")),
) -> InstituteSettingsGetResponse:
    """Retrieve tenant institute settings including UPI ID (REQ-003, REQ-017, API-006)."""
    return await get_institute_settings_response(db, current_user.institute_id)


@router.put(
    "/institute",
    response_model=InstituteSettingsUpdateResponse,
    status_code=status.HTTP_200_OK,
)
async def put_institute_settings(
    payload: InstituteSettingsUpdateRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("admin")),
) -> InstituteSettingsUpdateResponse:
    """Update singleton institute settings (admin-only) (REQ-003, REQ-015, API-007)."""
    return await update_institute_settings(db, payload, current_user)


@router.get(
    "/non-billing-months",
    response_model=NonBillingMonthsListResponse,
    status_code=status.HTTP_200_OK,
)
async def get_non_billing_months(
    academic_year: str | None = Query(default=None, pattern=ACADEMIC_YEAR_REGEX),
    batch_id: UUID | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("admin", "operator", "viewer")),
) -> NonBillingMonthsListResponse:
    """List institute-scoped non-billing months (REQ-003, REQ-009, API-051)."""
    return await list_non_billing_months(
        db,
        institute_id=current_user.institute_id,
        academic_year=academic_year,
        batch_id=batch_id,
    )


@router.put(
    "/non-billing-months",
    response_model=NonBillingMonthsReplaceResponse,
    status_code=status.HTTP_200_OK,
)
async def put_non_billing_months(
    payload: NonBillingMonthsReplaceRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("admin")),
) -> NonBillingMonthsReplaceResponse:
    """Atomically replace non-billing months for an institute/batch and academic_year (REQ-003, REQ-009, REQ-015, API-052)."""
    return await replace_non_billing_months(db, payload, current_user)

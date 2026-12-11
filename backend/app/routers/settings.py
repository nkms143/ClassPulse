"""Institute settings routes (API-006, API-007, REQ-003)."""

from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import require_roles
from app.models.user import User
from app.schemas.institute_settings import (
    InstituteSettingsGetResponse,
    InstituteSettingsUpdateRequest,
    InstituteSettingsUpdateResponse,
)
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

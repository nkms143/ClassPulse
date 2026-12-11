"""Institute settings service (REQ-003, REQ-015, REQ-017)."""

from uuid import UUID

from fastapi import status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AppException
from app.core.utils import normalize_whitespace, now_ist
from app.models.institute import Institute
from app.models.user import User
from app.schemas.institute_settings import (
    InstituteSettingsGetResponse,
    InstituteSettingsUpdateRequest,
    InstituteSettingsUpdateResponse,
)
from app.services.audit_service import add_audit_log


async def get_institute_by_id(db: AsyncSession, institute_id: UUID) -> Institute:
    """Return the authenticated user's Institute row."""
    row = (
        await db.execute(select(Institute).where(Institute.id == institute_id))
    ).scalar_one_or_none()
    if row is None:
        raise AppException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Institute not found.",
            error_code="INSTITUTE_NOT_FOUND",
        )
    return row


async def get_institute_settings_response(
    db: AsyncSession, institute_id: UUID
) -> InstituteSettingsGetResponse:
    """Fetch tenant institute settings for API-006."""
    row = await get_institute_by_id(db, institute_id)
    return InstituteSettingsGetResponse.model_validate(row)


async def update_institute_settings(
    db: AsyncSession, payload: InstituteSettingsUpdateRequest, actor: User
) -> InstituteSettingsUpdateResponse:
    """Update tenant institute settings atomically with audit log (API-007)."""
    if actor.institute_id is None:
        raise AppException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only institute-scoped admins can update institute settings.",
            error_code="FORBIDDEN",
        )

    async with db.begin():
        row = await get_institute_by_id(db, actor.institute_id)
        row.institute_name = normalize_whitespace(payload.institute_name)
        row.address = normalize_whitespace(payload.address)
        row.phone = payload.phone.strip()
        row.upi_id = payload.upi_id.strip()
        if row.created_by is None:
            row.created_by = actor.id
        row.updated_by = actor.id
        row.updated_at = now_ist()
        await db.flush()

        add_audit_log(
            db,
            actor=actor,
            entity_type="institute_settings",
            entity_id=row.id,
            action="UPDATE",
            metadata={
                "institute_name": row.institute_name,
                "upi_id": row.upi_id,
            },
        )

    return InstituteSettingsUpdateResponse.model_validate(row)

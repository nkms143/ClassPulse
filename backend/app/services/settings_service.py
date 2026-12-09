"""Institute settings service (REQ-003, REQ-015)."""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.utils import normalize_whitespace, now_ist
from app.models.institute_settings import InstituteSettings
from app.models.user import User
from app.schemas.institute_settings import (
    InstituteSettingsGetResponse,
    InstituteSettingsUpdateRequest,
    InstituteSettingsUpdateResponse,
)
from app.services.audit_service import add_audit_log


async def get_or_create_institute_settings(db: AsyncSession) -> InstituteSettings:
    """Return the singleton institute_settings row, creating from .env defaults if absent."""
    row = (
        await db.execute(
            select(InstituteSettings).where(InstituteSettings.singleton_key == "default")
        )
    ).scalar_one_or_none()
    if row is not None:
        return row

    app_settings = get_settings()
    now = now_ist()
    row = InstituteSettings(
        singleton_key="default",
        institute_name=app_settings.DEFAULT_INSTITUTE_NAME,
        address=app_settings.DEFAULT_INSTITUTE_ADDRESS,
        phone=app_settings.DEFAULT_INSTITUTE_PHONE,
        upi_id=app_settings.DEFAULT_INSTITUTE_UPI_ID,
        created_by=None,
        updated_by=None,
        created_at=now,
        updated_at=now,
    )
    db.add(row)
    await db.flush()
    return row


async def get_institute_settings_response(db: AsyncSession) -> InstituteSettingsGetResponse:
    """Fetch singleton institute settings for API-006."""
    row = await get_or_create_institute_settings(db)
    return InstituteSettingsGetResponse.model_validate(row)


async def update_institute_settings(
    db: AsyncSession, payload: InstituteSettingsUpdateRequest, actor: User
) -> InstituteSettingsUpdateResponse:
    """Update singleton institute settings atomically with audit log (API-007)."""
    async with db.begin():
        row = await get_or_create_institute_settings(db)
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

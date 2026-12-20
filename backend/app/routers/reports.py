"""Monthly financial fee ledger and attendance report export routes (API-029, API-030, REQ-014)."""

from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import require_roles
from app.models.user import User
from app.schemas.common import FEE_MONTH_REGEX, ExportFormatType
from app.services.export_service import (
    export_monthly_attendance_report,
    export_monthly_fee_ledger,
)

router = APIRouter(prefix="/reports", tags=["Reports & Exports"])


@router.get("/fees/export", status_code=status.HTTP_200_OK)
async def export_fees_report(
    fee_month: str = Query(..., pattern=FEE_MONTH_REGEX),
    batch_id: UUID | None = Query(default=None),
    fee_head_id: UUID | None = Query(default=None),
    created_by: UUID | None = Query(default=None),
    format: ExportFormatType = Query(...),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("admin", "viewer")),
) -> Response:
    """Export monthly financial fee ledger (admin and viewer only) (REQ-014, REQ-017, API-029)."""
    assert current_user.institute_id is not None
    content, content_type, filename = await export_monthly_fee_ledger(
        db,
        institute_id=current_user.institute_id,
        fee_month=fee_month,
        batch_id=batch_id,
        fee_head_id=fee_head_id,
        created_by=created_by,
        export_format=format,
    )
    return Response(
        content=content,
        media_type=content_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/attendance/export", status_code=status.HTTP_200_OK)
async def export_attendance_report(
    fee_month: str = Query(..., pattern=FEE_MONTH_REGEX),
    batch_id: UUID | None = Query(default=None),
    format: ExportFormatType = Query(...),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("admin", "operator", "viewer")),
) -> Response:
    """Export monthly attendance summary report (admin, operator, and viewer) (REQ-014, REQ-017, API-030)."""
    content, content_type, filename = await export_monthly_attendance_report(
        db,
        institute_id=current_user.institute_id,
        fee_month=fee_month,
        batch_id=batch_id,
        export_format=format,
    )
    return Response(
        content=content,
        media_type=content_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )

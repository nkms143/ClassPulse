"""Daily attendance routes (API-015..API-018, REQ-006, REQ-007, REQ-008)."""

from datetime import date
from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import require_roles
from app.models.user import User
from app.schemas.attendance import (
    AbsentAlertResponse,
    AttendanceBulkRequest,
    AttendanceBulkResponse,
    AttendanceListResponse,
    AttendanceSheetResponse,
)
from app.schemas.common import AttendanceStatusType
from app.services.attendance_service import (
    bulk_upsert_attendance,
    get_attendance_sheet,
    list_attendance_logs,
    send_absent_alert,
)

router = APIRouter(prefix="/attendance", tags=["Attendance"])


@router.get("/sheet", response_model=AttendanceSheetResponse, status_code=status.HTTP_200_OK)
async def get_sheet(
    batch_id: UUID = Query(...),
    attendance_date: date = Query(...),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("admin", "operator", "viewer", "teacher")),
) -> AttendanceSheetResponse:
    """Load daily attendance sheet for a batch and date (REQ-006, API-015)."""
    return await get_attendance_sheet(
        db, batch_id=batch_id, attendance_date=attendance_date, actor=current_user
    )


@router.put("/bulk", response_model=AttendanceBulkResponse, status_code=status.HTTP_200_OK)
async def put_bulk_attendance(
    payload: AttendanceBulkRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("admin", "operator", "teacher")),
) -> AttendanceBulkResponse:
    """Atomically save or update batch attendance for a date (REQ-006, REQ-015, API-016)."""
    return await bulk_upsert_attendance(db, payload, current_user)


@router.get("", response_model=AttendanceListResponse, status_code=status.HTTP_200_OK)
async def get_attendance_logs(
    date_from: date | None = Query(default=None),
    date_to: date | None = Query(default=None),
    batch_id: UUID | None = Query(default=None),
    student_id: UUID | None = Query(default=None),
    status_filter: AttendanceStatusType | None = Query(default=None, alias="status"),
    alert_sent: bool | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("admin", "operator", "viewer", "teacher")),
) -> AttendanceListResponse:
    """List searchable, filterable attendance history (REQ-007, REQ-017, API-017)."""
    return await list_attendance_logs(
        db,
        institute_id=current_user.institute_id,
        date_from=date_from,
        date_to=date_to,
        batch_id=batch_id,
        student_id=student_id,
        status_filter=status_filter,
        alert_sent=alert_sent,
        page=page,
        page_size=page_size,
        teacher_id=current_user.id if current_user.role == "teacher" else None,
    )


@router.post(
    "/{attendance_id}/absent-alert",
    response_model=AbsentAlertResponse,
    status_code=status.HTTP_200_OK,
)
async def post_absent_alert(
    attendance_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("admin", "operator", "teacher")),
) -> AbsentAlertResponse:
    """Generate 1-click WhatsApp absent alert link and mark alert_sent=true (REQ-008, REQ-015, API-018)."""
    return await send_absent_alert(db, attendance_id, current_user)

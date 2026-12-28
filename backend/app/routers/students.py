"""Student directory & profile routes (API-011..API-014, REQ-004, REQ-005)."""

from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import require_roles
from app.core.exceptions import AppException
from app.models.user import User
from app.schemas.common import StudentStatusType
from app.schemas.rollover import StudentFeeHistoryResponse
from app.schemas.student import (
    BulkWhatsAppConsentRequest,
    BulkWhatsAppConsentResponse,
    StudentBirthdaysResponse,
    StudentCreateRequest,
    StudentCreateResponse,
    StudentDetailResponse,
    StudentListResponse,
    StudentUpdateRequest,
    StudentUpdateResponse,
)
from app.services.rollover_service import get_student_fee_history
from app.services.student_service import (
    bulk_update_whatsapp_consent,
    create_student,
    get_student_detail,
    list_student_birthdays,
    list_students,
    update_student,
)

router = APIRouter(prefix="/students", tags=["Students"])


@router.get("", response_model=StudentListResponse, status_code=status.HTTP_200_OK)
async def get_students(
    batch_id: UUID | None = Query(default=None),
    status_filter: StudentStatusType | None = Query(default=None, alias="status"),
    search: str | None = Query(default=None, max_length=120),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("admin", "operator", "viewer")),
) -> StudentListResponse:
    """Search and filter student profiles (REQ-004, REQ-005, REQ-017, API-011)."""
    if current_user.institute_id is None:
        raise AppException(status_code=403, detail="Institute context required.", error_code="FORBIDDEN")
    return await list_students(
        db,
        institute_id=current_user.institute_id,
        batch_id=batch_id,
        status_filter=status_filter,
        search=search,
        page=page,
        page_size=page_size,
    )


@router.get("/birthdays", response_model=StudentBirthdaysResponse, status_code=status.HTTP_200_OK)
async def get_student_birthdays(
    days_ahead: int = Query(default=0, ge=0, le=30),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("admin", "operator", "viewer")),
) -> StudentBirthdaysResponse:
    """List active students with birthdays in [today_ist, today_ist + days_ahead] (REQ-004, REQ-005, API-042)."""
    if current_user.institute_id is None:
        raise AppException(status_code=403, detail="Institute context required.", error_code="FORBIDDEN")
    return await list_student_birthdays(
        db,
        institute_id=current_user.institute_id,
        days_ahead=days_ahead,
    )


@router.get("/{student_id}", response_model=StudentDetailResponse, status_code=status.HTTP_200_OK)
async def get_student(
    student_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("admin", "operator", "viewer")),
) -> StudentDetailResponse:
    """Retrieve a single student profile (REQ-004, REQ-005, REQ-017, API-012)."""
    if current_user.institute_id is None:
        raise AppException(status_code=403, detail="Institute context required.", error_code="FORBIDDEN")
    return await get_student_detail(db, student_id, institute_id=current_user.institute_id)


@router.get(
    "/{student_id}/fee-history",
    response_model=StudentFeeHistoryResponse,
    status_code=status.HTTP_200_OK,
)
async def get_fee_history_for_student(
    student_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("admin", "operator", "viewer")),
) -> StudentFeeHistoryResponse:
    """Return chronological effective-dated student_fee_history rows (REQ-004, REQ-009, API-050)."""
    if current_user.institute_id is None:
        raise AppException(status_code=403, detail="Institute context required.", error_code="FORBIDDEN")
    return await get_student_fee_history(db, student_id, institute_id=current_user.institute_id)


@router.post("", response_model=StudentCreateResponse, status_code=status.HTTP_201_CREATED)
async def post_student(
    payload: StudentCreateRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("admin", "operator")),
) -> StudentCreateResponse:
    """Enroll a new student with normalized WhatsApp and duplicate check (REQ-004, REQ-015, API-013)."""
    return await create_student(db, payload, current_user)


@router.post(
    "/whatsapp-consent/bulk",
    response_model=BulkWhatsAppConsentResponse,
    status_code=status.HTTP_200_OK,
)
async def post_bulk_whatsapp_consent(
    payload: BulkWhatsAppConsentRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("admin")),
) -> BulkWhatsAppConsentResponse:
    """Bulk opt-in WhatsApp consent for active students in a batch (REQ-004, REQ-015, REQ-030, API-077)."""
    return await bulk_update_whatsapp_consent(db, payload=payload, actor=current_user)


@router.patch("/{student_id}", response_model=StudentUpdateResponse, status_code=status.HTTP_200_OK)
async def patch_student(
    student_id: UUID,
    payload: StudentUpdateRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("admin", "operator")),
) -> StudentUpdateResponse:
    """Update or deactivate/reactivate a student profile (REQ-004, REQ-005, REQ-015, API-014)."""
    return await update_student(db, student_id, payload, current_user)

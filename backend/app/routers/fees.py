"""Monthly fee ledger, receipts, immutability guards, PDF download, and WhatsApp reminder routes."""

from datetime import date
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import get_current_user, require_roles
from app.core.exceptions import AppException
from app.models.user import User
from app.schemas.common import (
    FEE_MONTH_REGEX,
    LedgerStatusType,
    PaymentModeType,
    ReceiptStatusType,
)
from app.schemas.fee import (
    BulkFeeReceiptCreateRequest,
    BulkFeeReceiptResponse,
    BulkReceiptPdfRequest,
    FeeLedgerResponse,
    FeeReceiptCreateRequest,
    FeeReceiptCreateResponse,
    FeeReceiptListResponse,
    FeeReceiptVoidRequest,
    FeeReceiptVoidResponse,
    FeeReminderLinkResponse,
    PriorDuesResponse,
)
from app.schemas.v3 import HandoverSummaryResponse
from app.services.fee_service import (
    create_bulk_fee_receipts,
    create_fee_receipt,
    get_bulk_fee_receipt_pdf,
    get_fee_receipt_pdf,
    get_fee_reminder_link,
    get_monthly_fee_ledger,
    get_prior_dues,
    list_fee_receipts,
    void_fee_receipt,
)
from app.services.teacher_service import get_handover_summary

router = APIRouter(prefix="/fees", tags=["Fees & Receipts"])


@router.get("/prior-dues", response_model=PriorDuesResponse, status_code=status.HTTP_200_OK)
async def get_fees_prior_dues(
    before_month: str = Query(..., pattern=FEE_MONTH_REGEX),
    batch_id: UUID | None = Query(default=None),
    fee_head_id: UUID | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("admin", "operator", "viewer")),
) -> PriorDuesResponse:
    """Compute unpaid/partial fee balances for active students strictly prior to before_month (REQ-009, REQ-013, API-039)."""
    assert current_user.institute_id is not None
    return await get_prior_dues(
        db,
        institute_id=current_user.institute_id,
        before_month=before_month,
        batch_id=batch_id,
        fee_head_id=fee_head_id,
    )


@router.get("/ledger", response_model=FeeLedgerResponse, status_code=status.HTTP_200_OK)
async def get_ledger(
    fee_month: str = Query(..., pattern=FEE_MONTH_REGEX),
    fee_head_id: UUID | None = Query(default=None),
    academic_year: str | None = Query(default=None, pattern=r"^[0-9]{4}-[0-9]{2}$"),
    batch_id: UUID | None = Query(default=None),
    status_filter: LedgerStatusType | None = Query(default=None, alias="status"),
    search: str | None = Query(default=None, max_length=120),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("admin", "operator", "viewer", "teacher")),
) -> FeeLedgerResponse:
    """View monthly fee ledger per student (REQ-009, REQ-012, REQ-017, API-019)."""
    assert current_user.institute_id is not None
    return await get_monthly_fee_ledger(
        db,
        institute_id=current_user.institute_id,
        fee_month=fee_month,
        fee_head_id=fee_head_id,
        academic_year=academic_year,
        batch_id=batch_id,
        status_filter=status_filter,
        search=search,
        page=page,
        page_size=page_size,
        actor=current_user,
    )


@router.get("/receipts", response_model=FeeReceiptListResponse, status_code=status.HTTP_200_OK)
async def get_receipts(
    fee_month: str | None = Query(default=None, pattern=FEE_MONTH_REGEX),
    fee_head_id: UUID | None = Query(default=None),
    created_by: UUID | None = Query(default=None),
    batch_id: UUID | None = Query(default=None),
    student_id: UUID | None = Query(default=None),
    status_filter: ReceiptStatusType | None = Query(default=None, alias="status"),
    payment_mode: PaymentModeType | None = Query(default=None),
    search: str | None = Query(default=None, max_length=120),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("admin", "operator", "viewer", "teacher")),
) -> FeeReceiptListResponse:
    """List fee receipts with multi-filter search (REQ-009, REQ-010, REQ-017, API-020)."""
    assert current_user.institute_id is not None
    return await list_fee_receipts(
        db,
        institute_id=current_user.institute_id,
        fee_month=fee_month,
        fee_head_id=fee_head_id,
        created_by=created_by,
        batch_id=batch_id,
        student_id=student_id,
        status_filter=status_filter,
        payment_mode=payment_mode,
        search=search,
        page=page,
        page_size=page_size,
        actor=current_user,
    )


@router.post(
    "/receipts",
    response_model=FeeReceiptCreateResponse,
    status_code=status.HTTP_201_CREATED,
)
async def post_receipt(
    payload: FeeReceiptCreateRequest,
    response: Response,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("admin", "operator", "teacher")),
) -> FeeReceiptCreateResponse:
    """Record a full or partial fee payment atomically (REQ-009, REQ-011, REQ-015, API-021)."""
    return await create_fee_receipt(db, payload, current_user, response=response)


@router.post(
    "/receipts/bulk",
    response_model=BulkFeeReceiptResponse,
    status_code=status.HTTP_201_CREATED,
)
async def post_receipts_bulk(
    payload: BulkFeeReceiptCreateRequest,
    response: Response,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("admin", "operator", "teacher")),
) -> BulkFeeReceiptResponse:
    """Record multiple fee payments for a student in a single atomic transaction (REQ-009, REQ-015)."""
    return await create_bulk_fee_receipts(db, payload, current_user, response=response)


@router.post(
    "/receipts/{receipt_id}/void",
    response_model=FeeReceiptVoidResponse,
    status_code=status.HTTP_200_OK,
)
async def post_void_receipt(
    receipt_id: UUID,
    payload: FeeReceiptVoidRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("admin")),
) -> FeeReceiptVoidResponse:
    """Admin-only void workflow for confirmed Paid or Partial receipts (REQ-010, REQ-015, API-022)."""
    return await void_fee_receipt(db, receipt_id, payload, current_user)


@router.put("/receipts/{receipt_id}")
async def put_receipt_immutable(
    receipt_id: UUID,
    _current_user: User = Depends(get_current_user),
) -> None:
    """Explicit immutability guard rejecting silent PUT edits on confirmed receipts (REQ-010, API-023)."""
    raise AppException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail=(
            "Confirmed fee receipts are immutable; operators/viewers are forbidden "
            f"and admins must use POST /api/v1/fees/receipts/{receipt_id}/void."
        ),
        error_code="RECEIPT_IMMUTABLE",
    )


@router.patch("/receipts/{receipt_id}")
async def patch_receipt_immutable(
    receipt_id: UUID,
    _current_user: User = Depends(get_current_user),
) -> None:
    """Explicit immutability guard rejecting silent PATCH edits on confirmed receipts (REQ-010, API-024)."""
    raise AppException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail=(
            "Confirmed fee receipts are immutable; operators/viewers are forbidden "
            f"and admins must use POST /api/v1/fees/receipts/{receipt_id}/void."
        ),
        error_code="RECEIPT_IMMUTABLE",
    )


@router.delete("/receipts/{receipt_id}")
async def delete_receipt_immutable(
    receipt_id: UUID,
    _current_user: User = Depends(get_current_user),
) -> None:
    """Explicit immutability guard rejecting hard deletion of confirmed fee receipts (REQ-010, API-025)."""
    raise AppException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail=(
            "Confirmed fee receipts cannot be deleted; "
            f"admins must use POST /api/v1/fees/receipts/{receipt_id}/void."
        ),
        error_code="RECEIPT_IMMUTABLE",
    )


@router.get("/receipts/{receipt_id}/pdf", status_code=status.HTTP_200_OK)
async def download_receipt_pdf(
    receipt_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("admin", "operator", "viewer", "teacher")),
) -> Response:
    """Download fee receipt PDF with VOID watermark if voided (REQ-011, REQ-017, API-026)."""
    assert current_user.institute_id is not None
    pdf_bytes, receipt_no = await get_fee_receipt_pdf(
        db, receipt_id, institute_id=current_user.institute_id, actor=current_user
    )
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{receipt_no}.pdf"'},
    )


@router.post("/receipts/bulk-pdf", status_code=status.HTTP_200_OK)
async def post_bulk_receipt_pdf(
    payload: BulkReceiptPdfRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("admin", "operator", "viewer", "teacher")),
) -> Response:
    """Download a 1-page consolidated PDF covering multiple receipts for one student."""
    assert current_user.institute_id is not None
    pdf_bytes, student_code, _payment_date_str = await get_bulk_fee_receipt_pdf(
        db,
        receipt_ids=payload.receipt_ids,
        institute_id=current_user.institute_id,
        actor=current_user,
    )
    filename = f"consolidated_receipt_{student_code}.pdf"
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get(
    "/handover-summary",
    response_model=HandoverSummaryResponse,
    status_code=status.HTTP_200_OK,
)
async def get_fees_handover_summary(
    target_date: date | None = Query(default=None, alias="date"),
    teacher_id: UUID | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("admin", "teacher")),
) -> HandoverSummaryResponse:
    """End-of-Day Handover Summary computed on fee_receipts.created_at in IST (REQ-027, API-066)."""
    return await get_handover_summary(
        db, actor=current_user, target_date=target_date, teacher_id=teacher_id
    )


@router.get(
    "/reminder-link",
    response_model=FeeReminderLinkResponse,
    status_code=status.HTTP_200_OK,
)
async def get_reminder_link(
    student_id: UUID = Query(...),
    fee_month: str = Query(..., pattern=FEE_MONTH_REGEX),
    fee_head_id: UUID | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("admin", "operator")),
) -> FeeReminderLinkResponse:
    """Generate 1-click WhatsApp fee reminder deep link with institute UPI ID (REQ-012, REQ-017, API-027)."""
    assert current_user.institute_id is not None
    return await get_fee_reminder_link(
        db,
        institute_id=current_user.institute_id,
        student_id=student_id,
        fee_month=fee_month,
        fee_head_id=fee_head_id,
    )

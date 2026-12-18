"""Monthly fee ledger, receipts, immutability guards, PDF download, and WhatsApp reminder routes."""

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
    FeeLedgerResponse,
    FeeReceiptCreateRequest,
    FeeReceiptCreateResponse,
    FeeReceiptListResponse,
    FeeReceiptVoidRequest,
    FeeReceiptVoidResponse,
    FeeReminderLinkResponse,
    PriorDuesResponse,
)
from app.services.fee_service import (
    create_fee_receipt,
    get_fee_receipt_pdf,
    get_fee_reminder_link,
    get_monthly_fee_ledger,
    get_prior_dues,
    list_fee_receipts,
    void_fee_receipt,
)

router = APIRouter(prefix="/fees", tags=["Fees & Receipts"])


@router.get("/prior-dues", response_model=PriorDuesResponse, status_code=status.HTTP_200_OK)
async def get_fees_prior_dues(
    before_month: str = Query(..., pattern=FEE_MONTH_REGEX),
    batch_id: UUID | None = Query(default=None),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("admin", "operator", "viewer")),
) -> PriorDuesResponse:
    """Compute unpaid/partial fee balances for active students strictly prior to before_month (REQ-009, REQ-013, API-039)."""
    return await get_prior_dues(
        db,
        institute_id=current_user.institute_id,
        before_month=before_month,
        batch_id=batch_id,
    )


@router.get("/ledger", response_model=FeeLedgerResponse, status_code=status.HTTP_200_OK)
async def get_ledger(
    fee_month: str = Query(..., pattern=FEE_MONTH_REGEX),
    batch_id: UUID | None = Query(default=None),
    status_filter: LedgerStatusType | None = Query(default=None, alias="status"),
    search: str | None = Query(default=None, max_length=120),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("admin", "operator", "viewer")),
) -> FeeLedgerResponse:
    """View monthly fee ledger per student (REQ-009, REQ-012, REQ-017, API-019)."""
    return await get_monthly_fee_ledger(
        db,
        institute_id=current_user.institute_id,
        fee_month=fee_month,
        batch_id=batch_id,
        status_filter=status_filter,
        search=search,
        page=page,
        page_size=page_size,
    )


@router.get("/receipts", response_model=FeeReceiptListResponse, status_code=status.HTTP_200_OK)
async def get_receipts(
    fee_month: str | None = Query(default=None, pattern=FEE_MONTH_REGEX),
    batch_id: UUID | None = Query(default=None),
    student_id: UUID | None = Query(default=None),
    status_filter: ReceiptStatusType | None = Query(default=None, alias="status"),
    payment_mode: PaymentModeType | None = Query(default=None),
    search: str | None = Query(default=None, max_length=120),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("admin", "operator", "viewer")),
) -> FeeReceiptListResponse:
    """List fee receipts with multi-filter search (REQ-009, REQ-010, REQ-017, API-020)."""
    return await list_fee_receipts(
        db,
        institute_id=current_user.institute_id,
        fee_month=fee_month,
        batch_id=batch_id,
        student_id=student_id,
        status_filter=status_filter,
        payment_mode=payment_mode,
        search=search,
        page=page,
        page_size=page_size,
    )


@router.post(
    "/receipts",
    response_model=FeeReceiptCreateResponse,
    status_code=status.HTTP_201_CREATED,
)
async def post_receipt(
    payload: FeeReceiptCreateRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("admin", "operator")),
) -> FeeReceiptCreateResponse:
    """Record a full or partial fee payment atomically (REQ-009, REQ-011, REQ-015, API-021)."""
    return await create_fee_receipt(db, payload, current_user)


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
    current_user: User = Depends(require_roles("admin", "operator", "viewer")),
) -> Response:
    """Download fee receipt PDF with VOID watermark if voided (REQ-011, REQ-017, API-026)."""
    pdf_bytes, receipt_no = await get_fee_receipt_pdf(
        db, receipt_id, institute_id=current_user.institute_id
    )
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{receipt_no}.pdf"'},
    )


@router.get(
    "/reminder-link",
    response_model=FeeReminderLinkResponse,
    status_code=status.HTTP_200_OK,
)
async def get_reminder_link(
    student_id: UUID = Query(...),
    fee_month: str = Query(..., pattern=FEE_MONTH_REGEX),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("admin", "operator")),
) -> FeeReminderLinkResponse:
    """Generate 1-click WhatsApp fee reminder deep link with institute UPI ID (REQ-012, REQ-017, API-027)."""
    return await get_fee_reminder_link(
        db,
        institute_id=current_user.institute_id,
        student_id=student_id,
        fee_month=fee_month,
    )

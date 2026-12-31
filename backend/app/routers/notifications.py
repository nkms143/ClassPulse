"""MSG91 WhatsApp notification & webhook routes (API-075, API-076, API-079, REQ-030)."""

import hmac
import json
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import get_db
from app.core.dependencies import require_roles
from app.core.exceptions import AppException
from app.models.user import User
from app.schemas.notification import (
    Msg91WebhookResponse,
    NotificationLogListResponse,
    NotificationStatusType,
    NotificationTemplateType,
    WhatsAppAbsentBatchSendRequest,
    WhatsAppAbsentBatchSendResponse,
    WhatsAppAbsentSendRequest,
    WhatsAppAbsentSendResponse,
    WhatsAppExamSummaryResponse,
    WhatsAppFeeReceiptSendRequest,
    WhatsAppFeeReceiptSendResponse,
    WhatsAppMarksBatchSendRequest,
    WhatsAppMarksBatchSendResponse,
    WhatsAppMarksSendRequest,
    WhatsAppMarksSendResponse,
)
from app.services.notification_service import (
    get_exam_whatsapp_summary,
    handle_msg91_webhook,
    list_whatsapp_notifications,
    send_absent_whatsapp,
    send_absent_whatsapp_batch,
    send_fee_receipt_whatsapp,
    send_marks_whatsapp,
    send_marks_whatsapp_batch,
)

router = APIRouter(tags=["Notifications"])

MSG91_WEBHOOK_MAX_BODY_BYTES = 64 * 1024


def verify_msg91_webhook_secret(
    x_msg91_webhook_secret: str | None = Header(default=None, alias="X-MSG91-Webhook-Secret"),
) -> str:
    """Authenticate MSG91 webhook header before parsing body or opening a DB session (API-079)."""
    configured_secret = (get_settings().MSG91_WEBHOOK_SECRET or "").strip()
    if not configured_secret:
        raise AppException(
            status_code=503,
            error_code="WEBHOOK_SECRET_NOT_CONFIGURED",
            detail="MSG91 webhook secret is not configured.",
        )

    provided_secret = (x_msg91_webhook_secret or "").strip()
    if not provided_secret or not hmac.compare_digest(provided_secret, configured_secret):
        raise AppException(
            status_code=401,
            error_code="UNAUTHORIZED",
            detail="Invalid webhook signature.",
        )
    return provided_secret


@router.post(
    "/notifications/whatsapp/absent",
    response_model=WhatsAppAbsentSendResponse,
    status_code=status.HTTP_201_CREATED,
)
async def post_whatsapp_absent(
    payload: WhatsAppAbsentSendRequest,
    response: Response,
    current_user: User = Depends(require_roles("admin")),
) -> WhatsAppAbsentSendResponse:
    """Send 1 text-only approved absent_inform MSG91 WhatsApp message for today_ist() (REQ-030, API-071)."""
    result, http_status = await send_absent_whatsapp(
        current_user=current_user,
        payload=payload,
    )
    response.status_code = http_status
    return result


@router.post(
    "/notifications/whatsapp/absent/batch",
    response_model=WhatsAppAbsentBatchSendResponse,
    status_code=status.HTTP_200_OK,
)
async def post_whatsapp_absent_batch(
    payload: WhatsAppAbsentBatchSendRequest,
    current_user: User = Depends(require_roles("admin")),
) -> WhatsAppAbsentBatchSendResponse:
    """Send automated absent_inform WhatsApp messages for today_ist() in slices of 50 (REQ-030, API-072)."""
    return await send_absent_whatsapp_batch(
        current_user=current_user,
        payload=payload,
    )


@router.post(
    "/notifications/whatsapp/marks",
    response_model=WhatsAppMarksSendResponse,
    status_code=status.HTTP_201_CREATED,
)
async def post_whatsapp_marks(
    payload: WhatsAppMarksSendRequest,
    response: Response,
    current_user: User = Depends(require_roles("admin")),
) -> WhatsAppMarksSendResponse:
    """Send 1 text-only approved marks_secured MSG91 WhatsApp message (REQ-030, API-073)."""
    result, http_status = await send_marks_whatsapp(
        current_user=current_user,
        payload=payload,
    )
    response.status_code = http_status
    return result


@router.post(
    "/notifications/whatsapp/marks/batch",
    response_model=WhatsAppMarksBatchSendResponse,
    status_code=status.HTTP_200_OK,
)
async def post_whatsapp_marks_batch(
    payload: WhatsAppMarksBatchSendRequest,
    current_user: User = Depends(require_roles("admin")),
) -> WhatsAppMarksBatchSendResponse:
    """Send automated marks_secured WhatsApp messages for a Completed exam in slices of 50 (REQ-030, API-074)."""
    return await send_marks_whatsapp_batch(
        current_user=current_user,
        payload=payload,
    )


@router.get(
    "/notifications/whatsapp/exams/{exam_id}/summary",
    response_model=WhatsAppExamSummaryResponse,
    status_code=status.HTTP_200_OK,
)
async def get_whatsapp_exam_summary(
    exam_id: UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("admin")),
) -> WhatsAppExamSummaryResponse:
    """Return exam completion status and WhatsApp marks_secured send summary (REQ-030, API-078)."""
    return await get_exam_whatsapp_summary(
        db,
        current_user=current_user,
        exam_id=exam_id,
    )


@router.post(
    "/notifications/whatsapp/fee-receipt",
    response_model=WhatsAppFeeReceiptSendResponse,
    status_code=status.HTTP_201_CREATED,
)
async def post_whatsapp_fee_receipt(
    payload: WhatsAppFeeReceiptSendRequest,
    response: Response,
    current_user: User = Depends(require_roles("admin", "operator")),
) -> WhatsAppFeeReceiptSendResponse:
    """Send 1 text-only 7-variable MSG91 fee_receipt WhatsApp message (REQ-011, REQ-012, REQ-030, API-075)."""
    result, http_status = await send_fee_receipt_whatsapp(
        current_user=current_user,
        payload=payload,
    )
    response.status_code = http_status
    return result


@router.get(
    "/notifications/whatsapp",
    response_model=NotificationLogListResponse,
    status_code=status.HTTP_200_OK,
)
async def get_whatsapp_notifications(
    student_id: UUID | None = Query(default=None),
    template_type: NotificationTemplateType | None = Query(default=None),
    exam_id: UUID | None = Query(default=None),
    attendance_id: UUID | None = Query(default=None),
    receipt_id: UUID | None = Query(default=None),
    payment_group_key: str | None = Query(default=None, max_length=100),
    status_filter: NotificationStatusType | None = Query(default=None, alias="status"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("admin", "operator")),
) -> NotificationLogListResponse:
    """List paginated MSG91 WhatsApp notification_logs (REQ-012, REQ-030, API-076)."""
    return await list_whatsapp_notifications(
        db,
        current_user=current_user,
        student_id=student_id,
        template_type=template_type,
        exam_id=exam_id,
        attendance_id=attendance_id,
        receipt_id=receipt_id,
        payment_group_key=payment_group_key,
        status=status_filter,
        page=page,
        page_size=page_size,
    )


@router.post(
    "/webhooks/msg91/whatsapp",
    response_model=Msg91WebhookResponse,
    status_code=status.HTTP_200_OK,
    dependencies=[Depends(verify_msg91_webhook_secret)],
)
async def post_msg91_whatsapp_webhook(
    request: Request,
    x_msg91_webhook_secret: str | None = Header(default=None, alias="X-MSG91-Webhook-Secret"),
    db: AsyncSession = Depends(get_db),
) -> Msg91WebhookResponse:
    """Process MSG91 delivery status & opt-out webhook (REQ-030, API-079)."""
    raw_content_length = request.headers.get("content-length")
    if raw_content_length is not None:
        try:
            declared_length = int(raw_content_length.strip())
        except ValueError:
            declared_length = None
        if declared_length is not None and declared_length > MSG91_WEBHOOK_MAX_BODY_BYTES:
            raise AppException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                error_code="PAYLOAD_TOO_LARGE",
                detail="Webhook payload exceeds maximum allowed size.",
            )

    body = bytearray()
    async for chunk in request.stream():
        if not chunk:
            continue
        if len(body) + len(chunk) > MSG91_WEBHOOK_MAX_BODY_BYTES:
            raise AppException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                error_code="PAYLOAD_TOO_LARGE",
                detail="Webhook payload exceeds maximum allowed size.",
            )
        body.extend(chunk)

    try:
        payload = json.loads(bytes(body))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise AppException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            error_code="VALIDATION_ERROR",
            detail="Invalid JSON webhook payload.",
        ) from exc

    if not isinstance(payload, dict):
        raise AppException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            error_code="VALIDATION_ERROR",
            detail="Webhook payload must be a JSON object.",
        )

    return await handle_msg91_webhook(
        db,
        webhook_secret_header=x_msg91_webhook_secret,
        payload=payload,
    )

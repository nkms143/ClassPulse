"""MSG91 WhatsApp notification & webhook routes (API-075, API-076, API-079, REQ-030)."""

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Query, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import require_roles
from app.models.user import User
from app.schemas.notification import (
    Msg91WebhookResponse,
    NotificationLogListResponse,
    NotificationStatusType,
    NotificationTemplateType,
    WhatsAppFeeReceiptSendRequest,
    WhatsAppFeeReceiptSendResponse,
)
from app.services.notification_service import (
    handle_msg91_webhook,
    list_whatsapp_notifications,
    send_fee_receipt_whatsapp,
)

router = APIRouter(tags=["Notifications"])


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
)
async def post_msg91_whatsapp_webhook(
    payload: dict[str, Any],
    x_msg91_webhook_secret: str | None = Header(default=None, alias="X-MSG91-Webhook-Secret"),
    db: AsyncSession = Depends(get_db),
) -> Msg91WebhookResponse:
    """Process MSG91 delivery status & opt-out webhook (REQ-030, API-079)."""
    return await handle_msg91_webhook(
        db,
        webhook_secret_header=x_msg91_webhook_secret,
        payload=payload,
    )

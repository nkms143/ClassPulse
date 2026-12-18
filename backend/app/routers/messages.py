"""Student/parent WhatsApp messaging recipient directory & sent-log routes (API-043, REQ-004, REQ-012)."""

from uuid import UUID

from fastapi import APIRouter, Depends, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.dependencies import require_roles
from app.models.user import User
from app.schemas.student import (
    MessageLogSentRequest,
    MessageLogSentResponse,
    MessageRecipientsResponse,
)
from app.services.student_service import list_message_recipients, log_message_sent

router = APIRouter(prefix="/messages", tags=["Messages"])


@router.get(
    "/recipients",
    response_model=MessageRecipientsResponse,
    status_code=status.HTTP_200_OK,
)
async def get_message_recipients(
    batch_id: UUID | None = Query(default=None),
    message_type: str | None = Query(default=None, max_length=30),
    context_key: str | None = Query(default=None, max_length=64),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("admin", "operator", "viewer")),
) -> MessageRecipientsResponse:
    """List institute-scoped student/parent WhatsApp messaging recipients (REQ-004, REQ-012, API-043)."""
    return await list_message_recipients(
        db,
        institute_id=current_user.institute_id,
        batch_id=batch_id,
        message_type=message_type,
        context_key=context_key,
    )


@router.post(
    "/log-sent",
    response_model=MessageLogSentResponse,
    status_code=status.HTTP_200_OK,
)
async def post_message_log_sent(
    payload: MessageLogSentRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("admin", "operator")),
) -> MessageLogSentResponse:
    """Record or refresh message_logs.sent_at for a student, message_type, and context_key (REQ-004, REQ-012)."""
    return await log_message_sent(db, payload, current_user)

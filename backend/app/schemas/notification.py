"""MSG91 WhatsApp notification schemas (API-075, API-076, API-079)."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, model_validator

from app.schemas.common import NON_WHITESPACE_REGEX

NotificationTemplateType = Literal["absent_inform", "marks_secured", "fee_receipt"]
NotificationStatusType = Literal["queued", "sent", "delivered", "read", "failed"]


class WhatsAppFeeReceiptSendRequest(BaseModel):
    """POST /api/v1/notifications/whatsapp/fee-receipt payload (API-075)."""

    receipt_id: UUID | None = None
    payment_group_key: str | None = Field(default=None, min_length=1, max_length=100)
    idempotency_key: str = Field(min_length=1, max_length=128, pattern=NON_WHITESPACE_REGEX)

    @model_validator(mode="after")
    def validate_xor_target(self) -> "WhatsAppFeeReceiptSendRequest":
        has_receipt = self.receipt_id is not None
        has_group = self.payment_group_key is not None and len(self.payment_group_key.strip()) > 0
        if has_receipt == has_group:
            raise ValueError(
                "Provide exactly one of receipt_id or payment_group_key (not both and not neither)."
            )
        if self.payment_group_key is not None:
            self.payment_group_key = self.payment_group_key.strip()
        self.idempotency_key = self.idempotency_key.strip()
        return self


class WhatsAppFeeReceiptSendResponse(BaseModel):
    """POST /api/v1/notifications/whatsapp/fee-receipt response (API-075)."""

    notification_id: UUID
    receipt_id: UUID | None = None
    payment_group_key: str | None = None
    excluded_voided_count: int
    status: Literal["sent", "failed"]
    provider_message_id: str | None = None
    recipient_last4: str
    error_code: str | None = None


class NotificationLogListItem(BaseModel):
    """Row in GET /api/v1/notifications/whatsapp (API-076)."""

    id: UUID
    student_id: UUID
    attendance_id: UUID | None = None
    exam_id: UUID | None = None
    receipt_id: UUID | None = None
    payment_group_key: str | None = None
    template_type: NotificationTemplateType
    template_name: str
    context_key: str
    version: int
    recipient_last4: str
    status: NotificationStatusType
    error_code: str | None = None
    error_message: str | None = None
    queued_at: datetime
    sent_at: datetime | None = None
    delivered_at: datetime | None = None
    read_at: datetime | None = None
    failed_at: datetime | None = None
    created_at: datetime


class NotificationLogListResponse(BaseModel):
    """GET /api/v1/notifications/whatsapp paginated response (API-076)."""

    items: list[NotificationLogListItem]
    total: int
    page: int
    page_size: int


class Msg91WebhookResponse(BaseModel):
    """POST /api/v1/webhooks/msg91/whatsapp response (API-079)."""

    status: Literal["ok", "ignored"]


class WhatsAppAbsentSendRequest(BaseModel):
    """POST /api/v1/notifications/whatsapp/absent payload (API-071)."""

    attendance_id: UUID
    idempotency_key: str = Field(min_length=1, max_length=128, pattern=NON_WHITESPACE_REGEX)
    confirm_resend_manual: bool = False

    @model_validator(mode="after")
    def strip_key(self) -> "WhatsAppAbsentSendRequest":
        self.idempotency_key = self.idempotency_key.strip()
        return self


class WhatsAppAbsentSendResponse(BaseModel):
    """POST /api/v1/notifications/whatsapp/absent response (API-071)."""

    notification_id: UUID
    attendance_id: UUID
    student_id: UUID
    status: Literal["sent", "failed"]
    provider_message_id: str | None = None
    recipient_last4: str
    error_code: str | None = None


class WhatsAppAbsentBatchSendRequest(BaseModel):
    """POST /api/v1/notifications/whatsapp/absent/batch payload (API-072)."""

    batch_id: UUID
    idempotency_key: str = Field(min_length=1, max_length=80, pattern=NON_WHITESPACE_REGEX)
    student_ids: list[UUID] | None = None
    confirm_resend_manual: bool = False

    @model_validator(mode="after")
    def strip_key(self) -> "WhatsAppAbsentBatchSendRequest":
        self.idempotency_key = self.idempotency_key.strip()
        return self


class WhatsAppAbsentBatchResultItem(BaseModel):
    """Per-student outcome item in POST /api/v1/notifications/whatsapp/absent/batch (API-072)."""

    student_id: UUID
    student_code: str
    status: Literal["sent", "skipped", "failed"]
    reason: str | None = None
    notification_id: UUID | None = None


class WhatsAppAbsentBatchSendResponse(BaseModel):
    """POST /api/v1/notifications/whatsapp/absent/batch response (API-072)."""

    total_eligible: int
    sent_count: int
    skipped_count: int
    failed_count: int
    remaining_count: int
    circuit_breaker_tripped: bool
    results: list[WhatsAppAbsentBatchResultItem]


class WhatsAppMarksSendRequest(BaseModel):
    """POST /api/v1/notifications/whatsapp/marks payload (API-073)."""

    exam_id: UUID
    student_id: UUID
    idempotency_key: str = Field(min_length=1, max_length=128, pattern=NON_WHITESPACE_REGEX)
    include_attendance_absent: bool = False
    confirm_resend_manual: bool = False

    @model_validator(mode="after")
    def strip_key(self) -> "WhatsAppMarksSendRequest":
        self.idempotency_key = self.idempotency_key.strip()
        return self


class WhatsAppMarksSendResponse(BaseModel):
    """POST /api/v1/notifications/whatsapp/marks response (API-073)."""

    notification_id: UUID
    exam_id: UUID
    student_id: UUID
    version: int
    status: Literal["sent", "failed"]
    provider_message_id: str | None = None
    recipient_last4: str
    error_code: str | None = None


class WhatsAppMarksBatchSendRequest(BaseModel):
    """POST /api/v1/notifications/whatsapp/marks/batch payload (API-074)."""

    exam_id: UUID
    idempotency_key: str = Field(min_length=1, max_length=80, pattern=NON_WHITESPACE_REGEX)
    student_ids: list[UUID] | None = None
    include_attendance_absent: bool = False
    confirm_resend_manual: bool = False
    retry_failed_only: bool = False

    @model_validator(mode="after")
    def strip_key(self) -> "WhatsAppMarksBatchSendRequest":
        self.idempotency_key = self.idempotency_key.strip()
        return self


class WhatsAppMarksBatchResultItem(BaseModel):
    """Per-student outcome item in POST /api/v1/notifications/whatsapp/marks/batch (API-074)."""

    student_id: UUID
    student_code: str
    status: Literal["sent", "skipped", "failed"]
    reason: str | None = None
    notification_id: UUID | None = None


class WhatsAppMarksBatchSendResponse(BaseModel):
    """POST /api/v1/notifications/whatsapp/marks/batch response (API-074)."""

    total_eligible: int
    sent_count: int
    skipped_count: int
    failed_count: int
    remaining_count: int
    circuit_breaker_tripped: bool
    results: list[WhatsAppMarksBatchResultItem]


class ExamNotificationByStatus(BaseModel):
    """Per-status latest notification counts for an exam (API-078)."""

    queued: int = 0
    sent: int = 0
    delivered: int = 0
    read: int = 0
    failed: int = 0


class WhatsAppExamSummaryResponse(BaseModel):
    """GET /api/v1/notifications/whatsapp/exams/{exam_id}/summary response (API-078)."""

    exam_id: UUID
    is_completed: bool
    pending_score_count: int
    total_students: int
    sent_count: int
    failed_count: int
    skipped_count: int
    last_sent_at: datetime | None = None
    by_status: ExamNotificationByStatus

"""Notification dispatch, listing, and MSG91 webhook services (API-075, API-076, API-079)."""

from __future__ import annotations

import asyncio
import hmac
import logging
import re
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import get_session_factory
from app.core.exceptions import AppException
from app.core.utils import IST, today_ist
from app.models.attendance import Attendance
from app.models.audit_log import AuditLog
from app.models.batch import Batch
from app.models.exam import Exam
from app.models.exam_score import ExamScore
from app.models.fee_head import FeeHead
from app.models.fee_receipt import FeeReceipt
from app.models.institute import Institute
from app.models.notification_log import NotificationLog
from app.models.student import Student
from app.models.user import User
from app.schemas.notification import (
    ExamNotificationByStatus,
    Msg91WebhookResponse,
    NotificationLogListItem,
    NotificationLogListResponse,
    WhatsAppAbsentBatchResultItem,
    WhatsAppAbsentBatchSendRequest,
    WhatsAppAbsentBatchSendResponse,
    WhatsAppAbsentSendRequest,
    WhatsAppAbsentSendResponse,
    WhatsAppExamSummaryResponse,
    WhatsAppFeeReceiptSendRequest,
    WhatsAppFeeReceiptSendResponse,
    WhatsAppMarksBatchResultItem,
    WhatsAppMarksBatchSendRequest,
    WhatsAppMarksBatchSendResponse,
    WhatsAppMarksSendRequest,
    WhatsAppMarksSendResponse,
)
from app.services.whatsapp_service import (
    Msg91SendResult,
    format_source_result_text,
    get_msg91_client,
    is_whatsapp_automation_allowed,
    normalize_recipient_e164_digits,
    render_absent_inform_variables,
    render_fee_receipt_variables,
    render_marks_secured_variables,
    scrub_phone_numbers,
)

logger = logging.getLogger(__name__)

STALE_QUEUED_THRESHOLD = timedelta(minutes=10)
BATCH_MAX_SENDABLE = 50
BATCH_CONCURRENCY = 5
BATCH_CIRCUIT_BREAKER_THRESHOLD = 5

_STATUS_RANK: dict[str, int] = {
    "queued": 0,
    "sent": 1,
    "delivered": 2,
    "read": 3,
}

_STATUS_ALIASES: dict[str, str] = {
    "queued": "queued",
    "submitted": "sent",
    "sent": "sent",
    "delivered": "delivered",
    "read": "read",
    "seen": "read",
    "failed": "failed",
    "undelivered": "failed",
    "error": "failed",
    "rejected": "failed",
}

_EXPLICIT_OPTOUT_EVENTS: frozenset[str] = frozenset(
    {
        "opt_out",
        "optout",
        "opted_out",
        "user_opted_out",
        "provider_optout",
        "whatsapp_opt_out",
    }
)

_BLANK_FAILURE_VALUES: frozenset[str] = frozenset({"", "undefined", "null", "none", "-"})

_NON_DIGIT_RE = re.compile(r"\D+")

SessionFactory = Callable[[], AbstractAsyncContextManager[AsyncSession]]


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _format_month_label(fee_month: str) -> str:
    try:
        year_str, month_str = fee_month.split("-")
        dt = datetime(int(year_str), int(month_str), 1)
        return dt.strftime("%b %Y")
    except Exception:
        return fee_month


def _parse_provider_timestamp(raw_ts: Any, fallback: datetime) -> datetime:
    if raw_ts is None:
        return fallback
    if isinstance(raw_ts, (int, float)):
        ts_val = float(raw_ts)
        if ts_val > 1e12:
            ts_val /= 1000.0
        try:
            return datetime.fromtimestamp(ts_val, tz=timezone.utc)
        except (OSError, OverflowError, ValueError):
            return fallback
    if isinstance(raw_ts, str):
        text = raw_ts.strip()
        if not text:
            return fallback
        if text.isdigit():
            return _parse_provider_timestamp(int(text), fallback)
        try:
            iso = text.replace("Z", "+00:00")
            parsed = datetime.fromisoformat(iso)
            if parsed.tzinfo is None:
                return parsed.replace(tzinfo=timezone.utc)
            return parsed.astimezone(timezone.utc)
        except ValueError:
            return fallback
    return fallback


def _normalize_failure_reason(raw_reason: Any, raw_code: Any) -> tuple[str, str]:
    code_text = str(raw_code).strip() if raw_code is not None else ""
    reason_text = str(raw_reason).strip() if raw_reason is not None else ""

    if code_text.lower() in _BLANK_FAILURE_VALUES:
        code_text = ""
    if reason_text.lower() in _BLANK_FAILURE_VALUES:
        reason_text = ""

    if not code_text and not reason_text:
        return "UNKNOWN_PROVIDER_FAILURE", "UNKNOWN_PROVIDER_FAILURE"

    scrubbed_code = scrub_phone_numbers(code_text) if code_text else None
    scrubbed_reason = scrub_phone_numbers(reason_text) if reason_text else None

    if not scrubbed_code:
        reason_lower = (scrubbed_reason or "").lower()
        if "does not exist" in reason_lower and "template" in reason_lower:
            scrubbed_code = "TEMPLATE_NOT_FOUND"
        else:
            match = re.search(
                r"\b(131021|131026|131048|131049|131056|131009|132000|132001|80007|131042|190|368)\b",
                scrubbed_reason or "",
            )
            scrubbed_code = f"WA_{match.group(1)}" if match else "PROVIDER_FAILURE"

    return scrubbed_code[:64], (scrubbed_reason or scrubbed_code)[:500]


def _is_stale_queued(notif: NotificationLog, now: datetime) -> bool:
    if notif.status != "queued":
        return False
    queued_at = notif.queued_at
    if queued_at.tzinfo is None:
        queued_at = queued_at.replace(tzinfo=timezone.utc)
    return (now - queued_at) > STALE_QUEUED_THRESHOLD


def _mark_stale_queued_failed(notif: NotificationLog, now: datetime) -> None:
    notif.status = "failed"
    notif.error_code = "STALE_QUEUED"
    notif.error_message = "Previous queued send exceeded 10 minutes without completion."
    notif.failed_at = now
    notif.updated_at = now


def _build_send_response(
    notif: NotificationLog,
    excluded_voided_count: int = 0,
) -> WhatsAppFeeReceiptSendResponse:
    if notif.status == "queued":
        raise AppException(
            status_code=409,
            error_code="NOTIFICATION_IN_PROGRESS",
            detail="A notification with this idempotency_key is still queued and in progress.",
        )
    resp_status = "failed" if notif.status == "failed" else "sent"
    return WhatsAppFeeReceiptSendResponse(
        notification_id=notif.id,
        receipt_id=notif.receipt_id,
        payment_group_key=notif.payment_group_key,
        excluded_voided_count=excluded_voided_count,
        status=resp_status,
        provider_message_id=notif.provider_message_id,
        recipient_last4=notif.recipient_last4,
        error_code=notif.error_code,
    )


async def send_fee_receipt_whatsapp(
    *,
    current_user: User,
    payload: WhatsAppFeeReceiptSendRequest,
    session_factory: SessionFactory | None = None,
) -> tuple[WhatsAppFeeReceiptSendResponse, int]:
    """Send 1 text-only approved 7-variable MSG91 fee_receipt notification (API-075, REQ-030).

    Uses a FRESH AsyncSession for TX 1 (closed before HTTP) and a FRESH AsyncSession for TX 2
    so ZERO database connections or locks are held during the outbound MSG91 HTTP call (EDGE-053).
    """
    settings = get_settings()
    institute_id = current_user.institute_id
    if institute_id is None:
        raise AppException(status_code=403, detail="Institute context required.", error_code="FORBIDDEN")

    if not is_whatsapp_automation_allowed(institute_id, settings):
        raise AppException(
            status_code=403,
            error_code="WHATSAPP_AUTOMATION_DISABLED",
            detail="WhatsApp automation is disabled for this institute.",
        )

    sf = session_factory or get_session_factory()
    context_key = (
        f"rcpt:{payload.receipt_id}"
        if payload.receipt_id is not None
        else f"bulk:{payload.payment_group_key}"
    )

    # --- TX 1: Validate, clear stale queued rows, insert new queued row, commit & close ---
    now_tx1 = _now_utc()
    notif_id: UUID
    recipient_last4: str
    excluded_voided_count = 0
    template_name = (settings.MSG91_TEMPLATE_FEE_RECEIPT or "fee_receipt").strip()
    parent_name: str
    student_name: str
    total_paid: Decimal
    payment_date: Any
    covered_items: list[str]
    receipt_nos: list[str]
    institute_name: str
    parent_whatsapp: str

    async with sf() as db1:
        idem_res = await db1.execute(
            select(NotificationLog).where(
                NotificationLog.institute_id == institute_id,
                NotificationLog.idempotency_key == payload.idempotency_key,
            )
        )
        existing_idem = idem_res.scalar_one_or_none()
        if existing_idem is not None:
            if existing_idem.context_key != context_key:
                raise AppException(
                    status_code=409,
                    error_code="IDEMPOTENCY_CONFLICT",
                    detail="idempotency_key was already used for a different notification target.",
                )
            if _is_stale_queued(existing_idem, now_tx1):
                _mark_stale_queued_failed(existing_idem, now_tx1)
                await db1.commit()
                return _build_send_response(existing_idem, excluded_voided_count=0), 200
            return _build_send_response(existing_idem, excluded_voided_count=0), 200

        if payload.receipt_id is not None:
            r_res = await db1.execute(
                select(FeeReceipt).where(
                    FeeReceipt.id == payload.receipt_id,
                    FeeReceipt.institute_id == institute_id,
                )
            )
            receipt = r_res.scalar_one_or_none()
            if receipt is None:
                raise AppException(status_code=404, error_code="RECEIPT_NOT_FOUND", detail="Fee receipt not found.")
            if receipt.payment_group_key is not None:
                raise AppException(
                    status_code=409,
                    error_code="USE_PAYMENT_GROUP_KEY",
                    detail="This receipt belongs to a bulk payment. Pass payment_group_key instead of receipt_id.",
                )
            all_receipts = [receipt]
            target_receipt_id: UUID | None = receipt.id
            target_group_key: str | None = None
        else:
            g_res = await db1.execute(
                select(FeeReceipt)
                .where(
                    FeeReceipt.institute_id == institute_id,
                    FeeReceipt.payment_group_key == payload.payment_group_key,
                )
                .order_by(FeeReceipt.fee_month.asc(), FeeReceipt.receipt_no.asc())
            )
            all_receipts = list(g_res.scalars().all())
            if not all_receipts:
                raise AppException(status_code=404, error_code="PAYMENT_GROUP_NOT_FOUND", detail="Payment group not found.")
            target_receipt_id = None
            target_group_key = payload.payment_group_key

        voided_receipts = [r for r in all_receipts if r.status == "Voided"]
        active_receipts = [r for r in all_receipts if r.status != "Voided"]
        excluded_voided_count = len(voided_receipts)

        if not active_receipts:
            raise AppException(
                status_code=400,
                error_code="ALL_RECEIPTS_VOIDED",
                detail="All matching receipts are Voided; no WhatsApp receipt can be sent.",
            )

        if current_user.role == "operator":
            window_days = settings.WHATSAPP_OPERATOR_RECEIPT_WINDOW_DAYS
            cutoff_date = today_ist() - timedelta(days=window_days)
            min_created_at = min(r.created_at for r in active_receipts)
            if min_created_at.tzinfo is None:
                min_created_at = min_created_at.replace(tzinfo=timezone.utc)
            min_ist_date = min_created_at.astimezone(IST).date()
            if min_ist_date < cutoff_date:
                raise AppException(
                    status_code=403,
                    error_code="OPERATOR_RECEIPT_WINDOW_EXCEEDED",
                    detail="Operators can only send WhatsApp receipts within the configured day window.",
                )

        student_id = active_receipts[0].student_id
        student_res = await db1.execute(
            select(Student).where(Student.id == student_id, Student.institute_id == institute_id)
        )
        student = student_res.scalar_one_or_none()
        if student is None:
            raise AppException(status_code=404, error_code="STUDENT_NOT_FOUND", detail="Student not found.")
        if student.status != "Active":
            raise AppException(
                status_code=400,
                error_code="STUDENT_INACTIVE",
                detail="Cannot send WhatsApp receipt for an inactive student.",
            )
        if not student.whatsapp_opt_in:
            raise AppException(
                status_code=422,
                error_code="WHATSAPP_OPT_IN_REQUIRED",
                detail="Parent WhatsApp opt-in consent is required before sending automated receipts.",
            )

        # Active dedupe check — auto-expire any stale 'queued' row (> 10 minutes) so retry can proceed
        active_res = await db1.execute(
            select(NotificationLog).where(
                NotificationLog.institute_id == institute_id,
                NotificationLog.student_id == student.id,
                NotificationLog.template_type == "fee_receipt",
                NotificationLog.context_key == context_key,
                NotificationLog.status.in_(("queued", "sent", "delivered", "read")),
            )
        )
        active_row = active_res.scalar_one_or_none()
        if active_row is not None:
            if _is_stale_queued(active_row, now_tx1):
                _mark_stale_queued_failed(active_row, now_tx1)
                await db1.flush()
            else:
                raise AppException(
                    status_code=409,
                    error_code="NOTIFICATION_ALREADY_SENT",
                    detail="An active or sent WhatsApp receipt already exists for this payment.",
                )

        attempt_res = await db1.execute(
            select(func.coalesce(func.max(NotificationLog.attempt_no), 0)).where(
                NotificationLog.institute_id == institute_id,
                NotificationLog.student_id == student.id,
                NotificationLog.template_type == "fee_receipt",
                NotificationLog.context_key == context_key,
            )
        )
        next_attempt_no = (attempt_res.scalar_one() or 0) + 1

        inst_res = await db1.execute(select(Institute).where(Institute.id == institute_id))
        institute = inst_res.scalar_one_or_none()
        institute_name = institute.institute_name if institute is not None else "ClassPulse"

        head_ids = list({r.fee_head_id for r in active_receipts})
        heads_res = await db1.execute(select(FeeHead).where(FeeHead.id.in_(head_ids)))
        head_map = {h.id: h.head_name for h in heads_res.scalars().all()}

        recipient_last4 = student.parent_whatsapp[-4:]
        parent_name = student.parent_name
        student_name = student.full_name
        parent_whatsapp = student.parent_whatsapp
        total_paid = sum((r.amount_paid for r in active_receipts), Decimal("0.00"))
        receipt_nos = [r.receipt_no for r in active_receipts]
        covered_items = [
            f"{head_map.get(r.fee_head_id, 'Fee')} ({_format_month_label(r.fee_month)})"
            for r in active_receipts
        ]
        payment_date = max(r.payment_date for r in active_receipts)

        notif = NotificationLog(
            institute_id=institute_id,
            student_id=student.id,
            receipt_id=target_receipt_id,
            payment_group_key=target_group_key,
            receipt_ids_json=[str(r.id) for r in active_receipts],
            channel="whatsapp",
            provider="msg91",
            template_type="fee_receipt",
            template_name=template_name,
            context_key=context_key,
            version=1,
            idempotency_key=payload.idempotency_key,
            recipient_last4=recipient_last4,
            status="queued",
            attempt_no=next_attempt_no,
            queued_at=now_tx1,
            created_by=current_user.id,
            created_at=now_tx1,
            updated_at=now_tx1,
        )
        db1.add(notif)
        try:
            await db1.commit()
            await db1.refresh(notif)
            notif_id = notif.id
        except IntegrityError as exc:
            await db1.rollback()
            err_text = str(exc.orig or exc)
            if "uq_notification_logs_inst_idem" in err_text:
                replay_res = await db1.execute(
                    select(NotificationLog).where(
                        NotificationLog.institute_id == institute_id,
                        NotificationLog.idempotency_key == payload.idempotency_key,
                    )
                )
                replay_row = replay_res.scalar_one_or_none()
                if replay_row is not None and replay_row.context_key == context_key:
                    return _build_send_response(replay_row, excluded_voided_count=0), 200
                raise AppException(
                    status_code=409,
                    error_code="IDEMPOTENCY_CONFLICT",
                    detail="idempotency_key was already used for a different notification target.",
                ) from exc
            raise AppException(
                status_code=409,
                error_code="NOTIFICATION_ALREADY_SENT",
                detail="An active or sent WhatsApp receipt already exists for this payment.",
            ) from exc

    # --- Step 2: Render & send HTTP call with NO DB session/connection open ---
    variables = render_fee_receipt_variables(
        parent_name=parent_name,
        total_paid=total_paid,
        student_name=student_name,
        payment_date=payment_date,
        covered_items=covered_items,
        receipt_nos=receipt_nos,
        institute_name=institute_name,
    )

    client = get_msg91_client()
    if client is None:
        send_result = Msg91SendResult(
            accepted=False,
            error_code="PROVIDER_NOT_CONFIGURED",
            error_message="MSG91 client credentials are not configured.",
        )
    else:
        try:
            to_digits = normalize_recipient_e164_digits(parent_whatsapp)
            send_result = await client.send_template(
                to_number_digits=to_digits,
                template_name=template_name,
                language_code=settings.MSG91_TEMPLATE_LANG,
                variables=variables,
            )
        except Exception as exc:
            logger.error(
                "Unexpected error during MSG91 send template=%s exc=%s",
                template_name,
                type(exc).__name__,
            )
            send_result = Msg91SendResult(
                accepted=False,
                error_code="PROVIDER_UNEXPECTED_ERROR",
                error_message="Unexpected error while dispatching notification.",
            )

    # --- TX 2: Fresh AsyncSession to persist provider outcome + immutable AuditLog ---
    now_tx2 = _now_utc()
    async with sf() as db2:
        notif_res = await db2.execute(
            select(NotificationLog).where(
                NotificationLog.id == notif_id,
                NotificationLog.institute_id == institute_id,
            )
        )
        notif_row = notif_res.scalar_one()
        notif_row.updated_at = now_tx2
        if send_result.accepted:
            notif_row.status = "sent"
            notif_row.provider_message_id = send_result.provider_message_id
            notif_row.sent_at = now_tx2
            notif_row.error_code = None
            notif_row.error_message = None
        else:
            notif_row.status = "failed"
            notif_row.error_code = (
                scrub_phone_numbers(send_result.error_code) or "PROVIDER_FAILURE"
            )[:64]
            notif_row.error_message = scrub_phone_numbers(send_result.error_message)
            notif_row.failed_at = now_tx2

        audit = AuditLog(
            institute_id=institute_id,
            actor_user_id=current_user.id,
            actor_role=current_user.role,
            entity_type="notification",
            entity_id=notif_row.id,
            action="NOTIFICATION_SEND",
            reason=f"fee_receipt:{notif_row.status}",
            metadata_json={
                "template_type": "fee_receipt",
                "context_key": context_key,
                "recipient_last4": recipient_last4,
                "status": notif_row.status,
                "excluded_voided_count": excluded_voided_count,
                "error_code": notif_row.error_code,
            },
            created_by=current_user.id,
            updated_by=current_user.id,
        )
        db2.add(audit)
        await db2.commit()
        await db2.refresh(notif_row)
        resp = _build_send_response(notif_row, excluded_voided_count=excluded_voided_count)

    return resp, 201


async def list_whatsapp_notifications(
    db: AsyncSession,
    *,
    current_user: User,
    student_id: UUID | None = None,
    template_type: str | None = None,
    exam_id: UUID | None = None,
    attendance_id: UUID | None = None,
    receipt_id: UUID | None = None,
    payment_group_key: str | None = None,
    status: str | None = None,
    page: int = 1,
    page_size: int = 20,
) -> NotificationLogListResponse:
    """List paginated WhatsApp notification_logs with role scoping (API-076)."""
    institute_id = current_user.institute_id
    if institute_id is None:
        raise AppException(status_code=403, error_code="FORBIDDEN", detail="Institute context required.")

    if current_user.role == "operator":
        if template_type is not None and template_type != "fee_receipt":
            raise AppException(
                status_code=403,
                error_code="FORBIDDEN",
                detail="Operators may only view fee_receipt notification logs.",
            )
        effective_template_type: str | None = "fee_receipt"
    else:
        effective_template_type = template_type

    filters = [NotificationLog.institute_id == institute_id]
    if student_id is not None:
        filters.append(NotificationLog.student_id == student_id)
    if effective_template_type is not None:
        filters.append(NotificationLog.template_type == effective_template_type)
    if exam_id is not None:
        filters.append(NotificationLog.exam_id == exam_id)
    if attendance_id is not None:
        filters.append(NotificationLog.attendance_id == attendance_id)
    if receipt_id is not None:
        filters.append(NotificationLog.receipt_id == receipt_id)
    if payment_group_key is not None:
        filters.append(NotificationLog.payment_group_key == payment_group_key)
    if status is not None:
        filters.append(NotificationLog.status == status)

    total_res = await db.execute(select(func.count(NotificationLog.id)).where(*filters))
    total = total_res.scalar_one() or 0

    offset = (page - 1) * page_size
    rows_res = await db.execute(
        select(NotificationLog)
        .where(*filters)
        .order_by(NotificationLog.created_at.desc())
        .offset(offset)
        .limit(page_size)
    )
    rows = rows_res.scalars().all()

    return NotificationLogListResponse(
        items=[
            NotificationLogListItem(
                id=row.id,
                student_id=row.student_id,
                attendance_id=row.attendance_id,
                exam_id=row.exam_id,
                receipt_id=row.receipt_id,
                payment_group_key=row.payment_group_key,
                template_type=row.template_type,  # type: ignore[arg-type]
                template_name=row.template_name,
                context_key=row.context_key,
                version=row.version,
                recipient_last4=row.recipient_last4,
                status=row.status,  # type: ignore[arg-type]
                error_code=row.error_code,
                error_message=row.error_message,
                queued_at=row.queued_at,
                sent_at=row.sent_at,
                delivered_at=row.delivered_at,
                read_at=row.read_at,
                failed_at=row.failed_at,
                created_at=row.created_at,
            )
            for row in rows
        ],
        total=total,
        page=page,
        page_size=page_size,
    )


async def handle_msg91_webhook(
    db: AsyncSession,
    *,
    webhook_secret_header: str | None,
    payload: dict[str, Any],
) -> Msg91WebhookResponse:
    """Process MSG91 delivery status & opt-out webhook (API-079, EDGE-063, EDGE-064)."""
    settings = get_settings()
    configured_secret = (settings.MSG91_WEBHOOK_SECRET or "").strip()
    if not configured_secret:
        raise AppException(
            status_code=503,
            error_code="WEBHOOK_SECRET_NOT_CONFIGURED",
            detail="MSG91 webhook secret is not configured.",
        )

    provided_secret = (webhook_secret_header or "").strip()
    if not provided_secret or not hmac.compare_digest(provided_secret, configured_secret):
        raise AppException(status_code=401, error_code="UNAUTHORIZED", detail="Invalid webhook signature.")

    # Live MSG91 behavior (Phase 3 verified): outbound status events send direction="1",
    # while inbound text replies omit direction, eventName, and requestId (messageType="text").
    direction = payload.get("direction")
    if direction == 0 or str(direction) == "0":
        return Msg91WebhookResponse(status="ignored")

    raw_event = payload.get("eventName") or payload.get("status")
    event_key = str(raw_event).strip().lower() if raw_event is not None else ""
    raw_req_id = payload.get("requestId") or payload.get("request_id")
    msg_type = str(payload.get("messageType") or "").strip().lower()
    if not event_key and (not raw_req_id or not str(raw_req_id).strip() or msg_type == "text"):
        return Msg91WebhookResponse(status="ignored")

    provider_msg_id = (
        raw_req_id
        or payload.get("uuid")
        or payload.get("message_uuid")
    )
    if not provider_msg_id or not str(provider_msg_id).strip():
        return Msg91WebhookResponse(status="ignored")
    provider_msg_id_str = str(provider_msg_id).strip()

    now_utc = _now_utc()
    raw_ts = None
    for ts_key in ("statusUpdatedAt", "ts", "requestedAt"):
        candidate = payload.get(ts_key)
        if candidate is not None and str(candidate).strip() != "":
            raw_ts = candidate
            break
    event_at = _parse_provider_timestamp(raw_ts, now_utc)

    notif_res = await db.execute(
        select(NotificationLog).where(
            NotificationLog.provider == "msg91",
            NotificationLog.provider_message_id == provider_msg_id_str,
        )
    )
    notif = notif_res.scalar_one_or_none()
    if notif is None:
        return Msg91WebhookResponse(status="ignored")

    prev_event_at = _ensure_utc(notif.last_provider_event_at)
    if prev_event_at is None or event_at > prev_event_at:
        notif.last_provider_event_at = event_at
    notif.updated_at = now_utc

    is_explicit_optout = event_key in _EXPLICIT_OPTOUT_EVENTS
    mapped_status = _STATUS_ALIASES.get(event_key)

    if mapped_status == "failed":
        if notif.status in ("queued", "sent"):
            raw_reason = payload.get("reason") or payload.get("failureReason") or payload.get("error")
            raw_code = payload.get("errorCode") or payload.get("error_code") or payload.get("code")
            err_code, err_msg = _normalize_failure_reason(raw_reason, raw_code)
            notif.status = "failed"
            notif.error_code = err_code
            notif.error_message = err_msg
            notif.failed_at = event_at
    elif mapped_status in _STATUS_RANK:
        current_rank = _STATUS_RANK.get(notif.status, -1)
        new_rank = _STATUS_RANK[mapped_status]
        if notif.status != "failed" and new_rank > current_rank:
            notif.status = mapped_status
            if mapped_status == "sent" and notif.sent_at is None:
                notif.sent_at = event_at
            elif mapped_status == "delivered" and notif.delivered_at is None:
                notif.delivered_at = event_at
            elif mapped_status == "read" and notif.read_at is None:
                notif.read_at = event_at

    if is_explicit_optout:
        student_res = await db.execute(
            select(Student).where(
                Student.id == notif.student_id,
                Student.institute_id == notif.institute_id,
            )
        )
        student = student_res.scalar_one_or_none()
        if student is not None:
            current_last4 = student.parent_whatsapp[-4:]
            raw_customer = payload.get("customerNumber") or payload.get("customer_number")
            customer_digits = _NON_DIGIT_RE.sub("", str(raw_customer)) if raw_customer else ""

            notif_matches = notif.recipient_last4 == current_last4
            customer_matches = (len(customer_digits) < 4) or (customer_digits[-4:] == current_last4)

            if notif_matches and customer_matches:
                already_provider_optout = (
                    (not student.whatsapp_opt_in)
                    and student.whatsapp_opt_out_reason == "PROVIDER_OPTOUT"
                )
                if not already_provider_optout:
                    sender_res = await db.execute(
                        select(User).where(User.id == notif.created_by)
                    )
                    sender = sender_res.scalar_one_or_none()
                    sender_role = sender.role if sender is not None else "admin"

                    previous_reason = student.whatsapp_opt_out_reason
                    previous_opt_in = student.whatsapp_opt_in
                    student.whatsapp_opt_in = False
                    student.whatsapp_opt_out_at = event_at
                    student.whatsapp_opt_out_reason = "PROVIDER_OPTOUT"
                    student.updated_at = now_utc

                    audit = AuditLog(
                        institute_id=notif.institute_id,
                        actor_user_id=notif.created_by,
                        actor_role=sender_role,
                        entity_type="student",
                        entity_id=student.id,
                        action="NOTIFICATION_OPTOUT",
                        reason="PROVIDER_OPTOUT",
                        metadata_json={
                            "source": "msg91_webhook",
                            "notification_id": str(notif.id),
                            "previous_opt_in": previous_opt_in,
                            "previous_opt_out_reason": previous_reason,
                            "new_opt_out_reason": "PROVIDER_OPTOUT",
                            "recipient_last4": current_last4,
                        },
                        created_by=notif.created_by,
                        updated_by=notif.created_by,
                    )
                    db.add(audit)

    await db.commit()
    return Msg91WebhookResponse(status="ok")


def _build_absent_send_response(
    notif: NotificationLog,
) -> WhatsAppAbsentSendResponse:
    if notif.status == "queued":
        raise AppException(
            status_code=409,
            error_code="NOTIFICATION_IN_PROGRESS",
            detail="A notification with this idempotency_key is still queued and in progress.",
        )
    resp_status = "failed" if notif.status == "failed" else "sent"
    if notif.attendance_id is None:
        raise AppException(
            status_code=500,
            error_code="INVALID_NOTIFICATION_STATE",
            detail="Absent notification log is missing attendance_id.",
        )
    return WhatsAppAbsentSendResponse(
        notification_id=notif.id,
        attendance_id=notif.attendance_id,
        student_id=notif.student_id,
        status=resp_status,
        provider_message_id=notif.provider_message_id,
        recipient_last4=notif.recipient_last4,
        error_code=notif.error_code,
    )


async def send_absent_whatsapp(
    *,
    current_user: User,
    payload: WhatsAppAbsentSendRequest,
    session_factory: SessionFactory | None = None,
) -> tuple[WhatsAppAbsentSendResponse, int]:
    """Send 1 text-only approved absent_inform MSG91 notification for today_ist() (API-071, REQ-030).

    3-step execution: TX 1 fresh AsyncSession -> MSG91 HTTP outside DB lock -> TX 2 fresh AsyncSession.
    Updates attendance.alert_sent and alert_sent_at ONLY after MSG91 accepts the send.
    """
    settings = get_settings()
    institute_id = current_user.institute_id
    if institute_id is None:
        raise AppException(status_code=403, detail="Institute context required.", error_code="FORBIDDEN")

    if not is_whatsapp_automation_allowed(institute_id, settings):
        raise AppException(
            status_code=403,
            error_code="WHATSAPP_AUTOMATION_DISABLED",
            detail="WhatsApp automation is disabled for this institute.",
        )

    sf = session_factory or get_session_factory()
    context_key = f"abs:{payload.attendance_id}"
    template_name = (settings.MSG91_TEMPLATE_ABSENT_INFORM or "absent_inform").strip()
    now_tx1 = _now_utc()

    # --- TX 1: Validate, expire stale queued rows, insert queued row, commit & close ---
    async with sf() as db1:
        idem_res = await db1.execute(
            select(NotificationLog).where(
                NotificationLog.institute_id == institute_id,
                NotificationLog.idempotency_key == payload.idempotency_key,
            )
        )
        existing_idem = idem_res.scalar_one_or_none()
        if existing_idem is not None:
            if existing_idem.context_key != context_key:
                raise AppException(
                    status_code=409,
                    error_code="IDEMPOTENCY_CONFLICT",
                    detail="idempotency_key was already used for a different notification target.",
                )
            if _is_stale_queued(existing_idem, now_tx1):
                _mark_stale_queued_failed(existing_idem, now_tx1)
                await db1.commit()
                return _build_absent_send_response(existing_idem), 200
            return _build_absent_send_response(existing_idem), 200

        att_res = await db1.execute(
            select(Attendance).where(
                Attendance.id == payload.attendance_id,
                Attendance.institute_id == institute_id,
            )
        )
        attendance = att_res.scalar_one_or_none()
        if attendance is None:
            raise AppException(
                status_code=404,
                error_code="ATTENDANCE_NOT_FOUND",
                detail="Attendance record not found.",
            )

        if attendance.attendance_date != today_ist():
            raise AppException(
                status_code=422,
                error_code="ABSENT_ALERT_DATE_FORBIDDEN",
                detail="Automated absent_inform alerts are allowed only for today_ist().",
            )

        if attendance.status != "Absent":
            raise AppException(
                status_code=400,
                error_code="ATTENDANCE_NOT_ABSENT",
                detail="Automated absent_inform alerts can only be sent for Absent records.",
            )

        student_res = await db1.execute(
            select(Student).where(
                Student.id == attendance.student_id,
                Student.institute_id == institute_id,
            )
        )
        student = student_res.scalar_one_or_none()
        if student is None:
            raise AppException(
                status_code=404,
                error_code="STUDENT_NOT_FOUND",
                detail="Student not found.",
            )
        if student.status != "Active":
            raise AppException(
                status_code=400,
                error_code="STUDENT_INACTIVE",
                detail="Cannot send WhatsApp absent alert for an inactive student.",
            )

        # Check for an existing queued/sent/delivered/read notification BEFORE the manual alert_sent guard
        # so a repeat after an automated send returns 409 NOTIFICATION_ALREADY_SENT (not MANUAL_ALERT_ALREADY_SENT).
        active_res = await db1.execute(
            select(NotificationLog).where(
                NotificationLog.institute_id == institute_id,
                NotificationLog.student_id == student.id,
                NotificationLog.template_type == "absent_inform",
                NotificationLog.context_key == context_key,
                NotificationLog.status.in_(("queued", "sent", "delivered", "read")),
            )
        )
        active_row = active_res.scalar_one_or_none()
        if active_row is not None:
            if _is_stale_queued(active_row, now_tx1):
                _mark_stale_queued_failed(active_row, now_tx1)
                await db1.flush()
            else:
                raise AppException(
                    status_code=409,
                    error_code="NOTIFICATION_ALREADY_SENT",
                    detail="An active or sent absent_inform notification already exists for this attendance record.",
                )

        if attendance.alert_sent and not payload.confirm_resend_manual:
            # Skip manual resend guard when a prior automated attempt for this context ended in 'failed'
            # (MSG91 /bulk/ accepts asynchronously with 200 before the webhook reports failure).
            prior_abs_res = await db1.execute(
                select(NotificationLog).where(
                    NotificationLog.institute_id == institute_id,
                    NotificationLog.student_id == student.id,
                    NotificationLog.template_type == "absent_inform",
                    NotificationLog.context_key == context_key,
                )
            )
            latest_abs = _latest_row_for_student(list(prior_abs_res.scalars().all()))
            if latest_abs is None or latest_abs.status != "failed":
                raise AppException(
                    status_code=409,
                    error_code="MANUAL_ALERT_ALREADY_SENT",
                    detail="An absent alert was already sent for this record. Set confirm_resend_manual=true to resend.",
                )

        if not student.whatsapp_opt_in:
            raise AppException(
                status_code=422,
                error_code="WHATSAPP_OPT_IN_REQUIRED",
                detail="Parent WhatsApp opt-in consent is required before sending automated alerts.",
            )

        attempt_res = await db1.execute(
            select(func.coalesce(func.max(NotificationLog.attempt_no), 0)).where(
                NotificationLog.institute_id == institute_id,
                NotificationLog.student_id == student.id,
                NotificationLog.template_type == "absent_inform",
                NotificationLog.context_key == context_key,
            )
        )
        next_attempt_no = (attempt_res.scalar_one() or 0) + 1

        batch_res = await db1.execute(
            select(Batch).where(Batch.id == attendance.batch_id, Batch.institute_id == institute_id)
        )
        batch = batch_res.scalar_one_or_none()
        batch_name = batch.batch_name if batch is not None else "Class"

        inst_res = await db1.execute(select(Institute).where(Institute.id == institute_id))
        institute = inst_res.scalar_one_or_none()
        institute_name = institute.institute_name if institute is not None else "ClassPulse"

        parent_name = student.parent_name
        student_name = student.full_name
        parent_whatsapp = student.parent_whatsapp
        recipient_last4 = student.parent_whatsapp[-4:]
        att_date = attendance.attendance_date
        att_id = attendance.id
        stu_id = student.id

        notif = NotificationLog(
            institute_id=institute_id,
            student_id=stu_id,
            attendance_id=att_id,
            channel="whatsapp",
            provider="msg91",
            template_type="absent_inform",
            template_name=template_name,
            context_key=context_key,
            version=1,
            idempotency_key=payload.idempotency_key,
            recipient_last4=recipient_last4,
            status="queued",
            attempt_no=next_attempt_no,
            queued_at=now_tx1,
            created_by=current_user.id,
            created_at=now_tx1,
            updated_at=now_tx1,
        )
        db1.add(notif)
        try:
            await db1.commit()
            await db1.refresh(notif)
            notif_id = notif.id
        except IntegrityError as exc:
            await db1.rollback()
            err_text = str(exc.orig or exc)
            if "uq_notification_logs_inst_idem" in err_text:
                replay_res = await db1.execute(
                    select(NotificationLog).where(
                        NotificationLog.institute_id == institute_id,
                        NotificationLog.idempotency_key == payload.idempotency_key,
                    )
                )
                replay_row = replay_res.scalar_one_or_none()
                if replay_row is not None and replay_row.context_key == context_key:
                    return _build_absent_send_response(replay_row), 200
                raise AppException(
                    status_code=409,
                    error_code="IDEMPOTENCY_CONFLICT",
                    detail="idempotency_key was already used for a different notification target.",
                ) from exc
            raise AppException(
                status_code=409,
                error_code="NOTIFICATION_ALREADY_SENT",
                detail="An active or sent absent_inform notification already exists for this attendance record.",
            ) from exc

    # --- Step 2: Render & send HTTP call with NO DB session/connection open ---
    variables = render_absent_inform_variables(
        parent_name=parent_name,
        student_name=student_name,
        batch_name=batch_name,
        attendance_date=att_date,
        institute_name=institute_name,
    )

    client = get_msg91_client()
    if client is None:
        send_result = Msg91SendResult(
            accepted=False,
            error_code="PROVIDER_NOT_CONFIGURED",
            error_message="MSG91 client credentials are not configured.",
        )
    else:
        try:
            to_digits = normalize_recipient_e164_digits(parent_whatsapp)
            send_result = await client.send_template(
                to_number_digits=to_digits,
                template_name=template_name,
                language_code=settings.MSG91_TEMPLATE_LANG,
                variables=variables,
            )
        except Exception as exc:
            logger.error(
                "Unexpected error during MSG91 send template=%s exc=%s",
                template_name,
                type(exc).__name__,
            )
            send_result = Msg91SendResult(
                accepted=False,
                error_code="PROVIDER_UNEXPECTED_ERROR",
                error_message="Unexpected error while dispatching notification.",
            )

    # --- TX 2: Fresh AsyncSession to update notification_logs, attendance (on accept only), audit_logs ---
    now_tx2 = _now_utc()
    async with sf() as db2:
        notif_res = await db2.execute(
            select(NotificationLog).where(
                NotificationLog.id == notif_id,
                NotificationLog.institute_id == institute_id,
            )
        )
        notif_row = notif_res.scalar_one()
        notif_row.updated_at = now_tx2
        if send_result.accepted:
            notif_row.status = "sent"
            notif_row.provider_message_id = send_result.provider_message_id
            notif_row.sent_at = now_tx2
            notif_row.error_code = None
            notif_row.error_message = None

            att_tx2_res = await db2.execute(
                select(Attendance).where(
                    Attendance.id == att_id,
                    Attendance.institute_id == institute_id,
                )
            )
            att_row = att_tx2_res.scalar_one_or_none()
            if att_row is not None:
                att_row.alert_sent = True
                att_row.alert_sent_at = now_tx2
                att_row.updated_by = current_user.id
                att_row.updated_at = now_tx2
        else:
            notif_row.status = "failed"
            notif_row.error_code = (
                scrub_phone_numbers(send_result.error_code) or "PROVIDER_FAILURE"
            )[:64]
            notif_row.error_message = scrub_phone_numbers(send_result.error_message)
            notif_row.failed_at = now_tx2

        audit = AuditLog(
            institute_id=institute_id,
            actor_user_id=current_user.id,
            actor_role=current_user.role,
            entity_type="notification",
            entity_id=notif_row.id,
            action="NOTIFICATION_SEND",
            reason=f"absent_inform:{notif_row.status}",
            metadata_json={
                "template_type": "absent_inform",
                "context_key": context_key,
                "recipient_last4": recipient_last4,
                "status": notif_row.status,
                "confirm_resend_manual": payload.confirm_resend_manual,
                "error_code": notif_row.error_code,
            },
            created_by=current_user.id,
            updated_by=current_user.id,
        )
        db2.add(audit)
        await db2.commit()
        await db2.refresh(notif_row)
        resp = _build_absent_send_response(notif_row)

    return resp, 201


async def send_absent_whatsapp_batch(
    *,
    current_user: User,
    payload: WhatsAppAbsentBatchSendRequest,
    session_factory: SessionFactory | None = None,
) -> WhatsAppAbsentBatchSendResponse:
    """Batch send automated absent_inform notifications for today_ist() (API-072, EDGE-059, EDGE-066).

    Slices next 50 sendable students (student_code ASC, student_id ASC) without returning HTTP 422
    when > 50 exist; executes with concurrency 5, 8s per-call timeout, and circuit breaker halting
    at 5 consecutive provider failures.
    """
    settings = get_settings()
    institute_id = current_user.institute_id
    if institute_id is None:
        raise AppException(status_code=403, detail="Institute context required.", error_code="FORBIDDEN")

    if not is_whatsapp_automation_allowed(institute_id, settings):
        raise AppException(
            status_code=403,
            error_code="WHATSAPP_AUTOMATION_DISABLED",
            detail="WhatsApp automation is disabled for this institute.",
        )

    sf = session_factory or get_session_factory()
    today = today_ist()
    now_check = _now_utc()

    async with sf() as db_init:
        batch_res = await db_init.execute(
            select(Batch).where(Batch.id == payload.batch_id, Batch.institute_id == institute_id)
        )
        batch = batch_res.scalar_one_or_none()
        if batch is None:
            raise AppException(
                status_code=404,
                error_code="BATCH_NOT_FOUND",
                detail="Batch not found.",
            )

        filters = [
            Attendance.institute_id == institute_id,
            Attendance.batch_id == payload.batch_id,
            Attendance.attendance_date == today,
            Attendance.status == "Absent",
            Student.status == "Active",
        ]
        if payload.student_ids is not None:
            if len(payload.student_ids) == 0:
                return WhatsAppAbsentBatchSendResponse(
                    total_eligible=0,
                    sent_count=0,
                    skipped_count=0,
                    failed_count=0,
                    remaining_count=0,
                    circuit_breaker_tripped=False,
                    results=[],
                )
            filters.append(Attendance.student_id.in_(payload.student_ids))

        rows_res = await db_init.execute(
            select(Attendance, Student)
            .join(Student, Student.id == Attendance.student_id)
            .where(*filters)
            .order_by(Student.student_code.asc(), Student.id.asc())
        )
        att_rows = rows_res.all()

        context_keys = [f"abs:{att.id}" for att, _ in att_rows]
        derived_idem_keys = [f"{payload.idempotency_key}:{stu.id}" for _, stu in att_rows]
        active_by_ctx: dict[str, NotificationLog] = {}
        latest_by_ctx: dict[str, list[NotificationLog]] = {}
        attempted_by_idem: dict[str, NotificationLog] = {}
        if context_keys:
            nl_res = await db_init.execute(
                select(NotificationLog).where(
                    NotificationLog.institute_id == institute_id,
                    NotificationLog.template_type == "absent_inform",
                    NotificationLog.context_key.in_(context_keys),
                )
            )
            for nl in nl_res.scalars().all():
                latest_by_ctx.setdefault(nl.context_key, []).append(nl)
                if nl.status in ("queued", "sent", "delivered", "read") and not _is_stale_queued(nl, now_check):
                    active_by_ctx[nl.context_key] = nl
        if derived_idem_keys:
            idem_res = await db_init.execute(
                select(NotificationLog).where(
                    NotificationLog.institute_id == institute_id,
                    NotificationLog.idempotency_key.in_(derived_idem_keys),
                )
            )
            for nl in idem_res.scalars().all():
                if not _is_stale_queued(nl, now_check):
                    attempted_by_idem[nl.idempotency_key] = nl

    total_eligible = len(att_rows)
    results: list[WhatsAppAbsentBatchResultItem] = []
    sendable: list[tuple[UUID, UUID, str]] = []  # (attendance_id, student_id, student_code)
    skipped_count = 0

    for att, stu in att_rows:
        ctx = f"abs:{att.id}"
        derived_key = f"{payload.idempotency_key}:{stu.id}"
        existing_active = active_by_ctx.get(ctx)
        existing_idem = attempted_by_idem.get(derived_key)
        if existing_active is not None:
            skipped_count += 1
            reason = "IN_PROGRESS" if existing_active.status == "queued" else "ALREADY_SENT"
            results.append(
                WhatsAppAbsentBatchResultItem(
                    student_id=stu.id,
                    student_code=stu.student_code,
                    status="skipped",
                    reason=reason,
                    notification_id=existing_active.id,
                )
            )
        elif existing_idem is not None:
            skipped_count += 1
            results.append(
                WhatsAppAbsentBatchResultItem(
                    student_id=stu.id,
                    student_code=stu.student_code,
                    status="skipped",
                    reason="ALREADY_ATTEMPTED_WITH_KEY",
                    notification_id=existing_idem.id,
                )
            )
        elif not stu.whatsapp_opt_in:
            skipped_count += 1
            results.append(
                WhatsAppAbsentBatchResultItem(
                    student_id=stu.id,
                    student_code=stu.student_code,
                    status="skipped",
                    reason="WHATSAPP_OPT_IN_REQUIRED",
                    notification_id=None,
                )
            )
        elif att.alert_sent and not payload.confirm_resend_manual:
            latest_abs_row = _latest_row_for_student(latest_by_ctx.get(ctx, []))
            if latest_abs_row is not None and latest_abs_row.status == "failed":
                sendable.append((att.id, stu.id, stu.student_code))
            else:
                skipped_count += 1
                results.append(
                    WhatsAppAbsentBatchResultItem(
                        student_id=stu.id,
                        student_code=stu.student_code,
                        status="skipped",
                        reason="MANUAL_ALERT_ALREADY_SENT",
                        notification_id=None,
                    )
                )
        else:
            sendable.append((att.id, stu.id, stu.student_code))

    sliced = sendable[:BATCH_MAX_SENDABLE]
    deferred_count = max(0, len(sendable) - len(sliced))

    sem = asyncio.Semaphore(BATCH_CONCURRENCY)
    cb_lock = asyncio.Lock()
    consecutive_failures = 0
    circuit_breaker_tripped = False
    unattempted_count = 0
    sent_count = 0
    failed_count = 0
    send_results: list[WhatsAppAbsentBatchResultItem] = []

    async def _dispatch_one(att_id: UUID, stu_id: UUID, stu_code: str) -> None:
        nonlocal consecutive_failures, circuit_breaker_tripped, unattempted_count
        nonlocal sent_count, failed_count, skipped_count

        async with sem:
            async with cb_lock:
                if circuit_breaker_tripped:
                    unattempted_count += 1
                    return

            derived_idem_key = f"{payload.idempotency_key}:{stu_id}"
            try:
                single_resp, _code = await send_absent_whatsapp(
                    current_user=current_user,
                    payload=WhatsAppAbsentSendRequest(
                        attendance_id=att_id,
                        idempotency_key=derived_idem_key,
                        confirm_resend_manual=payload.confirm_resend_manual,
                    ),
                    session_factory=sf,
                )
            except AppException as exc:
                async with cb_lock:
                    skipped_count += 1
                    send_results.append(
                        WhatsAppAbsentBatchResultItem(
                            student_id=stu_id,
                            student_code=stu_code,
                            status="skipped",
                            reason=exc.error_code,
                            notification_id=None,
                        )
                    )
                return
            except Exception as exc:
                logger.error(
                    "Unexpected batch error template=absent_inform exc=%s",
                    type(exc).__name__,
                )
                async with cb_lock:
                    failed_count += 1
                    send_results.append(
                        WhatsAppAbsentBatchResultItem(
                            student_id=stu_id,
                            student_code=stu_code,
                            status="failed",
                            reason="INTERNAL_ERROR",
                            notification_id=None,
                        )
                    )
                return

            async with cb_lock:
                if single_resp.status == "sent":
                    sent_count += 1
                    consecutive_failures = 0
                    send_results.append(
                        WhatsAppAbsentBatchResultItem(
                            student_id=stu_id,
                            student_code=stu_code,
                            status="sent",
                            reason=None,
                            notification_id=single_resp.notification_id,
                        )
                    )
                elif single_resp.error_code == "STALE_QUEUED":
                    # Expiring a stale 'queued' row makes no provider call and must NOT trip the circuit breaker.
                    skipped_count += 1
                    send_results.append(
                        WhatsAppAbsentBatchResultItem(
                            student_id=stu_id,
                            student_code=stu_code,
                            status="skipped",
                            reason="STALE_QUEUED",
                            notification_id=single_resp.notification_id,
                        )
                    )
                else:
                    failed_count += 1
                    consecutive_failures += 1
                    send_results.append(
                        WhatsAppAbsentBatchResultItem(
                            student_id=stu_id,
                            student_code=stu_code,
                            status="failed",
                            reason=single_resp.error_code or "PROVIDER_FAILURE",
                            notification_id=single_resp.notification_id,
                        )
                    )
                    if consecutive_failures >= BATCH_CIRCUIT_BREAKER_THRESHOLD:
                        circuit_breaker_tripped = True

    await asyncio.gather(*(_dispatch_one(a_id, s_id, s_code) for a_id, s_id, s_code in sliced))

    results.extend(send_results)
    remaining_count = deferred_count + unattempted_count

    return WhatsAppAbsentBatchSendResponse(
        total_eligible=total_eligible,
        sent_count=sent_count,
        skipped_count=skipped_count,
        failed_count=failed_count,
        remaining_count=remaining_count,
        circuit_breaker_tripped=circuit_breaker_tripped,
        results=results,
    )


# ---------------------------------------------------------------------------
# Slice 2c: Automated marks_secured (API-073, API-074) & Exam summary (API-078)
# ---------------------------------------------------------------------------

_ACCEPTED_STATUSES: frozenset[str] = frozenset({"sent", "delivered", "read"})


def _ensure_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


async def _compute_exam_completion_state(
    db: AsyncSession,
    *,
    institute_id: UUID,
    exam: Exam,
) -> tuple[list[Student], dict[UUID, ExamScore], dict[UUID, str], int, bool]:
    """Load marks-grid roster (Active in exam.batch_id, NO enrollment_date filter),
    scores, attendance statuses on exam_date, and compute (pending_score_count, is_completed).
    """
    roster_res = await db.execute(
        select(Student)
        .where(
            Student.institute_id == institute_id,
            Student.batch_id == exam.batch_id,
            Student.status == "Active",
        )
        .order_by(Student.student_code.asc(), Student.id.asc())
    )
    roster = list(roster_res.scalars().all())
    roster_ids = [s.id for s in roster]

    scores_by_student: dict[UUID, ExamScore] = {}
    att_status_by_student: dict[UUID, str] = {}

    if roster_ids:
        score_res = await db.execute(
            select(ExamScore).where(
                ExamScore.institute_id == institute_id,
                ExamScore.exam_id == exam.id,
                ExamScore.student_id.in_(roster_ids),
            )
        )
        for sc in score_res.scalars().all():
            scores_by_student[sc.student_id] = sc

        att_res = await db.execute(
            select(Attendance).where(
                Attendance.institute_id == institute_id,
                Attendance.batch_id == exam.batch_id,
                Attendance.attendance_date == exam.exam_date,
                Attendance.student_id.in_(roster_ids),
            )
        )
        for att in att_res.scalars().all():
            att_status_by_student[att.student_id] = att.status

    pending_score_count = 0
    for stu in roster:
        att_status = att_status_by_student.get(stu.id)
        sc = scores_by_student.get(stu.id)
        if att_status == "Absent":
            # Attendance-absent does NOT count as pending (even without score row).
            continue
        if sc is None or (sc.marks_obtained is None and not sc.is_absent):
            pending_score_count += 1

    is_completed = pending_score_count == 0
    return roster, scores_by_student, att_status_by_student, pending_score_count, is_completed


def _latest_row_for_student(rows: list[NotificationLog]) -> NotificationLog | None:
    if not rows:
        return None
    return max(
        rows,
        key=lambda r: (r.version, r.attempt_no, r.created_at),
    )


def _latest_accepted_for_student(rows: list[NotificationLog]) -> NotificationLog | None:
    accepted = [r for r in rows if r.status in _ACCEPTED_STATUSES]
    if not accepted:
        return None
    return max(
        accepted,
        key=lambda r: (r.version, r.attempt_no, r.created_at),
    )


def _can_resend_new_version(
    *,
    latest_accepted: NotificationLog,
    score_updated_at: datetime,
    current_result_text: str,
) -> bool:
    prev_ts = _ensure_utc(latest_accepted.source_score_updated_at)
    cur_ts = _ensure_utc(score_updated_at)
    if prev_ts is None or cur_ts is None:
        return False
    return cur_ts > prev_ts and current_result_text != (latest_accepted.source_result_text or "")


def _build_marks_send_response(notif: NotificationLog) -> WhatsAppMarksSendResponse:
    if notif.status == "queued":
        raise AppException(
            status_code=409,
            error_code="NOTIFICATION_IN_PROGRESS",
            detail="A notification with this idempotency_key is still queued and in progress.",
        )
    resp_status = "failed" if notif.status == "failed" else "sent"
    if notif.exam_id is None:
        raise AppException(
            status_code=500,
            error_code="INVALID_NOTIFICATION_STATE",
            detail="Marks notification log is missing exam_id.",
        )
    return WhatsAppMarksSendResponse(
        notification_id=notif.id,
        exam_id=notif.exam_id,
        student_id=notif.student_id,
        version=notif.version,
        status=resp_status,
        provider_message_id=notif.provider_message_id,
        recipient_last4=notif.recipient_last4,
        error_code=notif.error_code,
    )


async def send_marks_whatsapp(
    *,
    current_user: User,
    payload: WhatsAppMarksSendRequest,
    session_factory: SessionFactory | None = None,
) -> tuple[WhatsAppMarksSendResponse, int]:
    """Send 1 text-only approved marks_secured MSG91 notification (API-073, REQ-030).

    Execution order:
      1. Feature flag/allowlist (403 WHATSAPP_AUTOMATION_DISABLED)
      2. Exam exists (404)
      3. Exam completion check (422 EXAM_NOT_COMPLETE)
      4. Student roster/score checks (404) & eligibility checks
      5. Under Student row lock: active/accepted resend gate & versioning -> manual alert_sent guard
      6. 3-step TX 1 -> HTTP (8s, strict acceptance) -> TX 2 Core UPDATE (no updated_at bump)
    """
    settings = get_settings()
    institute_id = current_user.institute_id
    if institute_id is None:
        raise AppException(status_code=403, detail="Institute context required.", error_code="FORBIDDEN")

    if not is_whatsapp_automation_allowed(institute_id, settings):
        raise AppException(
            status_code=403,
            error_code="WHATSAPP_AUTOMATION_DISABLED",
            detail="WhatsApp automation is disabled for this institute.",
        )

    sf = session_factory or get_session_factory()
    template_name = (settings.MSG91_TEMPLATE_MARKS_SECURED or "marks_secured").strip()
    now_tx1 = _now_utc()

    # --- TX 1: Validate exam completion FIRST, then student/score/versioning under Student lock ---
    async with sf() as db1:
        exam_res = await db1.execute(
            select(Exam).where(Exam.id == payload.exam_id, Exam.institute_id == institute_id)
        )
        exam = exam_res.scalar_one_or_none()
        if exam is None:
            raise AppException(
                status_code=404,
                error_code="EXAM_NOT_FOUND",
                detail="Exam not found.",
            )

        roster, scores_by_student, att_status_by_student, pending_count, is_completed = (
            await _compute_exam_completion_state(db1, institute_id=institute_id, exam=exam)
        )
        if not is_completed:
            raise AppException(
                status_code=422,
                error_code="EXAM_NOT_COMPLETE",
                detail=f"Complete the test first ({pending_count} pending score(s)).",
            )

        roster_ids = {s.id for s in roster}
        if payload.student_id not in roster_ids:
            raise AppException(
                status_code=404,
                error_code="STUDENT_NOT_FOUND",
                detail="Student not found on this exam roster.",
            )

        # Lock Student row before checking versioning / idempotency / active dedupe
        stu_res = await db1.execute(
            select(Student)
            .where(Student.id == payload.student_id, Student.institute_id == institute_id)
            .with_for_update()
        )
        student = stu_res.scalar_one_or_none()
        if student is None:
            raise AppException(
                status_code=404,
                error_code="STUDENT_NOT_FOUND",
                detail="Student not found.",
            )
        if student.status != "Active":
            raise AppException(
                status_code=400,
                error_code="STUDENT_INACTIVE",
                detail="Cannot send WhatsApp marks alert for an inactive student.",
            )

        score = scores_by_student.get(student.id)
        if score is None:
            raise AppException(
                status_code=404,
                error_code="EXAM_SCORE_NOT_FOUND",
                detail="Exam score not found for this student.",
            )

        att_status = att_status_by_student.get(student.id)
        if att_status == "Absent" and score.is_absent and not payload.include_attendance_absent:
            raise AppException(
                status_code=400,
                error_code="STUDENT_ATTENDANCE_ABSENT",
                detail="Student was marked Absent in attendance and exam. Pass include_attendance_absent=true to send.",
            )

        current_result_text = format_source_result_text(
            is_absent=score.is_absent,
            marks_obtained=score.marks_obtained,
            max_marks=exam.max_marks,
        )
        score_updated_at = _ensure_utc(score.updated_at) or now_tx1

        # Idempotency replay check first
        idem_res = await db1.execute(
            select(NotificationLog).where(
                NotificationLog.institute_id == institute_id,
                NotificationLog.idempotency_key == payload.idempotency_key,
            )
        )
        existing_idem = idem_res.scalar_one_or_none()
        if existing_idem is not None:
            if existing_idem.exam_id != exam.id or existing_idem.student_id != student.id:
                raise AppException(
                    status_code=409,
                    error_code="IDEMPOTENCY_CONFLICT",
                    detail="idempotency_key was already used for a different notification target.",
                )
            if _is_stale_queued(existing_idem, now_tx1):
                _mark_stale_queued_failed(existing_idem, now_tx1)
                await db1.commit()
                return _build_marks_send_response(existing_idem), 200
            return _build_marks_send_response(existing_idem), 200

        # Load all prior marks_secured rows for this (exam, student)
        prior_res = await db1.execute(
            select(NotificationLog).where(
                NotificationLog.institute_id == institute_id,
                NotificationLog.exam_id == exam.id,
                NotificationLog.student_id == student.id,
                NotificationLog.template_type == "marks_secured",
            )
        )
        prior_rows = list(prior_res.scalars().all())

        # Check fresh/stale 'queued' BEFORE manual alert_sent guard
        stale_expired = False
        for pr in prior_rows:
            if pr.status == "queued":
                if _is_stale_queued(pr, now_tx1):
                    _mark_stale_queued_failed(pr, now_tx1)
                    stale_expired = True
                else:
                    raise AppException(
                        status_code=409,
                        error_code="NOTIFICATION_IN_PROGRESS",
                        detail="A marks_secured notification is already queued for this student and exam.",
                    )
        if stale_expired:
            await db1.flush()

        latest_accepted = _latest_accepted_for_student(prior_rows)
        if latest_accepted is not None:
            if not _can_resend_new_version(
                latest_accepted=latest_accepted,
                score_updated_at=score_updated_at,
                current_result_text=current_result_text,
            ):
                raise AppException(
                    status_code=409,
                    error_code="NOTIFICATION_ALREADY_SENT",
                    detail="An accepted marks_secured notification already exists for this unchanged score.",
                )
            version = latest_accepted.version + 1
            same_ver = [r for r in prior_rows if r.version == version]
            attempt_no = (max(r.attempt_no for r in same_ver) + 1) if same_ver else 1
        else:
            # First accepted send does not exist yet: failed attempts NEVER bump the version!
            if prior_rows:
                version = max(r.version for r in prior_rows)
                same_ver = [r for r in prior_rows if r.version == version]
                attempt_no = max(r.attempt_no for r in same_ver) + 1
            else:
                version = 1
                attempt_no = 1

        # Manual alert_sent guard runs AFTER automated queued/sent/version check
        # Manual alert_sent guard runs AFTER automated queued/sent/version check.
        # Skip it when the latest automated attempt failed (e.g., async webhook failure after 200 accept).
        latest_prior_row = _latest_row_for_student(prior_rows)
        has_failed_latest = latest_accepted is None and latest_prior_row is not None and latest_prior_row.status == "failed"
        if score.alert_sent and latest_accepted is None and not has_failed_latest and not payload.confirm_resend_manual:
            raise AppException(
                status_code=409,
                error_code="MANUAL_ALERT_ALREADY_SENT",
                detail="A marks alert was already sent manually for this score. Set confirm_resend_manual=true to resend.",
            )

        if not student.whatsapp_opt_in:
            raise AppException(
                status_code=422,
                error_code="WHATSAPP_OPT_IN_REQUIRED",
                detail="Parent WhatsApp opt-in consent is required before sending automated marks alerts.",
            )

        inst_res = await db1.execute(select(Institute).where(Institute.id == institute_id))
        institute = inst_res.scalar_one_or_none()
        institute_name = institute.institute_name if institute is not None else "ClassPulse"

        context_key = f"exam:{exam.id}:v{version}"
        parent_name = student.parent_name
        student_name = student.full_name
        parent_whatsapp = student.parent_whatsapp
        recipient_last4 = student.parent_whatsapp[-4:]
        exam_name = exam.exam_name
        exam_date = exam.exam_date
        exam_id_val = exam.id
        stu_id_val = student.id
        score_id_val = score.id

        notif = NotificationLog(
            institute_id=institute_id,
            student_id=stu_id_val,
            exam_id=exam_id_val,
            channel="whatsapp",
            provider="msg91",
            template_type="marks_secured",
            template_name=template_name,
            context_key=context_key,
            version=version,
            source_score_updated_at=score_updated_at,
            source_result_text=current_result_text,
            idempotency_key=payload.idempotency_key,
            recipient_last4=recipient_last4,
            status="queued",
            attempt_no=attempt_no,
            queued_at=now_tx1,
            created_by=current_user.id,
            created_at=now_tx1,
            updated_at=now_tx1,
        )
        db1.add(notif)
        try:
            await db1.commit()
            await db1.refresh(notif)
            notif_id = notif.id
        except IntegrityError as exc:
            await db1.rollback()
            err_text = str(exc.orig or exc)
            if "uq_notification_logs_inst_idem" in err_text:
                replay_res = await db1.execute(
                    select(NotificationLog).where(
                        NotificationLog.institute_id == institute_id,
                        NotificationLog.idempotency_key == payload.idempotency_key,
                    )
                )
                replay_row = replay_res.scalar_one_or_none()
                if replay_row is not None and replay_row.exam_id == exam_id_val and replay_row.student_id == stu_id_val:
                    return _build_marks_send_response(replay_row), 200
                raise AppException(
                    status_code=409,
                    error_code="IDEMPOTENCY_CONFLICT",
                    detail="idempotency_key was already used for a different notification target.",
                ) from exc
            raise AppException(
                status_code=409,
                error_code="NOTIFICATION_ALREADY_SENT",
                detail="An active or sent marks_secured notification already exists for this version.",
            ) from exc

    # --- Step 2: Render & send HTTP call with NO DB session/connection open ---
    variables = render_marks_secured_variables(
        parent_name=parent_name,
        exam_name=exam_name,
        exam_date=exam_date,
        student_name=student_name,
        source_result_text=current_result_text,
        institute_name=institute_name,
    )

    client = get_msg91_client()
    if client is None:
        send_result = Msg91SendResult(
            accepted=False,
            error_code="PROVIDER_NOT_CONFIGURED",
            error_message="MSG91 client credentials are not configured.",
        )
    else:
        try:
            to_digits = normalize_recipient_e164_digits(parent_whatsapp)
            send_result = await client.send_template(
                to_number_digits=to_digits,
                template_name=template_name,
                language_code=settings.MSG91_TEMPLATE_LANG,
                variables=variables,
            )
        except Exception as exc:
            logger.error(
                "Unexpected error during MSG91 send template=%s exc=%s",
                template_name,
                type(exc).__name__,
            )
            send_result = Msg91SendResult(
                accepted=False,
                error_code="PROVIDER_UNEXPECTED_ERROR",
                error_message="Unexpected error while dispatching notification.",
            )

    # --- TX 2: Fresh AsyncSession to update notification_logs, Core UPDATE exam_scores (NO updated_at bump), audit_logs ---
    now_tx2 = _now_utc()
    async with sf() as db2:
        notif_res = await db2.execute(
            select(NotificationLog).where(
                NotificationLog.id == notif_id,
                NotificationLog.institute_id == institute_id,
            )
        )
        notif_row = notif_res.scalar_one()
        notif_row.updated_at = now_tx2
        if send_result.accepted:
            notif_row.status = "sent"
            notif_row.provider_message_id = send_result.provider_message_id
            notif_row.sent_at = now_tx2
            notif_row.error_code = None
            notif_row.error_message = None

            # SQLAlchemy Core UPDATE: intentionally does NOT set/bump exam_scores.updated_at!
            await db2.execute(
                update(ExamScore)
                .where(
                    ExamScore.id == score_id_val,
                    ExamScore.institute_id == institute_id,
                )
                .values(
                    alert_sent=True,
                    alert_sent_at=now_tx2,
                    updated_by=current_user.id,
                )
            )
        else:
            notif_row.status = "failed"
            notif_row.error_code = (
                scrub_phone_numbers(send_result.error_code) or "PROVIDER_FAILURE"
            )[:64]
            notif_row.error_message = scrub_phone_numbers(send_result.error_message)
            notif_row.failed_at = now_tx2

        audit = AuditLog(
            institute_id=institute_id,
            actor_user_id=current_user.id,
            actor_role=current_user.role,
            entity_type="notification",
            entity_id=notif_row.id,
            action="NOTIFICATION_SEND",
            reason=f"marks_secured:{notif_row.status}",
            metadata_json={
                "template_type": "marks_secured",
                "context_key": context_key,
                "version": version,
                "recipient_last4": recipient_last4,
                "status": notif_row.status,
                "confirm_resend_manual": payload.confirm_resend_manual,
                "error_code": notif_row.error_code,
            },
            created_by=current_user.id,
            updated_by=current_user.id,
        )
        db2.add(audit)
        await db2.commit()
        await db2.refresh(notif_row)
        resp = _build_marks_send_response(notif_row)

    return resp, 201


async def send_marks_whatsapp_batch(
    *,
    current_user: User,
    payload: WhatsAppMarksBatchSendRequest,
    session_factory: SessionFactory | None = None,
) -> WhatsAppMarksBatchSendResponse:
    """Batch send automated marks_secured notifications for a Completed exam (API-074, EDGE-058, EDGE-059)."""
    settings = get_settings()
    institute_id = current_user.institute_id
    if institute_id is None:
        raise AppException(status_code=403, detail="Institute context required.", error_code="FORBIDDEN")

    if not is_whatsapp_automation_allowed(institute_id, settings):
        raise AppException(
            status_code=403,
            error_code="WHATSAPP_AUTOMATION_DISABLED",
            detail="WhatsApp automation is disabled for this institute.",
        )

    sf = session_factory or get_session_factory()
    now_check = _now_utc()

    async with sf() as db_init:
        exam_res = await db_init.execute(
            select(Exam).where(Exam.id == payload.exam_id, Exam.institute_id == institute_id)
        )
        exam = exam_res.scalar_one_or_none()
        if exam is None:
            raise AppException(
                status_code=404,
                error_code="EXAM_NOT_FOUND",
                detail="Exam not found.",
            )

        roster, scores_by_student, att_status_by_student, pending_count, is_completed = (
            await _compute_exam_completion_state(db_init, institute_id=institute_id, exam=exam)
        )
        # Exam-level completion check runs FIRST (including subsets and retry_failed_only)
        if not is_completed:
            raise AppException(
                status_code=422,
                error_code="EXAM_NOT_COMPLETE",
                detail=f"Complete the test first ({pending_count} pending score(s)).",
            )

        if payload.student_ids is not None:
            allowed_ids = set(payload.student_ids)
            if not allowed_ids:
                return WhatsAppMarksBatchSendResponse(
                    total_eligible=0,
                    sent_count=0,
                    skipped_count=0,
                    failed_count=0,
                    remaining_count=0,
                    circuit_breaker_tripped=False,
                    results=[],
                )
            roster = [s for s in roster if s.id in allowed_ids]

        all_nl_res = await db_init.execute(
            select(NotificationLog).where(
                NotificationLog.institute_id == institute_id,
                NotificationLog.exam_id == exam.id,
                NotificationLog.template_type == "marks_secured",
            )
        )
        rows_by_student: dict[UUID, list[NotificationLog]] = {}
        attempted_by_idem: dict[str, NotificationLog] = {}
        for nl in all_nl_res.scalars().all():
            rows_by_student.setdefault(nl.student_id, []).append(nl)
            if not _is_stale_queued(nl, now_check):
                attempted_by_idem[nl.idempotency_key] = nl

        max_marks = exam.max_marks

    results: list[WhatsAppMarksBatchResultItem] = []
    sendable: list[tuple[UUID, str]] = []  # (student_id, student_code)
    skipped_count = 0
    total_eligible = 0

    for stu in roster:
        sc = scores_by_student.get(stu.id)
        stu_rows = rows_by_student.get(stu.id, [])
        latest_row = _latest_row_for_student(stu_rows)
        latest_accepted = _latest_accepted_for_student(stu_rows)
        att_status = att_status_by_student.get(stu.id)

        if payload.retry_failed_only:
            if latest_row is None or latest_row.status != "failed":
                continue

        total_eligible += 1
        derived_key = f"{payload.idempotency_key}:{stu.id}"
        existing_idem = attempted_by_idem.get(derived_key)

        fresh_queued = next(
            (r for r in stu_rows if r.status == "queued" and not _is_stale_queued(r, now_check)),
            None,
        )
        if fresh_queued is not None:
            skipped_count += 1
            results.append(
                WhatsAppMarksBatchResultItem(
                    student_id=stu.id,
                    student_code=stu.student_code,
                    status="skipped",
                    reason="IN_PROGRESS",
                    notification_id=fresh_queued.id,
                )
            )
            continue

        if existing_idem is not None:
            skipped_count += 1
            results.append(
                WhatsAppMarksBatchResultItem(
                    student_id=stu.id,
                    student_code=stu.student_code,
                    status="skipped",
                    reason="ALREADY_ATTEMPTED_WITH_KEY",
                    notification_id=existing_idem.id,
                )
            )
            continue

        if sc is None:
            skipped_count += 1
            results.append(
                WhatsAppMarksBatchResultItem(
                    student_id=stu.id,
                    student_code=stu.student_code,
                    status="skipped",
                    reason="EXAM_SCORE_NOT_FOUND",
                    notification_id=None,
                )
            )
            continue

        if att_status == "Absent" and sc.is_absent and not payload.include_attendance_absent:
            skipped_count += 1
            results.append(
                WhatsAppMarksBatchResultItem(
                    student_id=stu.id,
                    student_code=stu.student_code,
                    status="skipped",
                    reason="STUDENT_ATTENDANCE_ABSENT",
                    notification_id=None,
                )
            )
            continue

        current_result_text = format_source_result_text(
            is_absent=sc.is_absent,
            marks_obtained=sc.marks_obtained,
            max_marks=max_marks,
        )
        if latest_accepted is not None and not _can_resend_new_version(
            latest_accepted=latest_accepted,
            score_updated_at=_ensure_utc(sc.updated_at) or now_check,
            current_result_text=current_result_text,
        ):
            skipped_count += 1
            results.append(
                WhatsAppMarksBatchResultItem(
                    student_id=stu.id,
                    student_code=stu.student_code,
                    status="skipped",
                    reason="ALREADY_SENT",
                    notification_id=latest_accepted.id,
                )
            )
            continue

        has_failed_latest = latest_accepted is None and latest_row is not None and latest_row.status == "failed"
        if sc.alert_sent and latest_accepted is None and not has_failed_latest and not payload.confirm_resend_manual:
            skipped_count += 1
            results.append(
                WhatsAppMarksBatchResultItem(
                    student_id=stu.id,
                    student_code=stu.student_code,
                    status="skipped",
                    reason="MANUAL_ALERT_ALREADY_SENT",
                    notification_id=None,
                )
            )
            continue

        if not stu.whatsapp_opt_in:
            skipped_count += 1
            results.append(
                WhatsAppMarksBatchResultItem(
                    student_id=stu.id,
                    student_code=stu.student_code,
                    status="skipped",
                    reason="WHATSAPP_OPT_IN_REQUIRED",
                    notification_id=None,
                )
            )
            continue

        sendable.append((stu.id, stu.student_code))

    sliced = sendable[:BATCH_MAX_SENDABLE]
    deferred_count = max(0, len(sendable) - len(sliced))

    sem = asyncio.Semaphore(BATCH_CONCURRENCY)
    cb_lock = asyncio.Lock()
    consecutive_failures = 0
    circuit_breaker_tripped = False
    unattempted_count = 0
    sent_count = 0
    failed_count = 0
    send_results: list[WhatsAppMarksBatchResultItem] = []

    async def _dispatch_one(stu_id: UUID, stu_code: str) -> None:
        nonlocal consecutive_failures, circuit_breaker_tripped, unattempted_count
        nonlocal sent_count, failed_count, skipped_count

        async with sem:
            async with cb_lock:
                if circuit_breaker_tripped:
                    unattempted_count += 1
                    return

            derived_idem_key = f"{payload.idempotency_key}:{stu_id}"
            try:
                single_resp, _code = await send_marks_whatsapp(
                    current_user=current_user,
                    payload=WhatsAppMarksSendRequest(
                        exam_id=payload.exam_id,
                        student_id=stu_id,
                        idempotency_key=derived_idem_key,
                        include_attendance_absent=payload.include_attendance_absent,
                        confirm_resend_manual=payload.confirm_resend_manual,
                    ),
                    session_factory=sf,
                )
            except AppException as exc:
                async with cb_lock:
                    skipped_count += 1
                    send_results.append(
                        WhatsAppMarksBatchResultItem(
                            student_id=stu_id,
                            student_code=stu_code,
                            status="skipped",
                            reason=exc.error_code,
                            notification_id=None,
                        )
                    )
                return
            except Exception as exc:
                logger.error(
                    "Unexpected batch error template=marks_secured exc=%s",
                    type(exc).__name__,
                )
                async with cb_lock:
                    failed_count += 1
                    send_results.append(
                        WhatsAppMarksBatchResultItem(
                            student_id=stu_id,
                            student_code=stu_code,
                            status="failed",
                            reason="INTERNAL_ERROR",
                            notification_id=None,
                        )
                    )
                return

            async with cb_lock:
                if single_resp.status == "sent":
                    sent_count += 1
                    consecutive_failures = 0
                    send_results.append(
                        WhatsAppMarksBatchResultItem(
                            student_id=stu_id,
                            student_code=stu_code,
                            status="sent",
                            reason=None,
                            notification_id=single_resp.notification_id,
                        )
                    )
                elif single_resp.error_code == "STALE_QUEUED":
                    skipped_count += 1
                    send_results.append(
                        WhatsAppMarksBatchResultItem(
                            student_id=stu_id,
                            student_code=stu_code,
                            status="skipped",
                            reason="STALE_QUEUED",
                            notification_id=single_resp.notification_id,
                        )
                    )
                else:
                    failed_count += 1
                    consecutive_failures += 1
                    send_results.append(
                        WhatsAppMarksBatchResultItem(
                            student_id=stu_id,
                            student_code=stu_code,
                            status="failed",
                            reason=single_resp.error_code or "PROVIDER_FAILURE",
                            notification_id=single_resp.notification_id,
                        )
                    )
                    if consecutive_failures >= BATCH_CIRCUIT_BREAKER_THRESHOLD:
                        circuit_breaker_tripped = True

    await asyncio.gather(*(_dispatch_one(s_id, s_code) for s_id, s_code in sliced))

    results.extend(send_results)
    remaining_count = deferred_count + unattempted_count

    return WhatsAppMarksBatchSendResponse(
        total_eligible=total_eligible,
        sent_count=sent_count,
        skipped_count=skipped_count,
        failed_count=failed_count,
        remaining_count=remaining_count,
        circuit_breaker_tripped=circuit_breaker_tripped,
        results=results,
    )


async def get_exam_whatsapp_summary(
    db: AsyncSession,
    *,
    current_user: User,
    exam_id: UUID,
) -> WhatsAppExamSummaryResponse:
    """Return exam completion status and WhatsApp marks_secured send summary (API-078, EDGE-058)."""
    institute_id = current_user.institute_id
    if institute_id is None:
        raise AppException(status_code=403, detail="Institute context required.", error_code="FORBIDDEN")

    exam_res = await db.execute(
        select(Exam).where(Exam.id == exam_id, Exam.institute_id == institute_id)
    )
    exam = exam_res.scalar_one_or_none()
    if exam is None:
        raise AppException(
            status_code=404,
            error_code="EXAM_NOT_FOUND",
            detail="Exam not found.",
        )

    roster, scores_by_student, att_status_by_student, pending_count, is_completed = (
        await _compute_exam_completion_state(db, institute_id=institute_id, exam=exam)
    )

    nl_res = await db.execute(
        select(NotificationLog).where(
            NotificationLog.institute_id == institute_id,
            NotificationLog.exam_id == exam.id,
            NotificationLog.template_type == "marks_secured",
        )
    )
    all_rows = list(nl_res.scalars().all())
    rows_by_student: dict[UUID, list[NotificationLog]] = {}
    for nl in all_rows:
        rows_by_student.setdefault(nl.student_id, []).append(nl)

    sent_student_ids: set[UUID] = set()
    last_sent_at: datetime | None = None
    for nl in all_rows:
        if nl.status in _ACCEPTED_STATUSES:
            sent_student_ids.add(nl.student_id)
            if nl.sent_at is not None:
                if last_sent_at is None or nl.sent_at > last_sent_at:
                    last_sent_at = nl.sent_at

    by_status = {"queued": 0, "sent": 0, "delivered": 0, "read": 0, "failed": 0}
    failed_count = 0
    for stu_rows in rows_by_student.values():
        latest = _latest_row_for_student(stu_rows)
        if latest is None:
            continue
        if latest.status in by_status:
            by_status[latest.status] += 1
        if latest.status == "failed":
            failed_count += 1

    skipped_count = 0
    for stu in roster:
        sc = scores_by_student.get(stu.id)
        att_status = att_status_by_student.get(stu.id)
        is_att_absent_and_exam_absent = (
            att_status == "Absent" and sc is not None and sc.is_absent
        )
        if (not stu.whatsapp_opt_in) or is_att_absent_and_exam_absent:
            skipped_count += 1

    return WhatsAppExamSummaryResponse(
        exam_id=exam.id,
        is_completed=is_completed,
        pending_score_count=pending_count,
        total_students=len(roster),
        sent_count=len(sent_student_ids),
        failed_count=failed_count,
        skipped_count=skipped_count,
        last_sent_at=last_sent_at,
        by_status=ExamNotificationByStatus(**by_status),
    )

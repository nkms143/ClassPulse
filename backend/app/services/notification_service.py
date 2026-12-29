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

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import get_session_factory
from app.core.exceptions import AppException
from app.core.utils import IST, today_ist
from app.models.attendance import Attendance
from app.models.audit_log import AuditLog
from app.models.batch import Batch
from app.models.fee_head import FeeHead
from app.models.fee_receipt import FeeReceipt
from app.models.institute import Institute
from app.models.notification_log import NotificationLog
from app.models.student import Student
from app.models.user import User
from app.schemas.notification import (
    Msg91WebhookResponse,
    NotificationLogListItem,
    NotificationLogListResponse,
    WhatsAppAbsentBatchResultItem,
    WhatsAppAbsentBatchSendRequest,
    WhatsAppAbsentBatchSendResponse,
    WhatsAppAbsentSendRequest,
    WhatsAppAbsentSendResponse,
    WhatsAppFeeReceiptSendRequest,
    WhatsAppFeeReceiptSendResponse,
)
from app.services.whatsapp_service import (
    Msg91SendResult,
    get_msg91_client,
    is_whatsapp_automation_allowed,
    normalize_recipient_e164_digits,
    render_absent_inform_variables,
    render_fee_receipt_variables,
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
        match = re.search(r"\b(131021|131026|131048|131049)\b", scrubbed_reason or "")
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

    direction = payload.get("direction")
    if direction == 0 or str(direction) == "0":
        return Msg91WebhookResponse(status="ignored")

    provider_msg_id = (
        payload.get("requestId")
        or payload.get("request_id")
        or payload.get("uuid")
        or payload.get("message_uuid")
    )
    if not provider_msg_id or not str(provider_msg_id).strip():
        return Msg91WebhookResponse(status="ignored")
    provider_msg_id_str = str(provider_msg_id).strip()

    raw_event = payload.get("eventName") or payload.get("status")
    event_key = str(raw_event).strip().lower() if raw_event is not None else ""
    now_utc = _now_utc()
    event_at = _parse_provider_timestamp(
        payload.get("ts") if payload.get("ts") is not None else payload.get("requestedAt"),
        now_utc,
    )

    notif_res = await db.execute(
        select(NotificationLog).where(
            NotificationLog.provider == "msg91",
            NotificationLog.provider_message_id == provider_msg_id_str,
        )
    )
    notif = notif_res.scalar_one_or_none()
    if notif is None:
        return Msg91WebhookResponse(status="ignored")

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
        attempted_by_idem: dict[str, NotificationLog] = {}
        if context_keys:
            nl_res = await db_init.execute(
                select(NotificationLog).where(
                    NotificationLog.institute_id == institute_id,
                    NotificationLog.template_type == "absent_inform",
                    NotificationLog.context_key.in_(context_keys),
                    NotificationLog.status.in_(("queued", "sent", "delivered", "read")),
                )
            )
            for nl in nl_res.scalars().all():
                if not _is_stale_queued(nl, now_check):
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

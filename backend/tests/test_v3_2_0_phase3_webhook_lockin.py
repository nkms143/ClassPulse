"""ClassPulse v3.2.0 — Phase 3 webhook & retry lock-in tests (sanitized fixtures, ZERO real PII)."""

from __future__ import annotations

import os
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlparse, urlunparse
from uuid import uuid4

import httpx
import pytest
from dotenv import load_dotenv
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import get_settings
from app.core.database import get_db
from app.core.exceptions import AppException
from app.core.utils import today_ist
from app.main import app
from app.models.attendance import Attendance
from app.models.batch import Batch
from app.models.exam import Exam
from app.models.exam_score import ExamScore
from app.models.institute import Institute
from app.models.notification_log import NotificationLog
from app.models.student import Student
from app.models.user import User
from app.schemas.notification import (
    WhatsAppAbsentBatchSendRequest,
    WhatsAppAbsentSendRequest,
    WhatsAppMarksBatchSendRequest,
    WhatsAppMarksSendRequest,
)
from app.services.notification_service import (
    _normalize_failure_reason,
    send_absent_whatsapp,
    send_absent_whatsapp_batch,
    send_marks_whatsapp,
    send_marks_whatsapp_batch,
)
from app.services.whatsapp_service import Msg91SendResult, set_msg91_client_override


@pytest.fixture(autouse=True)
def _block_msg91_network(monkeypatch):
    orig_post = httpx.AsyncClient.post

    async def guarded_post(self, url, *args, **kwargs):
        if "control.msg91.com" in str(url):
            raise AssertionError(f"Blocked real network call to MSG91: {url}")
        return await orig_post(self, url, *args, **kwargs)

    monkeypatch.setattr(httpx.AsyncClient, "post", guarded_post)
    yield
    set_msg91_client_override(None)


def _scratch_async_url() -> str | None:
    env_path = Path(__file__).resolve().parents[1] / ".env"
    load_dotenv(env_path)
    raw = os.getenv("DATABASE_URL", "")
    if not raw:
        return None
    p = urlparse(raw)
    if p.hostname not in ("localhost", "127.0.0.1"):
        return None
    return urlunparse(p._replace(scheme="postgresql+asyncpg", path="/classpulse_slice2a_scratch"))


@pytest.mark.parametrize(
    "reason,expected_code",
    [
        ("template name (bad_tmpl) does not exist in en", "TEMPLATE_NOT_FOUND"),
        ("131026: Message undeliverable", "WA_131026"),
        ("131056: Pair rate limit hit", "WA_131056"),
        ("132000: Template param count mismatch", "WA_132000"),
        ("80007: Rate limit issues", "WA_80007"),
        ("368: Temporarily blocked", "WA_368"),
        ("131026 Message undeliverable", "WA_131026"),
        ("Error 131026: Message undeliverable", "WA_131026"),
        ("step 190 failed", "PROVIDER_FAILURE"),
        ("error code 368 seen", "PROVIDER_FAILURE"),
        ("1900: Not a known WA code", "PROVIDER_FAILURE"),
    ],
)
def test_normalize_failure_reason_live_codes(reason: str, expected_code: str):
    code, msg = _normalize_failure_reason(reason, None)
    assert code == expected_code
    assert msg


@pytest.mark.asyncio
async def test_phase3_live_shape_webhooks_and_retry_after_async_failure(monkeypatch):
    url = _scratch_async_url()
    if url is None:
        pytest.skip("No local scratch DB URL available")

    engine = create_async_engine(url, pool_size=5, max_overflow=0)
    sf = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    inst_id = uuid4()
    batch_id = uuid4()
    now = datetime.now(timezone.utc)
    today = today_ist()

    async with sf() as s:
        inst = Institute(
            id=inst_id,
            institute_name="Phase3 LockIn Academy",
            address="Test Road",
            phone="9100000000",
            upi_id="lockin@upi",
            plan_status="Active",
            is_active=True,
            institute_type="tuition",
            created_at=now,
            updated_at=now,
        )
        s.add(inst)
        await s.flush()

        admin = User(
            id=uuid4(),
            institute_id=inst_id,
            full_name="LockIn Admin",
            email=f"lockin-{uuid4().hex[:6]}@scratch.local",
            password_hash="$2b$12$dummyhashdummyhashdummyhashdummyhashdummyhashdummyhash",
            role="admin",
            is_active=True,
            token_version=1,
            created_at=now,
            updated_at=now,
        )
        s.add(admin)
        await s.flush()

        batch = Batch(
            id=batch_id,
            institute_id=inst_id,
            batch_name=f"P3Batch-{uuid4().hex[:6]}",
            academic_year="2026-27",
            default_monthly_fee=Decimal("1000.00"),
            is_active=True,
            created_by=admin.id,
            updated_by=admin.id,
            created_at=now,
            updated_at=now,
        )
        s.add(batch)
        await s.flush()

        def _mk_stu(code: str, phone: str) -> Student:
            return Student(
                id=uuid4(),
                institute_id=inst_id,
                student_code=code,
                full_name=f"Stu {code}",
                normalized_full_name=f"stu {code.lower()}",
                parent_name=f"Par {code}",
                parent_whatsapp=phone,
                batch_id=batch_id,
                monthly_fee_amount=Decimal("1000.00"),
                billing_cycle_day=5,
                enrollment_date=date(2026, 4, 1),
                status="Active",
                whatsapp_opt_in=True,
                whatsapp_opt_in_at=now,
                whatsapp_opt_in_by=admin.id,
                whatsapp_opt_in_source="paper_form",
                created_by=admin.id,
                updated_by=admin.id,
                created_at=now,
                updated_at=now,
            )

        stu_auto = _mk_stu(f"P3A-{uuid4().hex[:4]}", "9100003233")
        stu_manual = _mk_stu(f"P3M-{uuid4().hex[:4]}", "9100004444")
        stu_tmpl = _mk_stu(f"P3T-{uuid4().hex[:4]}", "9100005555")
        for st in (stu_auto, stu_manual, stu_tmpl):
            s.add(st)
            await s.flush()

        att_auto = Attendance(
            id=uuid4(),
            institute_id=inst_id,
            attendance_code=f"ATT-A-{uuid4().hex[:4]}",
            attendance_date=today,
            batch_id=batch_id,
            student_id=stu_auto.id,
            status="Absent",
            alert_sent=False,
            marked_by=admin.id,
            created_by=admin.id,
            updated_by=admin.id,
            created_at=now,
            updated_at=now,
        )
        att_manual = Attendance(
            id=uuid4(),
            institute_id=inst_id,
            attendance_code=f"ATT-M-{uuid4().hex[:4]}",
            attendance_date=today,
            batch_id=batch_id,
            student_id=stu_manual.id,
            status="Absent",
            alert_sent=True,
            alert_sent_at=now,
            marked_by=admin.id,
            created_by=admin.id,
            updated_by=admin.id,
            created_at=now,
            updated_at=now,
        )
        att_tmpl = Attendance(
            id=uuid4(),
            institute_id=inst_id,
            attendance_code=f"ATT-T-{uuid4().hex[:4]}",
            attendance_date=today,
            batch_id=batch_id,
            student_id=stu_tmpl.id,
            status="Absent",
            alert_sent=False,
            marked_by=admin.id,
            created_by=admin.id,
            updated_by=admin.id,
            created_at=now,
            updated_at=now,
        )
        s.add_all([att_auto, att_manual, att_tmpl])
        await s.flush()

        exam = Exam(
            id=uuid4(),
            institute_id=inst_id,
            batch_id=batch_id,
            exam_name="LockIn Test",
            exam_date=today,
            max_marks=Decimal("50.00"),
            created_by=admin.id,
            updated_by=admin.id,
            created_at=now,
            updated_at=now,
        )
        s.add(exam)
        await s.flush()

        sc_auto = ExamScore(
            id=uuid4(),
            institute_id=inst_id,
            exam_id=exam.id,
            student_id=stu_auto.id,
            marks_obtained=Decimal("45.00"),
            is_absent=False,
            alert_sent=False,
            created_by=admin.id,
            updated_by=admin.id,
            created_at=now,
            updated_at=now,
        )
        sc_manual = ExamScore(
            id=uuid4(),
            institute_id=inst_id,
            exam_id=exam.id,
            student_id=stu_manual.id,
            marks_obtained=Decimal("42.00"),
            is_absent=False,
            alert_sent=True,
            alert_sent_at=now,
            created_by=admin.id,
            updated_by=admin.id,
            created_at=now,
            updated_at=now,
        )
        sc_tmpl = ExamScore(
            id=uuid4(),
            institute_id=inst_id,
            exam_id=exam.id,
            student_id=stu_tmpl.id,
            marks_obtained=Decimal("40.00"),
            is_absent=False,
            alert_sent=False,
            created_by=admin.id,
            updated_by=admin.id,
            created_at=now,
            updated_at=now,
        )
        s.add_all([sc_auto, sc_manual, sc_tmpl])
        await s.commit()

    monkeypatch.setenv("WHATSAPP_AUTOMATION_ENABLED", "true")
    monkeypatch.setenv("WHATSAPP_PILOT_INSTITUTE_IDS", str(inst_id))
    monkeypatch.setenv("MSG91_WEBHOOK_SECRET", "phase3-test-secret")
    get_settings.cache_clear()

    async def _get_scratch_db():
        async with sf() as session:
            yield session

    app.dependency_overrides[get_db] = _get_scratch_db
    wh_headers = {"X-MSG91-Webhook-Secret": "phase3-test-secret"}

    class _FakeMsg91:
        def __init__(self, prefix: str):
            self.prefix = prefix
            self.count = 0

        async def send_template(self, **kwargs):
            self.count += 1
            return Msg91SendResult(accepted=True, provider_message_id=f"{self.prefix}-{self.count}-{uuid4().hex[:8]}")

    try:
        # 1. Initial automated sends succeed synchronously (sets alert_sent=True)
        set_msg91_client_override(_FakeMsg91("abs"))
        r_abs_auto, _ = await send_absent_whatsapp(
            current_user=admin,
            payload=WhatsAppAbsentSendRequest(attendance_id=att_auto.id, idempotency_key=f"p3a1-{uuid4().hex[:6]}"),
            session_factory=sf,
        )
        r_abs_tmpl, _ = await send_absent_whatsapp(
            current_user=admin,
            payload=WhatsAppAbsentSendRequest(attendance_id=att_tmpl.id, idempotency_key=f"p3t1-{uuid4().hex[:6]}"),
            session_factory=sf,
        )
        r_mk_auto, _ = await send_marks_whatsapp(
            current_user=admin,
            payload=WhatsAppMarksSendRequest(exam_id=exam.id, student_id=stu_auto.id, idempotency_key=f"p3ma1-{uuid4().hex[:6]}"),
            session_factory=sf,
        )

        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # 2. Inbound reply omitting direction/eventName/requestId -> 200 ignored
            r_in = await client.post(
                "/api/v1/webhooks/msg91/whatsapp",
                headers=wh_headers,
                json={
                    "requestId": "",
                    "messageType": "text",
                    "contentType": "text",
                    "text": "Ok",
                    "customerNumber": "910000003233",
                    "ts": "2026-12-29T16:35:29+05:30",
                },
            )
            assert r_in.status_code == 200 and r_in.json() == {"status": "ignored"}

            # 2b. Payloads with only uuid / message_uuid (no requestId / request_id) must be ignored
            for fallback_key in ("uuid", "message_uuid"):
                r_no_req = await client.post(
                    "/api/v1/webhooks/msg91/whatsapp",
                    headers=wh_headers,
                    json={
                        fallback_key: r_abs_auto.provider_message_id,
                        "eventName": "failed",
                        "direction": "1",
                        "reason": "131026: Message undeliverable",
                    },
                )
                assert r_no_req.status_code == 200 and r_no_req.json() == {"status": "ignored"}

            # 3. Live-shape sent -> delivered -> read with statusUpdatedAt preferred & duplicate idempotency
            #    Use r_abs_auto for failure (131026), r_abs_tmpl for TEMPLATE_NOT_FOUND, r_mk_auto for 131026
            r_f1 = await client.post(
                "/api/v1/webhooks/msg91/whatsapp",
                headers=wh_headers,
                json={
                    "requestId": r_abs_auto.provider_message_id,
                    "eventName": "failed",
                    "statusCode": "2",
                    "direction": "1",
                    "reason": "131026: Message undeliverable",
                    "statusUpdatedAt": "2026-12-29T16:33:34+05:30",
                    "ts": "2026-12-29T16:35:37+05:30",
                    "requestedAt": "2026-12-29T16:32:43+05:30",
                },
            )
            assert r_f1.status_code == 200 and r_f1.json() == {"status": "ok"}

            r_f2 = await client.post(
                "/api/v1/webhooks/msg91/whatsapp",
                headers=wh_headers,
                json={
                    "requestId": r_abs_tmpl.provider_message_id,
                    "eventName": "failed",
                    "statusCode": "",
                    "uuid": "undefined",
                    "direction": "1",
                    "reason": "template name (does_not_exist_probe) does not exist in en",
                    "statusUpdatedAt": "",
                    "ts": "2026-12-29T16:32:43+05:30",
                    "requestedAt": "2026-12-29T16:32:42+05:30",
                },
            )
            assert r_f2.status_code == 200 and r_f2.json() == {"status": "ok"}

            r_f3 = await client.post(
                "/api/v1/webhooks/msg91/whatsapp",
                headers=wh_headers,
                json={
                    "requestId": r_mk_auto.provider_message_id,
                    "eventName": "failed",
                    "statusCode": "2",
                    "direction": "1",
                    "reason": "131026: Message undeliverable",
                    "statusUpdatedAt": "2026-12-29T16:33:34+05:30",
                    "ts": "2026-12-29T16:35:37+05:30",
                },
            )
            assert r_f3.status_code == 200 and r_f3.json() == {"status": "ok"}

            # Verify error codes & statusUpdatedAt precedence / "" fallthrough
            async with sf() as s:
                n_auto = (await s.execute(select(NotificationLog).where(NotificationLog.id == r_abs_auto.notification_id))).scalar_one()
                n_tmpl = (await s.execute(select(NotificationLog).where(NotificationLog.id == r_abs_tmpl.notification_id))).scalar_one()
                assert n_auto.status == "failed" and n_auto.error_code == "WA_131026"
                assert n_auto.failed_at == datetime.fromisoformat("2026-12-29T16:33:34+05:30").astimezone(timezone.utc)
                assert n_tmpl.status == "failed" and n_tmpl.error_code == "TEMPLATE_NOT_FOUND"
                assert n_tmpl.failed_at == datetime.fromisoformat("2026-12-29T16:32:43+05:30").astimezone(timezone.utc)

            # Older event must NOT regress last_provider_event_at
            prev_last = n_auto.last_provider_event_at
            await client.post(
                "/api/v1/webhooks/msg91/whatsapp",
                headers=wh_headers,
                json={
                    "requestId": r_abs_auto.provider_message_id,
                    "eventName": "sent",
                    "statusCode": "3",
                    "direction": "1",
                    "statusUpdatedAt": "2026-12-29T16:30:00+05:30",
                },
            )
            async with sf() as s:
                n_auto_after = (await s.execute(select(NotificationLog).where(NotificationLog.id == r_abs_auto.notification_id))).scalar_one()
                assert n_auto_after.last_provider_event_at == prev_last

        # 4. Retry after async webhook failure SUCCEEDS without confirm_resend_manual!
        #    Pure manual alert_sent=True still returns 409 / skips MANUAL_ALERT_ALREADY_SENT.
        set_msg91_client_override(_FakeMsg91("retry"))

        # API-071 pure manual -> 409
        with pytest.raises(AppException) as e_man_abs:
            await send_absent_whatsapp(
                current_user=admin,
                payload=WhatsAppAbsentSendRequest(attendance_id=att_manual.id, idempotency_key=f"p3m-{uuid4().hex[:6]}"),
                session_factory=sf,
            )
        assert e_man_abs.value.status_code == 409 and e_man_abs.value.error_code == "MANUAL_ALERT_ALREADY_SENT"

        # API-071 webhook-failed -> 201 retry succeeds
        r_abs_retry, code_abs_retry = await send_absent_whatsapp(
            current_user=admin,
            payload=WhatsAppAbsentSendRequest(attendance_id=att_auto.id, idempotency_key=f"p3ar-{uuid4().hex[:6]}"),
            session_factory=sf,
        )
        assert code_abs_retry == 201 and r_abs_retry.status == "sent"

        # API-072 batch retries att_tmpl (webhook-failed) and skips att_manual (pure manual)
        b_abs = await send_absent_whatsapp_batch(
            current_user=admin,
            payload=WhatsAppAbsentBatchSendRequest(batch_id=batch_id, idempotency_key=f"p3ab-{uuid4().hex[:6]}"),
            session_factory=sf,
        )
        by_stu_abs = {r.student_id: r for r in b_abs.results}
        assert by_stu_abs[stu_tmpl.id].status == "sent"
        assert by_stu_abs[stu_manual.id].status == "skipped"
        assert by_stu_abs[stu_manual.id].reason == "MANUAL_ALERT_ALREADY_SENT"

        # API-073 pure manual -> 409
        with pytest.raises(AppException) as e_man_mk:
            await send_marks_whatsapp(
                current_user=admin,
                payload=WhatsAppMarksSendRequest(exam_id=exam.id, student_id=stu_manual.id, idempotency_key=f"p3mm-{uuid4().hex[:6]}"),
                session_factory=sf,
            )
        assert e_man_mk.value.status_code == 409 and e_man_mk.value.error_code == "MANUAL_ALERT_ALREADY_SENT"

        # API-074 retry_failed_only=True retries stu_auto (v1 webhook-failed) without confirm_resend_manual!
        b_mk = await send_marks_whatsapp_batch(
            current_user=admin,
            payload=WhatsAppMarksBatchSendRequest(
                exam_id=exam.id,
                idempotency_key=f"p3mb-{uuid4().hex[:6]}",
                retry_failed_only=True,
            ),
            session_factory=sf,
        )
        assert b_mk.total_eligible == 1
        assert b_mk.sent_count == 1
        assert b_mk.results[0].student_id == stu_auto.id
    finally:
        app.dependency_overrides.clear()
        await engine.dispose()
        get_settings.cache_clear()

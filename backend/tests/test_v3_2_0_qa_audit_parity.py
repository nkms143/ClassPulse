"""Independent QA & Schema Parity Audit Tests for ClassPulse v3.2.0 MSG91 WhatsApp Pilot.

Strictly blocks all real network calls to control.msg91.com.
Real PostgreSQL tests connect ONLY to local `classpulse_qa_scratch` on localhost/127.0.0.1.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any
from urllib.parse import urlparse, urlunparse
from uuid import UUID, uuid4

import httpx
import pytest
import yaml
from dotenv import load_dotenv
from httpx import ASGITransport, AsyncClient
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.core.exceptions import AppException
from app.core.dependencies import get_current_user
from app.core.utils import today_ist
from app.main import app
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
    WhatsAppAbsentBatchSendRequest,
    WhatsAppAbsentSendRequest,
    WhatsAppFeeReceiptSendRequest,
    WhatsAppMarksBatchSendRequest,
    WhatsAppMarksSendRequest,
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
from app.services.whatsapp_service import Msg91SendResult, set_msg91_client_override

REPO_ROOT = Path(__file__).resolve().parents[2]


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
    get_settings.cache_clear()


def _qa_scratch_async_url() -> str | None:
    env_path = Path(__file__).resolve().parents[1] / ".env"
    load_dotenv(env_path)
    raw = os.getenv("DATABASE_URL", "")
    if not raw:
        return None
    p = urlparse(raw)
    if p.hostname not in ("localhost", "127.0.0.1"):
        return None
    return urlunparse(p._replace(scheme="postgresql+asyncpg", path="/classpulse_qa_scratch"))


def _make_fake_user(role: str, institute_id: UUID | None) -> User:
    now = datetime.now(timezone.utc)
    return User(
        id=uuid4(),
        institute_id=institute_id,
        full_name=f"QA {role}",
        email=f"qa-{role}-{uuid4().hex[:6]}@local.test",
        password_hash="$2b$12$dummyhashdummyhashdummyhashdummyhashdummyhashdummyhash",
        role=role,
        is_active=True,
        token_version=1,
        created_at=now,
        updated_at=now,
    )


def test_config_default_disabled_and_no_logger_exception_in_send_paths():
    assert Settings.model_fields["WHATSAPP_AUTOMATION_ENABLED"].default is False
    for rel in (
        "backend/app/services/notification_service.py",
        "backend/app/services/whatsapp_service.py",
        "backend/app/routers/notifications.py",
    ):
        text = (REPO_ROOT / rel).read_text(encoding="utf-8")
        assert "logger.exception(" not in text, f"Forbidden logger.exception in {rel}"


def test_requirements_and_contract_traceability_and_no_feature_c():
    reqs = json.loads((REPO_ROOT / "01_requirements.json").read_text(encoding="utf-8"))
    contract = yaml.safe_load((REPO_ROOT / "02_system_contract.yaml").read_text(encoding="utf-8"))

    def collect_ids(obj: Any, prefix: str) -> list[str]:
        out: list[str] = []
        if isinstance(obj, dict):
            for k, v in obj.items():
                if k == "id" and isinstance(v, str) and v.startswith(prefix):
                    out.append(v)
                out.extend(collect_ids(v, prefix))
        elif isinstance(obj, list):
            for item in obj:
                out.extend(collect_ids(item, prefix))
        return out

    req_ids = collect_ids(reqs, "REQ-")
    edge_ids = collect_ids(reqs, "EDGE-")
    assert sorted(req_ids) == [f"REQ-{i:03d}" for i in range(1, 31)]
    assert sorted(edge_ids) == [f"EDGE-{i:03d}" for i in range(1, 67)]

    rt_blob = json.dumps(contract["requirements_traceability"])
    for i in range(1, 31):
        assert f"REQ-{i:03d}" in rt_blob
    for i in range(1, 67):
        assert f"EDGE-{i:03d}" in rt_blob

    forbidden = {"can_enter_marks", "closed_at", "closed_by"}
    assert forbidden.isdisjoint({c.name for c in Exam.__table__.columns})
    assert forbidden.isdisjoint({c.name for c in ExamScore.__table__.columns})

    oas = app.openapi()
    assert "/api/v1/auth/login" in oas["paths"]
    assert "post" in oas["paths"]["/api/v1/auth/login"]
    sa_item_props = oas["components"]["schemas"]["SuperAdminInstituteItem"]["properties"]
    assert "institute_type" in sa_item_props
    ts_api = (REPO_ROOT / "frontend/src/types/api.ts").read_text(encoding="utf-8")
    assert re.search(r"interface SuperAdminInstituteItem\s*\{[^}]*institute_type\s*:", ts_api, re.S)


def test_skip_reason_parity_contract_backend_frontend():
    contract_text = (REPO_ROOT / "02_system_contract.yaml").read_text(encoding="utf-8")
    svc_text = (REPO_ROOT / "backend/app/services/notification_service.py").read_text(encoding="utf-8")
    marks_tsx = (REPO_ROOT / "frontend/src/pages/TestsAndMarksPage.tsx").read_text(encoding="utf-8")
    errors_ts = (REPO_ROOT / "frontend/src/utils/errors.ts").read_text(encoding="utf-8")

    for code in (
        "STUDENT_ATTENDANCE_ABSENT",
        "IN_PROGRESS",
        "NOTIFICATION_IN_PROGRESS",
        "STALE_QUEUED",
        "INTERNAL_ERROR",
        "MANUAL_ALERT_ALREADY_SENT",
    ):
        assert code in contract_text, f"{code} missing in contract"
        assert code in svc_text, f"{code} missing in notification_service.py"
        assert code in marks_tsx, f"{code} missing in TestsAndMarksPage.tsx"

    for code in ("STUDENT_ATTENDANCE_ABSENT", "NOTIFICATION_IN_PROGRESS", "STALE_QUEUED", "MANUAL_ALERT_ALREADY_SENT"):
        assert code in errors_ts, f"{code} missing in errors.ts"


@pytest.mark.asyncio
async def test_api_002_allowlist_non_leakage_two_uuids(monkeypatch):
    pilot_a = uuid4()
    pilot_b = uuid4()
    non_pilot = uuid4()
    allowlist_csv = f"{pilot_a},{pilot_b}"

    monkeypatch.setenv("WHATSAPP_AUTOMATION_ENABLED", "true")
    monkeypatch.setenv("WHATSAPP_PILOT_INSTITUTE_IDS", allowlist_csv)
    monkeypatch.setenv("WHATSAPP_OPERATOR_RECEIPT_WINDOW_DAYS", "3")
    get_settings.cache_clear()

    cases = [
        ("admin", pilot_a, True, None),
        ("operator", pilot_a, True, 3),
        ("viewer", pilot_a, True, None),
        ("admin", non_pilot, False, None),
        ("operator", non_pilot, False, None),
        ("super_admin", None, False, None),
    ]

    class _FakeDb:
        async def execute(self, stmt):
            class _Res:
                def scalar_one_or_none(self):
                    return None
            return _Res()

    async def _fake_db_dep():
        yield _FakeDb()

    app.dependency_overrides[get_db] = _fake_db_dep
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            for role, inst_id, expected_enabled, expected_window in cases:
                user = _make_fake_user(role, inst_id)
                app.dependency_overrides[get_current_user] = lambda u=user: u
                resp = await client.get("/api/v1/auth/me")
                assert resp.status_code == 200
                raw_text = resp.text
                # Allowlist must never leak in response body
                assert str(pilot_b) not in raw_text
                if inst_id != pilot_a:
                    assert str(pilot_a) not in raw_text
                assert "pilot_institute_ids" not in raw_text.lower()
                data = resp.json()
                assert data["whatsapp_automation_enabled"] is expected_enabled
                assert data["whatsapp_operator_receipt_window_days"] == expected_window
    finally:
        app.dependency_overrides.clear()


async def _seed_qa_inst(
    sf: async_sessionmaker[AsyncSession],
    label: str,
    phone: str = "9876543210",
    alert_sent: bool = False,
) -> dict[str, Any]:
    inst_id = uuid4()
    batch_id = uuid4()
    now = datetime.now(timezone.utc)
    today = today_ist()

    async with sf() as s:
        inst = Institute(
            id=inst_id,
            institute_name=f"QA {label} Inst",
            address="QA Road",
            phone=phone,
            upi_id=f"{label.lower()}@upi",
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
            full_name=f"QA {label} Admin",
            email=f"qa-admin-{label.lower()}-{uuid4().hex[:6]}@scratch.local",
            password_hash="$2b$12$dummyhashdummyhashdummyhashdummyhashdummyhashdummyhash",
            role="admin",
            is_active=True,
            token_version=1,
            created_at=now,
            updated_at=now,
        )
        operator = User(
            id=uuid4(),
            institute_id=inst_id,
            full_name=f"QA {label} Operator",
            email=f"qa-op-{label.lower()}-{uuid4().hex[:6]}@scratch.local",
            password_hash="$2b$12$dummyhashdummyhashdummyhashdummyhashdummyhashdummyhash",
            role="operator",
            is_active=True,
            token_version=1,
            created_at=now,
            updated_at=now,
        )
        s.add_all([admin, operator])
        await s.flush()

        batch = Batch(
            id=batch_id,
            institute_id=inst_id,
            batch_name=f"QAB-{label}-{uuid4().hex[:6]}",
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

        head = FeeHead(
            id=uuid4(),
            institute_id=inst_id,
            head_name="Tuition Fee",
            default_amount=Decimal("1000.00"),
            is_monthly=True,
            is_system_default=True,
            is_active=True,
            created_by=admin.id,
            updated_by=admin.id,
            created_at=now,
            updated_at=now,
        )
        s.add(head)
        await s.flush()

        stu = Student(
            id=uuid4(),
            institute_id=inst_id,
            student_code=f"QA-{label}-{uuid4().hex[:6].upper()}",
            full_name=f"Student {label}",
            normalized_full_name=f"student {label.lower()}",
            parent_name=f"Parent {label}",
            parent_whatsapp=phone,
            batch_id=batch_id,
            monthly_fee_amount=Decimal("1000.00"),
            billing_cycle_day=1,
            enrollment_date=today - timedelta(days=30),
            status="Active",
            whatsapp_opt_in=True,
            whatsapp_opt_in_at=now,
            whatsapp_opt_in_by=admin.id,
            whatsapp_opt_in_source="admission_form",
            created_by=admin.id,
            updated_by=admin.id,
            created_at=now,
            updated_at=now,
        )
        s.add(stu)
        await s.flush()

        att = Attendance(
            id=uuid4(),
            institute_id=inst_id,
            attendance_code=f"ATT-{uuid4().hex[:8]}",
            batch_id=batch_id,
            student_id=stu.id,
            attendance_date=today,
            status="Absent",
            marked_by=admin.id,
            alert_sent=alert_sent,
            alert_sent_at=now if alert_sent else None,
            created_by=admin.id,
            updated_by=admin.id,
            created_at=now,
            updated_at=now,
        )
        exam = Exam(
            id=uuid4(),
            institute_id=inst_id,
            batch_id=batch_id,
            exam_name=f"Unit Test {label}",
            exam_date=today,
            max_marks=Decimal("50.00"),
            created_by=admin.id,
            updated_by=admin.id,
            created_at=now,
            updated_at=now,
        )
        s.add_all([att, exam])
        await s.flush()

        score = ExamScore(
            id=uuid4(),
            institute_id=inst_id,
            exam_id=exam.id,
            student_id=stu.id,
            marks_obtained=Decimal("42.00"),
            is_absent=False,
            alert_sent=alert_sent,
            alert_sent_at=now if alert_sent else None,
            created_by=admin.id,
            updated_by=admin.id,
            created_at=now,
            updated_at=now,
        )
        receipt = FeeReceipt(
            id=uuid4(),
            institute_id=inst_id,
            receipt_no=f"RCPT-{uuid4().hex[:8].upper()}",
            student_id=stu.id,
            batch_id=batch_id,
            fee_head_id=head.id,
            fee_month=today.strftime("%Y-%m"),
            amount_due=Decimal("1000.00"),
            amount_paid=Decimal("1000.00"),
            discount_amount=Decimal("0.00"),
            payment_mode="Cash",
            payment_date=today,
            status="Paid",
            idempotency_key=f"rcpt-idem-{uuid4().hex[:10]}",
            created_by=admin.id,
            updated_by=admin.id,
            created_at=now,
            updated_at=now,
        )
        s.add_all([score, receipt])
        await s.commit()

        return {
            "inst": inst,
            "admin": admin,
            "operator": operator,
            "batch": batch,
            "student": stu,
            "attendance": att,
            "exam": exam,
            "score": score,
            "receipt": receipt,
        }


async def _cleanup_qa_inst(sf: async_sessionmaker[AsyncSession], inst_id: UUID) -> None:
    async with sf() as s:
        await s.execute(delete(NotificationLog).where(NotificationLog.institute_id == inst_id))
        await s.execute(delete(AuditLog).where(AuditLog.institute_id == inst_id))
        await s.execute(delete(FeeReceipt).where(FeeReceipt.institute_id == inst_id))
        await s.execute(delete(ExamScore).where(ExamScore.institute_id == inst_id))
        await s.execute(delete(Exam).where(Exam.institute_id == inst_id))
        await s.execute(delete(Attendance).where(Attendance.institute_id == inst_id))
        await s.execute(delete(Student).where(Student.institute_id == inst_id))
        await s.execute(delete(FeeHead).where(FeeHead.institute_id == inst_id))
        await s.execute(delete(Batch).where(Batch.institute_id == inst_id))
        await s.execute(delete(User).where(User.institute_id == inst_id))
        await s.execute(delete(Institute).where(Institute.id == inst_id))
        await s.commit()


@pytest.mark.asyncio
async def test_api_071_concurrent_double_send_real_postgres(monkeypatch):
    url = _qa_scratch_async_url()
    if url is None:
        pytest.skip("No local classpulse_qa_scratch DB available")

    engine = create_async_engine(url, pool_size=6, max_overflow=4)
    sf = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    data = await _seed_qa_inst(sf, "CONC71")
    try:
        monkeypatch.setenv("WHATSAPP_AUTOMATION_ENABLED", "true")
        monkeypatch.setenv("WHATSAPP_PILOT_INSTITUTE_IDS", str(data["inst"].id))
        monkeypatch.setenv("MSG91_TEMPLATE_ABSENT_INFORM", "absent_tpl")
        get_settings.cache_clear()

        entered = asyncio.Event()
        release = asyncio.Event()
        call_count = 0

        class _SlowFakeMsg91:
            async def send_template(self, **kwargs):
                nonlocal call_count
                call_count += 1
                entered.set()
                await release.wait()
                return Msg91SendResult(accepted=True, provider_message_id=f"req-{uuid4().hex[:10]}")

        set_msg91_client_override(_SlowFakeMsg91())

        async def _call(idem: str):
            return await send_absent_whatsapp(
                payload=WhatsAppAbsentSendRequest(
                    attendance_id=data["attendance"].id,
                    idempotency_key=idem,
                ),
                current_user=data["admin"],
                session_factory=sf,
            )

        t1 = asyncio.create_task(_call(f"conc-a-{uuid4().hex[:8]}"))
        await entered.wait()
        # Fire second send with a DIFFERENT idempotency key while first is in-flight HTTP
        with pytest.raises(AppException) as exc_info:
            await _call(f"conc-b-{uuid4().hex[:8]}")
        assert exc_info.value.status_code == 409
        assert exc_info.value.error_code in ("NOTIFICATION_IN_PROGRESS", "NOTIFICATION_ALREADY_SENT")
        release.set()
        res, status_code = await t1
        assert status_code == 201
        assert res.status == "sent"
        assert call_count == 1
    finally:
        await _cleanup_qa_inst(sf, data["inst"].id)
        await engine.dispose()


@pytest.mark.asyncio
async def test_api_073_concurrent_double_send_real_postgres(monkeypatch):
    url = _qa_scratch_async_url()
    if url is None:
        pytest.skip("No local classpulse_qa_scratch DB available")

    engine = create_async_engine(url, pool_size=6, max_overflow=4)
    sf = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    data = await _seed_qa_inst(sf, "CONC73")
    try:
        monkeypatch.setenv("WHATSAPP_AUTOMATION_ENABLED", "true")
        monkeypatch.setenv("WHATSAPP_PILOT_INSTITUTE_IDS", str(data["inst"].id))
        monkeypatch.setenv("MSG91_TEMPLATE_MARKS_SECURED", "marks_tpl")
        get_settings.cache_clear()

        entered = asyncio.Event()
        release = asyncio.Event()
        call_count = 0

        class _SlowFakeMsg91:
            async def send_template(self, **kwargs):
                nonlocal call_count
                call_count += 1
                entered.set()
                await release.wait()
                return Msg91SendResult(accepted=True, provider_message_id=f"req-{uuid4().hex[:10]}")

        set_msg91_client_override(_SlowFakeMsg91())

        async def _call(idem: str):
            return await send_marks_whatsapp(
                payload=WhatsAppMarksSendRequest(
                    exam_id=data["exam"].id,
                    student_id=data["student"].id,
                    idempotency_key=idem,
                ),
                current_user=data["admin"],
                session_factory=sf,
            )

        t1 = asyncio.create_task(_call(f"concm-a-{uuid4().hex[:8]}"))
        await entered.wait()
        with pytest.raises(AppException) as exc_info:
            await _call(f"concm-b-{uuid4().hex[:8]}")
        assert exc_info.value.status_code == 409
        assert exc_info.value.error_code in ("NOTIFICATION_IN_PROGRESS", "NOTIFICATION_ALREADY_SENT")
        release.set()
        res, status_code = await t1
        assert status_code == 201
        assert res.status == "sent"
        assert call_count == 1
    finally:
        await _cleanup_qa_inst(sf, data["inst"].id)
        await engine.dispose()


@pytest.mark.asyncio
async def test_multitenant_isolation_and_pii_hygiene_real_postgres(monkeypatch):
    url = _qa_scratch_async_url()
    if url is None:
        pytest.skip("No local classpulse_qa_scratch DB available")

    engine = create_async_engine(url, pool_size=6, max_overflow=4)
    sf = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    inst_a = await _seed_qa_inst(sf, "ISOA", phone="9111111111")
    inst_b = await _seed_qa_inst(sf, "ISOB", phone="9222222222")
    try:
        monkeypatch.setenv("WHATSAPP_AUTOMATION_ENABLED", "true")
        monkeypatch.setenv(
            "WHATSAPP_PILOT_INSTITUTE_IDS",
            f"{inst_a['inst'].id},{inst_b['inst'].id}",
        )
        monkeypatch.setenv("MSG91_TEMPLATE_ABSENT_INFORM", "absent_tpl")
        monkeypatch.setenv("MSG91_TEMPLATE_MARKS_SECURED", "marks_tpl")
        monkeypatch.setenv("MSG91_TEMPLATE_FEE_RECEIPT", "fee_tpl")
        get_settings.cache_clear()

        class _OkMsg91:
            async def send_template(self, **kwargs):
                return Msg91SendResult(accepted=True, provider_message_id=f"req-{uuid4().hex[:10]}")

        set_msg91_client_override(_OkMsg91())

        # Admin B sends a valid absent notification in Institute B
        b_resp, b_code = await send_absent_whatsapp(
            payload=WhatsAppAbsentSendRequest(
                attendance_id=inst_b["attendance"].id,
                idempotency_key=f"iso-b-{uuid4().hex[:8]}",
            ),
            current_user=inst_b["admin"],
            session_factory=sf,
        )
        assert b_code == 201 and b_resp.status == "sent"

        # Admin A must get 404 on every Institute B resource
        with pytest.raises(AppException) as e1:
            await send_absent_whatsapp(
                payload=WhatsAppAbsentSendRequest(
                    attendance_id=inst_b["attendance"].id,
                    idempotency_key=f"iso-xa-{uuid4().hex[:8]}",
                ),
                current_user=inst_a["admin"],
                session_factory=sf,
            )
        assert e1.value.status_code == 404

        with pytest.raises(AppException) as e2:
            await send_marks_whatsapp(
                payload=WhatsAppMarksSendRequest(
                    exam_id=inst_b["exam"].id,
                    student_id=inst_b["student"].id,
                    idempotency_key=f"iso-xm-{uuid4().hex[:8]}",
                ),
                current_user=inst_a["admin"],
                session_factory=sf,
            )
        assert e2.value.status_code == 404

        with pytest.raises(AppException) as e3:
            await send_fee_receipt_whatsapp(
                payload=WhatsAppFeeReceiptSendRequest(
                    receipt_id=inst_b["receipt"].id,
                    idempotency_key=f"iso-xr-{uuid4().hex[:8]}",
                ),
                current_user=inst_a["admin"],
                session_factory=sf,
            )
        assert e3.value.status_code == 404

        async with sf() as s:
            with pytest.raises(AppException) as e4:
                await get_exam_whatsapp_summary(s, exam_id=inst_b["exam"].id, current_user=inst_a["admin"])
            assert e4.value.status_code == 404

            # API-076 for Admin A must never return Institute B rows
            logs_a = await list_whatsapp_notifications(s, current_user=inst_a["admin"])
            assert logs_a.total == 0
            assert logs_a.items == []

            # API-076 for Admin B returns only last4, never raw phone
            logs_b = await list_whatsapp_notifications(s, current_user=inst_b["admin"])
            assert logs_b.total == 1
            assert "9222222222" not in logs_b.model_dump_json()
            assert logs_b.items[0].recipient_last4 == "2222"

            # Audit log metadata must never contain raw phone
            audits_b = (
                await s.execute(select(AuditLog).where(AuditLog.institute_id == inst_b["inst"].id))
            ).scalars().all()
            assert audits_b
            for a in audits_b:
                assert "9222222222" not in json.dumps(a.metadata_json)
    finally:
        await _cleanup_qa_inst(sf, inst_a["inst"].id)
        await _cleanup_qa_inst(sf, inst_b["inst"].id)
        await engine.dispose()


@pytest.mark.asyncio
async def test_api_079_webhook_guards_inbound_ignored_and_last4_guard(monkeypatch):
    url = _qa_scratch_async_url()
    if url is None:
        pytest.skip("No local classpulse_qa_scratch DB available")

    engine = create_async_engine(url, pool_size=5, max_overflow=2)
    sf = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    data = await _seed_qa_inst(sf, "WHK", phone="9333333333")
    try:
        monkeypatch.setenv("WHATSAPP_AUTOMATION_ENABLED", "true")
        monkeypatch.setenv("WHATSAPP_PILOT_INSTITUTE_IDS", str(data["inst"].id))
        monkeypatch.setenv("MSG91_TEMPLATE_ABSENT_INFORM", "absent_tpl")
        monkeypatch.setenv("MSG91_WEBHOOK_SECRET", "")
        get_settings.cache_clear()

        async with sf() as s:
            # 503 when secret is unconfigured
            with pytest.raises(AppException) as e503:
                await handle_msg91_webhook(s, webhook_secret_header="anything", payload={"eventName": "delivered"})
            assert e503.value.status_code == 503

        monkeypatch.setenv("MSG91_WEBHOOK_SECRET", "qa-webhook-secret-xyz")
        get_settings.cache_clear()

        async with sf() as s:
            # 401 when secret header mismatches
            with pytest.raises(AppException) as e401:
                await handle_msg91_webhook(s, webhook_secret_header="wrong-secret", payload={"eventName": "delivered"})
            assert e401.value.status_code == 401

            # Inbound reply with no eventName/requestId -> 200 ignored
            r_ign = await handle_msg91_webhook(
                s,
                webhook_secret_header="qa-webhook-secret-xyz",
                payload={"text": "Thank you", "customerNumber": "919333333333"},
            )
            assert r_ign.status == "ignored"

        # Send a real row via injected fake client
        prov_id = f"req-whk-{uuid4().hex[:8]}"

        class _OkMsg91:
            async def send_template(self, **kwargs):
                return Msg91SendResult(accepted=True, provider_message_id=prov_id)

        set_msg91_client_override(_OkMsg91())
        sent_res, code = await send_absent_whatsapp(
            payload=WhatsAppAbsentSendRequest(
                attendance_id=data["attendance"].id,
                idempotency_key=f"whk-{uuid4().hex[:8]}",
            ),
            current_user=data["admin"],
            session_factory=sf,
        )
        assert code == 201

        # Change student's phone number -> old webhook opt-out must NOT flip PROVIDER_OPTOUT (last4 guard)
        async with sf() as s:
            stu = await s.get(Student, data["student"].id)
            assert stu is not None
            stu.parent_whatsapp = "9444444444"
            await s.commit()

        async with sf() as s:
            await handle_msg91_webhook(
                s,
                webhook_secret_header="qa-webhook-secret-xyz",
                payload={
                    "requestId": prov_id,
                    "eventName": "opt_out",
                    "statusUpdatedAt": "2026-12-30T10:00:00Z",
                    "ts": "2026-12-29T00:00:00Z",
                    "requestedAt": "2026-12-28T00:00:00Z",
                },
            )
            await s.commit()

        async with sf() as s:
            stu = await s.get(Student, data["student"].id)
            assert stu is not None
            assert stu.whatsapp_opt_out_reason != "PROVIDER_OPTOUT"
            notif = await s.get(NotificationLog, sent_res.notification_id)
            assert notif is not None
            assert notif.last_provider_event_at == datetime(2026, 12, 30, 10, 0, tzinfo=timezone.utc)
    finally:
        await _cleanup_qa_inst(sf, data["inst"].id)
        await engine.dispose()


@pytest.mark.asyncio
async def test_pure_manual_alert_blocks_without_confirm_and_failed_retry_allows_real_postgres(monkeypatch):
    url = _qa_scratch_async_url()
    if url is None:
        pytest.skip("No local classpulse_qa_scratch DB available")

    engine = create_async_engine(url, pool_size=5, max_overflow=2)
    sf = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    data = await _seed_qa_inst(sf, "MAN", phone="9555555555", alert_sent=True)
    try:
        monkeypatch.setenv("WHATSAPP_AUTOMATION_ENABLED", "true")
        monkeypatch.setenv("WHATSAPP_PILOT_INSTITUTE_IDS", str(data["inst"].id))
        monkeypatch.setenv("MSG91_TEMPLATE_ABSENT_INFORM", "absent_tpl")
        monkeypatch.setenv("MSG91_TEMPLATE_MARKS_SECURED", "marks_tpl")
        monkeypatch.setenv("MSG91_WEBHOOK_SECRET", "qa-webhook-secret-retry")
        get_settings.cache_clear()

        prov_ids: list[str] = []

        class _OkMsg91:
            async def send_template(self, **kwargs):
                pid = f"req-rt-{uuid4().hex[:8]}"
                prov_ids.append(pid)
                return Msg91SendResult(accepted=True, provider_message_id=pid)

        set_msg91_client_override(_OkMsg91())

        # Pure manual alert (no automated row) -> 409 MANUAL_ALERT_ALREADY_SENT on API-071 & API-073
        with pytest.raises(AppException) as e71:
            await send_absent_whatsapp(
                payload=WhatsAppAbsentSendRequest(
                    attendance_id=data["attendance"].id,
                    idempotency_key=f"m71-{uuid4().hex[:8]}",
                ),
                current_user=data["admin"],
                session_factory=sf,
            )
        assert e71.value.status_code == 409 and e71.value.error_code == "MANUAL_ALERT_ALREADY_SENT"

        with pytest.raises(AppException) as e73:
            await send_marks_whatsapp(
                payload=WhatsAppMarksSendRequest(
                    exam_id=data["exam"].id,
                    student_id=data["student"].id,
                    idempotency_key=f"m73-{uuid4().hex[:8]}",
                ),
                current_user=data["admin"],
                session_factory=sf,
            )
        assert e73.value.status_code == 409 and e73.value.error_code == "MANUAL_ALERT_ALREADY_SENT"

        # Batch endpoints also skip pure manual alert with MANUAL_ALERT_ALREADY_SENT
        b72 = await send_absent_whatsapp_batch(
            payload=WhatsAppAbsentBatchSendRequest(
                batch_id=data["batch"].id,
                idempotency_key=f"b72-{uuid4().hex[:8]}",
            ),
            current_user=data["admin"],
            session_factory=sf,
        )
        assert b72.skipped_count == 1
        assert b72.results[0].reason == "MANUAL_ALERT_ALREADY_SENT"

        b74 = await send_marks_whatsapp_batch(
            payload=WhatsAppMarksBatchSendRequest(
                exam_id=data["exam"].id,
                idempotency_key=f"b74-{uuid4().hex[:8]}",
            ),
            current_user=data["admin"],
            session_factory=sf,
        )
        assert b74.skipped_count == 1
        assert b74.results[0].reason == "MANUAL_ALERT_ALREADY_SENT"

        # Confirm resend succeeds, then simulate async webhook failure -> retry succeeds WITHOUT confirm_resend_manual
        r71, _ = await send_absent_whatsapp(
            payload=WhatsAppAbsentSendRequest(
                attendance_id=data["attendance"].id,
                idempotency_key=f"m71c-{uuid4().hex[:8]}",
                confirm_resend_manual=True,
            ),
            current_user=data["admin"],
            session_factory=sf,
        )
        r73, _ = await send_marks_whatsapp(
            payload=WhatsAppMarksSendRequest(
                exam_id=data["exam"].id,
                student_id=data["student"].id,
                idempotency_key=f"m73c-{uuid4().hex[:8]}",
                confirm_resend_manual=True,
            ),
            current_user=data["admin"],
            session_factory=sf,
        )
        assert r71.status == "sent" and r73.status == "sent"

        async with sf() as s:
            await handle_msg91_webhook(
                s,
                webhook_secret_header="qa-webhook-secret-retry",
                payload={"requestId": prov_ids[0], "eventName": "failed", "reason": "131026: Message undeliverable"},
            )
            await handle_msg91_webhook(
                s,
                webhook_secret_header="qa-webhook-secret-retry",
                payload={"requestId": prov_ids[1], "eventName": "failed", "reason": "template name (x) does not exist"},
            )
            await s.commit()

        # Retry without confirm_resend_manual must succeed on both API-071 and API-073
        rt71, rt71_code = await send_absent_whatsapp(
            payload=WhatsAppAbsentSendRequest(
                attendance_id=data["attendance"].id,
                idempotency_key=f"rt71-{uuid4().hex[:8]}",
            ),
            current_user=data["admin"],
            session_factory=sf,
        )
        assert rt71_code == 201 and rt71.status == "sent"

        rt73, rt73_code = await send_marks_whatsapp(
            payload=WhatsAppMarksSendRequest(
                exam_id=data["exam"].id,
                student_id=data["student"].id,
                idempotency_key=f"rt73-{uuid4().hex[:8]}",
            ),
            current_user=data["admin"],
            session_factory=sf,
        )
        assert rt73_code == 201 and rt73.status == "sent" and rt73.version == 1
    finally:
        await _cleanup_qa_inst(sf, data["inst"].id)
        await engine.dispose()

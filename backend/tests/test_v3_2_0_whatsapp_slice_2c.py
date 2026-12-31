"""ClassPulse v3.2.0 — Phase 2 Slice 2c tests (automated marks_secured API-073, API-074, API-078)."""

from __future__ import annotations

import asyncio
import logging
import os
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlparse, urlunparse
from uuid import UUID, uuid4

import httpx
import pytest
from dotenv import load_dotenv
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import get_settings
from app.core.database import get_db
from app.core.exceptions import AppException
from app.core.security import create_access_token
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
    WhatsAppMarksBatchSendRequest,
    WhatsAppMarksSendRequest,
    WhatsAppMarksSendResponse,
)
from app.services.notification_service import (
    get_exam_whatsapp_summary,
    send_marks_whatsapp,
    send_marks_whatsapp_batch,
)
from app.services.whatsapp_service import (
    MARKS_SECURED_TEMPLATE_TEXT,
    Msg91SendResult,
    format_mark_value,
    format_source_result_text,
    render_marks_secured_variables,
    set_msg91_client_override,
    substitute_marks_secured_template,
)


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


def _auth_headers(user: User) -> dict[str, str]:
    token, _ = create_access_token(
        user_id=user.id,
        email=user.email,
        full_name=user.full_name,
        role=user.role,
        institute_id=user.institute_id,
        token_version=user.token_version,
    )
    return {"Authorization": f"Bearer {token}"}


def _make_inst(inst_id: UUID | None = None) -> Institute:
    now = datetime.now(timezone.utc)
    return Institute(
        id=inst_id or uuid4(),
        institute_name="Apex Coaching Centre",
        address="Main Road, Hyderabad",
        phone="9876543210",
        upi_id="apex@upi",
        plan_status="Active",
        is_active=True,
        institute_type="tuition",
        created_at=now,
        updated_at=now,
    )


def _make_user(role: str, institute_id: UUID | None) -> User:
    now = datetime.now(timezone.utc)
    return User(
        id=uuid4(),
        institute_id=None if role == "super_admin" else institute_id,
        full_name=f"User {role}",
        email=f"{role}-{uuid4().hex[:6]}@scratch.local",
        password_hash="$2b$12$dummyhashdummyhashdummyhashdummyhashdummyhashdummyhash",
        role=role,
        is_active=True,
        token_version=1,
        created_at=now,
        updated_at=now,
    )


class _FakeResult:
    def __init__(self, value=None, rows=None):
        self._value = value
        self._rows = rows if rows is not None else ([] if value is None else [value])

    def scalar_one_or_none(self):
        return self._value

    def scalar_one(self):
        return self._value

    def scalars(self):
        return self

    def all(self):
        return list(self._rows)

    def first(self):
        return self._rows[0] if self._rows else None


class _FakeSession:
    def __init__(self, execute_fn):
        self._execute_fn = execute_fn
        self.added = []

    async def execute(self, stmt, params=None):
        return self._execute_fn(stmt, params)

    def add(self, obj):
        self.added.append(obj)

    async def flush(self):
        return None

    async def commit(self):
        return None

    async def rollback(self):
        return None

    async def refresh(self, obj):
        return None

    def expunge(self, obj):
        return None


def _override_db(session):
    async def _gen():
        yield session

    app.dependency_overrides[get_db] = _gen


# ---------------------------------------------------------------------------
# 1. Exact marks_secured template substitution, trailing-zero stripping & cap
# ---------------------------------------------------------------------------

def test_marks_secured_exact_template_and_1024_cap():
    assert format_mark_value(Decimal("45.00")) == "45"
    assert format_mark_value(Decimal("45.50")) == "45.5"
    assert format_mark_value(Decimal("0.00")) == "0"

    sr_num = format_source_result_text(
        is_absent=False, marks_obtained=Decimal("45.00"), max_marks=Decimal("50.00")
    )
    assert sr_num == "45/50"

    sr_dec = format_source_result_text(
        is_absent=False, marks_obtained=Decimal("45.50"), max_marks=Decimal("50.00")
    )
    assert sr_dec == "45.5/50"

    sr_abs = format_source_result_text(
        is_absent=True, marks_obtained=None, max_marks=Decimal("50.00")
    )
    assert sr_abs == "Absent"

    vars_num = render_marks_secured_variables(
        parent_name="Rajesh\tSharma",
        exam_name="Unit Test\n1",
        exam_date=date(2026, 12, 20),
        student_name="Aarav\r\nSharma",
        source_result_text=sr_num,
        institute_name="Apex   Coaching\nCentre",
    )
    assert vars_num == {
        "body_1": "Rajesh Sharma",
        "body_2": "Unit Test 1",
        "body_3": "20-12-2026",
        "body_4": "Aarav Sharma",
        "body_5": "secured 45/50 marks",
        "body_6": "Apex Coaching Centre",
    }
    expected_num = (
        "Dear Rajesh Sharma, the result of Unit Test 1 held on 20-12-2026 is now available. "
        "Result for Aarav Sharma: secured 45/50 marks.\n"
        "Apex Coaching Centre\n"
        "- Via ClassPulse"
    )
    assert substitute_marks_secured_template(vars_num) == expected_num
    assert MARKS_SECURED_TEMPLATE_TEXT.endswith("\n{{6}}\n- Via ClassPulse")

    vars_abs = render_marks_secured_variables(
        parent_name="Rajesh Sharma",
        exam_name="Unit Test 1",
        exam_date=date(2026, 12, 20),
        student_name="Aarav Sharma",
        source_result_text=sr_abs,
        institute_name="Apex Coaching Centre",
    )
    assert vars_abs["body_5"] == "was absent"
    assert "Result for Aarav Sharma: was absent.\n" in substitute_marks_secured_template(vars_abs)

    long_vars = render_marks_secured_variables(
        parent_name="P" * 400,
        exam_name="E" * 400,
        exam_date=date(2026, 12, 20),
        student_name="S" * 400,
        source_result_text=sr_num,
        institute_name="I" * 200,
    )
    long_rendered = substitute_marks_secured_template(long_vars)
    assert len(long_rendered) <= 1024
    assert long_rendered.endswith("- Via ClassPulse")


# ---------------------------------------------------------------------------
# 2. EDGE-061 RBAC matrix for API-073, API-074, API-078
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
@pytest.mark.parametrize("role", ["operator", "viewer", "teacher", "super_admin"])
async def test_api_073_074_078_rbac_rejects_non_admin_403(role: str):
    inst = _make_inst()
    user = _make_user(role, inst.id)

    def exec_fn(stmt, p):
        s = str(stmt)
        if "FROM users" in s:
            return _FakeResult(value=user)
        if "FROM institutes" in s:
            return _FakeResult(value=inst)
        return _FakeResult()

    _override_db(_FakeSession(exec_fn))
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            r1 = await client.post(
                "/api/v1/notifications/whatsapp/marks",
                headers=_auth_headers(user),
                json={"exam_id": str(uuid4()), "student_id": str(uuid4()), "idempotency_key": "k-1"},
            )
            r2 = await client.post(
                "/api/v1/notifications/whatsapp/marks/batch",
                headers=_auth_headers(user),
                json={"exam_id": str(uuid4()), "idempotency_key": "k-2"},
            )
            r3 = await client.get(
                f"/api/v1/notifications/whatsapp/exams/{uuid4()}/summary",
                headers=_auth_headers(user),
            )
            assert r1.status_code == 403
            assert r2.status_code == 403
            assert r3.status_code == 403
    finally:
        app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# 3. API-074 fault isolation & STALE_QUEUED skipped (no circuit breaker trip)
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_api_074_internal_error_isolation_and_stale_queued_skipped(monkeypatch):
    inst = _make_inst()
    admin = _make_user("admin", inst.id)
    now = datetime.now(timezone.utc)
    exam = Exam(
        id=uuid4(),
        institute_id=inst.id,
        batch_id=uuid4(),
        exam_name="Math Test",
        exam_date=date(2026, 12, 20),
        max_marks=Decimal("50.00"),
        created_by=admin.id,
        updated_by=admin.id,
        created_at=now,
        updated_at=now,
    )
    roster = []
    scores = []
    for i in range(3):
        stu = Student(
            id=uuid4(),
            institute_id=inst.id,
            student_code=f"CP-M-{i:02d}",
            full_name=f"Stu {i}",
            normalized_full_name=f"stu {i}",
            parent_name=f"Par {i}",
            parent_whatsapp=f"987654400{i}",
            batch_id=exam.batch_id,
            monthly_fee_amount=Decimal("1000.00"),
            billing_cycle_day=5,
            enrollment_date=date(2026, 4, 1),
            status="Active",
            whatsapp_opt_in=True,
            created_by=admin.id,
            updated_by=admin.id,
            created_at=now,
            updated_at=now,
        )
        sc = ExamScore(
            id=uuid4(),
            institute_id=inst.id,
            exam_id=exam.id,
            student_id=stu.id,
            marks_obtained=Decimal("40.00"),
            is_absent=False,
            alert_sent=False,
            created_by=admin.id,
            updated_by=admin.id,
            created_at=now,
            updated_at=now,
        )
        roster.append(stu)
        scores.append(sc)

    def exec_fn(stmt, p):
        s = str(stmt)
        if "FROM exams" in s:
            return _FakeResult(value=exam)
        if "FROM students" in s:
            return _FakeResult(rows=roster)
        if "FROM exam_scores" in s:
            return _FakeResult(rows=scores)
        if "FROM attendance" in s:
            return _FakeResult(rows=[])
        return _FakeResult(rows=[])

    @asynccontextmanager
    async def fake_sf():
        yield _FakeSession(exec_fn)

    monkeypatch.setenv("WHATSAPP_AUTOMATION_ENABLED", "true")
    monkeypatch.setenv("WHATSAPP_PILOT_INSTITUTE_IDS", str(inst.id))
    get_settings.cache_clear()

    import app.services.notification_service as ns

    async def fake_send_single(*, current_user, payload, session_factory=None):
        if payload.student_id == roster[0].id:
            raise RuntimeError("sensitive detail")
        if payload.student_id == roster[1].id:
            return (
                WhatsAppMarksSendResponse(
                    notification_id=uuid4(),
                    exam_id=exam.id,
                    student_id=roster[1].id,
                    version=1,
                    status="failed",
                    provider_message_id=None,
                    recipient_last4="4001",
                    error_code="STALE_QUEUED",
                ),
                200,
            )
        return (
            WhatsAppMarksSendResponse(
                notification_id=uuid4(),
                exam_id=exam.id,
                student_id=roster[2].id,
                version=1,
                status="sent",
                provider_message_id="mk-ok-2",
                recipient_last4="4002",
                error_code=None,
            ),
            201,
        )

    monkeypatch.setattr(ns, "send_marks_whatsapp", fake_send_single)
    try:
        resp = await send_marks_whatsapp_batch(
            current_user=admin,
            payload=WhatsAppMarksBatchSendRequest(exam_id=exam.id, idempotency_key="mk-err-stale"),
            session_factory=fake_sf,
        )
        assert resp.total_eligible == 3
        assert resp.failed_count == 1
        assert resp.skipped_count == 1
        assert resp.sent_count == 1
        assert resp.circuit_breaker_tripped is False
        by_code = {r.student_code: r for r in resp.results}
        assert by_code["CP-M-00"].status == "failed"
        assert by_code["CP-M-00"].reason == "INTERNAL_ERROR"
        assert by_code["CP-M-01"].status == "skipped"
        assert by_code["CP-M-01"].reason == "STALE_QUEUED"
        assert by_code["CP-M-02"].status == "sent"
    finally:
        get_settings.cache_clear()


# ---------------------------------------------------------------------------
# 4. Real scratch PostgreSQL tests:
#    - API-073 check order (flag -> 404 -> 422 EXAM_NOT_COMPLETE -> roster/score 404)
#    - Non-bumping Core UPDATE (updated_at unchanged, alert_sent/updated_by set)
#    - Versioning (failed retry reuses v1 attempt_no=2; changed newer score -> v2)
#    - Guard order (NOTIFICATION_ALREADY_SENT / IN_PROGRESS before MANUAL_ALERT_ALREADY_SENT)
#    - Makeup-test inclusion + 50-slot slicing excluding skipped + retry_failed_only
#    - API-078 summary accuracy + pool checkedout == 0 during HTTP call + zero PII in logs
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_api_073_074_078_real_scratch_db(monkeypatch, caplog):
    url = _scratch_async_url()
    if url is None:
        pytest.skip("No local scratch DB URL available")

    engine = create_async_engine(url, pool_size=10, max_overflow=0)
    sf = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    inst_id = uuid4()
    batch_id = uuid4()
    slice_batch_id = uuid4()
    now = datetime.now(timezone.utc)
    exam_date = date(2026, 12, 20)
    orig_score_ts = datetime(2026, 12, 20, 10, 0, 0, tzinfo=timezone.utc)

    async with sf() as s:
        inst = Institute(
            id=inst_id,
            institute_name="Marks Test Academy",
            address="Main Road",
            phone="9876543210",
            upi_id="marks@upi",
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
            full_name="Marks Admin",
            email=f"mkadmin-{uuid4().hex[:6]}@scratch.local",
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
            batch_name=f"MkBatch-{uuid4().hex[:6]}",
            academic_year="2026-27",
            default_monthly_fee=Decimal("1000.00"),
            is_active=True,
            created_by=admin.id,
            updated_by=admin.id,
            created_at=now,
            updated_at=now,
        )
        slice_batch = Batch(
            id=slice_batch_id,
            institute_id=inst_id,
            batch_name=f"MkSlice-{uuid4().hex[:6]}",
            academic_year="2026-27",
            default_monthly_fee=Decimal("1000.00"),
            is_active=True,
            created_by=admin.id,
            updated_by=admin.id,
            created_at=now,
            updated_at=now,
        )
        s.add_all([batch, slice_batch])
        await s.flush()

        exam = Exam(
            id=uuid4(),
            institute_id=inst_id,
            batch_id=batch_id,
            exam_name="Science Unit 1",
            exam_date=exam_date,
            max_marks=Decimal("50.00"),
            created_by=admin.id,
            updated_by=admin.id,
            created_at=now,
            updated_at=now,
        )
        s.add(exam)
        await s.flush()

        def _add_stu(b_id: UUID, code: str, opt_in: bool = True, phone: str = "9876543210") -> Student:
            return Student(
                id=uuid4(),
                institute_id=inst_id,
                student_code=code,
                full_name=f"Student {code}",
                normalized_full_name=f"student {code.lower()}",
                parent_name=f"Parent {code}",
                parent_whatsapp=phone,
                batch_id=b_id,
                monthly_fee_amount=Decimal("1000.00"),
                billing_cycle_day=5,
                enrollment_date=date(2026, 4, 1),
                status="Active",
                whatsapp_opt_in=opt_in,
                whatsapp_opt_in_at=now if opt_in else None,
                whatsapp_opt_in_by=admin.id if opt_in else None,
                whatsapp_opt_in_source="paper_form" if opt_in else None,
                created_by=admin.id,
                updated_by=admin.id,
                created_at=now,
                updated_at=now,
            )

        stu_normal = _add_stu(batch_id, f"MK-N-{uuid4().hex[:4]}", opt_in=True, phone="9876501111")
        stu_makeup = _add_stu(batch_id, f"MK-MU-{uuid4().hex[:4]}", opt_in=True, phone="9876502222")
        stu_att_abs = _add_stu(batch_id, f"MK-AA-{uuid4().hex[:4]}", opt_in=True, phone="9876503333")
        stu_no_opt = _add_stu(batch_id, f"MK-NO-{uuid4().hex[:4]}", opt_in=False, phone="9876504444")
        stu_pending = _add_stu(batch_id, f"MK-PD-{uuid4().hex[:4]}", opt_in=True, phone="9876505555")
        for st in (stu_normal, stu_makeup, stu_att_abs, stu_no_opt, stu_pending):
            s.add(st)
            await s.flush()

        # Attendance on exam_date: stu_makeup=Absent (has real marks -> included!), stu_att_abs=Absent (is_absent=True -> skipped)
        for idx, (st, st_status) in enumerate([(stu_makeup, "Absent"), (stu_att_abs, "Absent"), (stu_pending, "Present")]):
            s.add(
                Attendance(
                    id=uuid4(),
                    institute_id=inst_id,
                    attendance_code=f"ATT-MK-{idx}-{uuid4().hex[:4]}",
                    attendance_date=exam_date,
                    batch_id=batch_id,
                    student_id=st.id,
                    status=st_status,
                    alert_sent=False,
                    marked_by=admin.id,
                    created_by=admin.id,
                    updated_by=admin.id,
                    created_at=now,
                    updated_at=now,
                )
            )
            await s.flush()

        # Scores for 4 students; stu_pending intentionally missing -> EXAM_NOT_COMPLETE!
        sc_normal = ExamScore(
            id=uuid4(),
            institute_id=inst_id,
            exam_id=exam.id,
            student_id=stu_normal.id,
            marks_obtained=Decimal("45.00"),
            is_absent=False,
            alert_sent=False,
            created_by=admin.id,
            updated_by=admin.id,
            created_at=orig_score_ts,
            updated_at=orig_score_ts,
        )
        sc_makeup = ExamScore(
            id=uuid4(),
            institute_id=inst_id,
            exam_id=exam.id,
            student_id=stu_makeup.id,
            marks_obtained=Decimal("38.50"),
            is_absent=False,
            alert_sent=False,
            created_by=admin.id,
            updated_by=admin.id,
            created_at=orig_score_ts,
            updated_at=orig_score_ts,
        )
        sc_att_abs = ExamScore(
            id=uuid4(),
            institute_id=inst_id,
            exam_id=exam.id,
            student_id=stu_att_abs.id,
            marks_obtained=None,
            is_absent=True,
            alert_sent=False,
            created_by=admin.id,
            updated_by=admin.id,
            created_at=orig_score_ts,
            updated_at=orig_score_ts,
        )
        sc_no_opt = ExamScore(
            id=uuid4(),
            institute_id=inst_id,
            exam_id=exam.id,
            student_id=stu_no_opt.id,
            marks_obtained=Decimal("40.00"),
            is_absent=False,
            alert_sent=False,
            created_by=admin.id,
            updated_by=admin.id,
            created_at=orig_score_ts,
            updated_at=orig_score_ts,
        )
        for sc in (sc_normal, sc_makeup, sc_att_abs, sc_no_opt):
            s.add(sc)
            await s.flush()

        # Slice exam: 52 opted-in + 3 NOT opted-in = 55 roster; 52 sendable -> 50 then 2
        slice_exam = Exam(
            id=uuid4(),
            institute_id=inst_id,
            batch_id=slice_batch_id,
            exam_name="Slice Test",
            exam_date=exam_date,
            max_marks=Decimal("50.00"),
            created_by=admin.id,
            updated_by=admin.id,
            created_at=now,
            updated_at=now,
        )
        s.add(slice_exam)
        await s.flush()
        for i in range(55):
            st = _add_stu(slice_batch_id, f"SL-{i:03d}-{uuid4().hex[:6]}", opt_in=(i >= 3), phone=f"96666{i:05d}")
            s.add(st)
            await s.flush()
            s.add(
                ExamScore(
                    id=uuid4(),
                    institute_id=inst_id,
                    exam_id=slice_exam.id,
                    student_id=st.id,
                    marks_obtained=Decimal("30.00"),
                    is_absent=False,
                    alert_sent=False,
                    created_by=admin.id,
                    updated_by=admin.id,
                    created_at=orig_score_ts,
                    updated_at=orig_score_ts,
                )
            )
            await s.flush()

        await s.commit()

    import app.services.notification_service as notif_service

    async def _get_scratch_db():
        async with sf() as session:
            yield session

    app.dependency_overrides[get_db] = _get_scratch_db
    monkeypatch.setattr(notif_service, "get_session_factory", lambda: sf)

    try:
        # 1. Flag off -> 403 WHATSAPP_AUTOMATION_DISABLED before exam lookup
        monkeypatch.setenv("WHATSAPP_AUTOMATION_ENABLED", "false")
        get_settings.cache_clear()
        with pytest.raises(AppException) as e_off:
            await send_marks_whatsapp(
                current_user=admin,
                payload=WhatsAppMarksSendRequest(exam_id=uuid4(), student_id=uuid4(), idempotency_key="mk-off"),
                session_factory=sf,
            )
        assert e_off.value.status_code == 403
        assert e_off.value.error_code == "WHATSAPP_AUTOMATION_DISABLED"

        monkeypatch.setenv("WHATSAPP_AUTOMATION_ENABLED", "true")
        monkeypatch.setenv("WHATSAPP_PILOT_INSTITUTE_IDS", str(inst_id))
        get_settings.cache_clear()

        # 2. Missing exam -> 404
        with pytest.raises(AppException) as e_404:
            await send_marks_whatsapp(
                current_user=admin,
                payload=WhatsAppMarksSendRequest(exam_id=uuid4(), student_id=uuid4(), idempotency_key="mk-404"),
                session_factory=sf,
            )
        assert e_404.value.status_code == 404

        # 3. Incomplete exam -> 422 EXAM_NOT_COMPLETE on single, batch, subset, retry_failed_only
        with pytest.raises(AppException) as e_inc_single:
            await send_marks_whatsapp(
                current_user=admin,
                payload=WhatsAppMarksSendRequest(exam_id=exam.id, student_id=uuid4(), idempotency_key="mk-inc-1"),
                session_factory=sf,
            )
        assert e_inc_single.value.status_code == 422
        assert e_inc_single.value.error_code == "EXAM_NOT_COMPLETE"

        with pytest.raises(AppException) as e_inc_batch:
            await send_marks_whatsapp_batch(
                current_user=admin,
                payload=WhatsAppMarksBatchSendRequest(
                    exam_id=exam.id,
                    idempotency_key="mk-inc-2",
                    student_ids=[stu_normal.id],
                    retry_failed_only=True,
                ),
                session_factory=sf,
            )
        assert e_inc_batch.value.status_code == 422
        assert e_inc_batch.value.error_code == "EXAM_NOT_COMPLETE"

        # Add pending student's score so exam is now Completed
        async with sf() as s:
            s.add(
                ExamScore(
                    id=uuid4(),
                    institute_id=inst_id,
                    exam_id=exam.id,
                    student_id=stu_pending.id,
                    marks_obtained=Decimal("42.00"),
                    is_absent=False,
                    alert_sent=False,
                    created_by=admin.id,
                    updated_by=admin.id,
                    created_at=orig_score_ts,
                    updated_at=orig_score_ts,
                )
            )
            await s.commit()

        # 4. Student not on roster -> 404
        with pytest.raises(AppException) as e_noroster:
            await send_marks_whatsapp(
                current_user=admin,
                payload=WhatsAppMarksSendRequest(exam_id=exam.id, student_id=uuid4(), idempotency_key="mk-nr"),
                session_factory=sf,
            )
        assert e_noroster.value.status_code == 404

        # 5. Failed attempt v1 attempt_no=1, retry reuses v1 attempt_no=2 (NO version bump!)
        class _FailClient:
            async def send_template(self, **kwargs):
                return Msg91SendResult(accepted=False, error_code="PROVIDER_HTTP_500", error_message="err 9876501111")

        set_msg91_client_override(_FailClient())
        with caplog.at_level(logging.INFO):
            rf, cf = await send_marks_whatsapp(
                current_user=admin,
                payload=WhatsAppMarksSendRequest(exam_id=exam.id, student_id=stu_normal.id, idempotency_key="mk-fail-1"),
                session_factory=sf,
            )
        assert cf == 201 and rf.status == "failed" and rf.version == 1
        assert "9876501111" not in caplog.text

        # Route-level accepted send (retry_failed_only=False) -> reuses v1, pool checkedout == 0
        checkedout: list[int] = []

        class _OkClient:
            async def send_template(self, **kwargs):
                checkedout.append(engine.pool.checkedout())
                return Msg91SendResult(accepted=True, provider_message_id=f"mk-{uuid4().hex[:8]}")

        set_msg91_client_override(_OkClient())
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            r_rt = await client.post(
                "/api/v1/notifications/whatsapp/marks",
                headers=_auth_headers(admin),
                json={"exam_id": str(exam.id), "student_id": str(stu_normal.id), "idempotency_key": "mk-ok-v1"},
            )
            assert r_rt.status_code == 201, r_rt.text
            assert r_rt.json()["status"] == "sent"
            assert r_rt.json()["version"] == 1
            assert checkedout == [0]

        # Verify Core UPDATE did NOT bump exam_scores.updated_at!
        async with sf() as s:
            sc_after = (await s.execute(select(ExamScore).where(ExamScore.id == sc_normal.id))).scalar_one()
            assert sc_after.alert_sent is True
            assert sc_after.alert_sent_at is not None
            assert sc_after.updated_by == admin.id
            assert sc_after.updated_at == orig_score_ts

        # Repeat after automated send with confirm_resend_manual=False -> 409 NOTIFICATION_ALREADY_SENT (not MANUAL_ALERT_ALREADY_SENT)
        with pytest.raises(AppException) as e_dup:
            await send_marks_whatsapp(
                current_user=admin,
                payload=WhatsAppMarksSendRequest(exam_id=exam.id, student_id=stu_normal.id, idempotency_key="mk-dup-v1"),
                session_factory=sf,
            )
        assert e_dup.value.status_code == 409
        assert e_dup.value.error_code == "NOTIFICATION_ALREADY_SENT"

        # Update score to newer updated_at AND changed marks -> allows v2!
        async with sf() as s:
            sc_upd = (await s.execute(select(ExamScore).where(ExamScore.id == sc_normal.id))).scalar_one()
            sc_upd.marks_obtained = Decimal("48.00")
            sc_upd.updated_at = orig_score_ts + timedelta(hours=1)
            await s.commit()

        rv2, cv2 = await send_marks_whatsapp(
            current_user=admin,
            payload=WhatsAppMarksSendRequest(exam_id=exam.id, student_id=stu_normal.id, idempotency_key="mk-ok-v2"),
            session_factory=sf,
        )
        assert cv2 == 201 and rv2.status == "sent" and rv2.version == 2

        # 6. Batch on exam: makeup included, attendance-absent+is_absent skipped, no-opt-in skipped, normal already sent skipped
        b_exam = await send_marks_whatsapp_batch(
            current_user=admin,
            payload=WhatsAppMarksBatchSendRequest(exam_id=exam.id, idempotency_key="mk-batch-main"),
            session_factory=sf,
        )
        assert b_exam.total_eligible == 5
        assert b_exam.sent_count == 2  # stu_makeup + stu_pending
        assert b_exam.skipped_count == 3  # stu_normal (ALREADY_SENT), stu_att_abs, stu_no_opt

        # 7. API-078 summary check
        async with sf() as s:
            summary = await get_exam_whatsapp_summary(s, current_user=admin, exam_id=exam.id)
        assert summary.is_completed is True
        assert summary.pending_score_count == 0
        assert summary.total_students == 5
        assert summary.sent_count == 3  # stu_normal, stu_makeup, stu_pending
        assert summary.failed_count == 0
        assert summary.skipped_count == 2  # stu_att_abs + stu_no_opt
        assert summary.last_sent_at is not None
        assert summary.by_status.sent == 3

        # 8. 50-slot slicing: 55 roster, 3 non-opted-in (skipped, do NOT consume 50 slots) -> 50 sent, 2 remaining
        sl1 = await send_marks_whatsapp_batch(
            current_user=admin,
            payload=WhatsAppMarksBatchSendRequest(exam_id=slice_exam.id, idempotency_key="mk-slice-key"),
            session_factory=sf,
        )
        assert sl1.total_eligible == 55
        assert sl1.sent_count == 50
        assert sl1.skipped_count == 3
        assert sl1.remaining_count == 2
        assert sl1.circuit_breaker_tripped is False

        sl2 = await send_marks_whatsapp_batch(
            current_user=admin,
            payload=WhatsAppMarksBatchSendRequest(exam_id=slice_exam.id, idempotency_key="mk-slice-key"),
            session_factory=sf,
        )
        assert sl2.sent_count == 2
        assert sl2.remaining_count == 0
    finally:
        app.dependency_overrides.clear()
        await engine.dispose()
        get_settings.cache_clear()

"""ClassPulse v3.2.0 — Phase 2 Slice 2b tests (automated absent_inform API-071 & API-072)."""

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
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import get_settings
from app.core.database import get_db
from app.core.exceptions import AppException
from app.core.security import create_access_token
from app.core.utils import today_ist
from app.main import app
from app.models.attendance import Attendance
from app.models.audit_log import AuditLog
from app.models.batch import Batch
from app.models.institute import Institute
from app.models.notification_log import NotificationLog
from app.models.student import Student
from app.models.user import User
from app.schemas.notification import (
    WhatsAppAbsentBatchSendRequest,
    WhatsAppAbsentSendRequest,
)
from app.services.notification_service import (
    send_absent_whatsapp,
    send_absent_whatsapp_batch,
)
from app.services.whatsapp_service import (
    ABSENT_INFORM_TEMPLATE_TEXT,
    Msg91SendResult,
    render_absent_inform_variables,
    set_msg91_client_override,
    substitute_absent_inform_template,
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
    def __init__(self, execute_fn, *, on_add=None):
        self._execute_fn = execute_fn
        self._on_add = on_add
        self.added = []
        self.commit_count = 0

    async def execute(self, stmt, params=None):
        return self._execute_fn(stmt, params)

    def add(self, obj):
        if getattr(obj, "id", None) is None:
            try:
                obj.id = uuid4()
            except Exception:
                pass
        self.added.append(obj)
        if self._on_add is not None:
            self._on_add(obj)

    async def flush(self):
        return None

    async def commit(self):
        self.commit_count += 1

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
# 1. Exact absent_inform template substitution & 1,024-char cap (EDGE-060)
# ---------------------------------------------------------------------------

def test_absent_inform_exact_template_and_1024_cap():
    vars_out = render_absent_inform_variables(
        parent_name="Rajesh\tSharma",
        student_name="Aarav\nSharma",
        batch_name="Class 10\r\n A",
        attendance_date=date(2026, 12, 28),
        institute_name="Apex   Coaching\nCentre",
    )
    assert vars_out == {
        "body_1": "Rajesh Sharma",
        "body_2": "Aarav Sharma",
        "body_3": "Class 10 A",
        "body_4": "28-12-2026",
        "body_5": "Apex Coaching Centre",
    }
    rendered = substitute_absent_inform_template(vars_out)
    expected = (
        "Dear Rajesh Sharma, your child Aarav Sharma (Class 10 A) was marked absent on 28-12-2026. "
        "If you have already informed the office, please ignore this message.\n"
        "Apex Coaching Centre\n"
        "- Via ClassPulse"
    )
    assert rendered == expected
    assert ABSENT_INFORM_TEMPLATE_TEXT.endswith("\n{{5}}\n- Via ClassPulse")

    long_vars = render_absent_inform_variables(
        parent_name="P" * 400,
        student_name="S" * 400,
        batch_name="B" * 400,
        attendance_date=date(2026, 12, 28),
        institute_name="I" * 200,
    )
    long_rendered = substitute_absent_inform_template(long_vars)
    assert len(long_rendered) <= 1024
    assert long_rendered.endswith("- Via ClassPulse")


# ---------------------------------------------------------------------------
# 2. EDGE-061 RBAC matrix & batch idempotency_key max_length 80
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
@pytest.mark.parametrize("role", ["operator", "viewer", "teacher", "super_admin"])
async def test_api_071_and_072_rbac_rejects_non_admin_403(role: str):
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
                "/api/v1/notifications/whatsapp/absent",
                headers=_auth_headers(user),
                json={"attendance_id": str(uuid4()), "idempotency_key": "k-1"},
            )
            r2 = await client.post(
                "/api/v1/notifications/whatsapp/absent/batch",
                headers=_auth_headers(user),
                json={"batch_id": str(uuid4()), "idempotency_key": "k-2"},
            )
            assert r1.status_code == 403
            assert r2.status_code == 403
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_api_072_batch_idempotency_key_max_length_80():
    inst = _make_inst()
    admin = _make_user("admin", inst.id)
    _override_db(
        _FakeSession(
            lambda stmt, p: _FakeResult(value=admin)
            if "FROM users" in str(stmt)
            else _FakeResult(value=inst)
        )
    )
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            resp = await client.post(
                "/api/v1/notifications/whatsapp/absent/batch",
                headers=_auth_headers(admin),
                json={"batch_id": str(uuid4()), "idempotency_key": "x" * 81},
            )
            assert resp.status_code == 422
    finally:
        app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# 3. API-071 guards: flag off, date!=today_ist, opt-in, manual resend,
#    failure leaves alert_sent False, accept sets alert_sent True,
#    stale queued recovery, replay 200, zero PII in logs
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_api_071_guards_stale_queued_and_post_accept_alert_sent(monkeypatch, caplog):
    inst = _make_inst()
    admin = _make_user("admin", inst.id)
    now = datetime.now(timezone.utc)
    today = today_ist()
    batch = Batch(
        id=uuid4(),
        institute_id=inst.id,
        batch_name="Class 10 A",
        academic_year="2026-27",
        default_monthly_fee=Decimal("1000.00"),
        is_active=True,
        created_by=admin.id,
        updated_by=admin.id,
        created_at=now,
        updated_at=now,
    )
    student = Student(
        id=uuid4(),
        institute_id=inst.id,
        student_code="CP-2026-0001",
        full_name="Aarav Sharma",
        normalized_full_name="aarav sharma",
        parent_name="Rajesh Sharma",
        parent_whatsapp="9876543210",
        batch_id=batch.id,
        monthly_fee_amount=Decimal("1000.00"),
        billing_cycle_day=5,
        enrollment_date=date(2026, 4, 1),
        status="Active",
        whatsapp_opt_in=False,
        created_by=admin.id,
        updated_by=admin.id,
        created_at=now,
        updated_at=now,
    )
    att = Attendance(
        id=uuid4(),
        institute_id=inst.id,
        attendance_code="ATT-1",
        attendance_date=today - timedelta(days=1),
        batch_id=batch.id,
        student_id=student.id,
        status="Absent",
        alert_sent=False,
        alert_sent_at=None,
        marked_by=admin.id,
        created_by=admin.id,
        updated_by=admin.id,
        created_at=now,
        updated_at=now,
    )

    provider_calls = 0
    next_result: Msg91SendResult | Exception = Msg91SendResult(accepted=False, error_code="PROVIDER_HTTP_500", error_message="err 9876543210")

    class _MockMsg91:
        async def send_template(self, **kwargs):
            nonlocal provider_calls
            provider_calls += 1
            if isinstance(next_result, Exception):
                raise next_result
            return next_result

    set_msg91_client_override(_MockMsg91())

    stored_notifs: list[NotificationLog] = []
    audits: list[AuditLog] = []

    def exec_fn(stmt, p):
        s = str(stmt)
        if "FROM institutes" in s:
            return _FakeResult(value=inst)
        if "FROM batches" in s:
            return _FakeResult(value=batch)
        if "FROM attendance" in s:
            return _FakeResult(value=att)
        if "FROM students" in s:
            return _FakeResult(value=student)
        if "max(" in s.lower() and "notification_logs" in s:
            return _FakeResult(value=max((n.attempt_no for n in stored_notifs), default=0))
        if "FROM notification_logs" in s:
            params = set(str(v) for v in stmt.compile().params.values())
            if "WHERE notification_logs.id =" in s:
                for n in stored_notifs:
                    if str(n.id) in params:
                        return _FakeResult(value=n)
            if "idempotency_key" in s:
                for n in stored_notifs:
                    if n.idempotency_key in params:
                        return _FakeResult(value=n)
            if "status IN" in s:
                for n in stored_notifs:
                    if n.status in ("queued", "sent", "delivered", "read"):
                        return _FakeResult(value=n)
            return _FakeResult(value=None)
        return _FakeResult(value=None)

    def _on_add(obj):
        if isinstance(obj, NotificationLog) and obj not in stored_notifs:
            stored_notifs.append(obj)
        if isinstance(obj, AuditLog):
            audits.append(obj)

    @asynccontextmanager
    async def fake_sf():
        yield _FakeSession(exec_fn, on_add=_on_add)

    try:
        # 1. Flag disabled -> 403 WHATSAPP_AUTOMATION_DISABLED, 0 provider calls
        monkeypatch.setenv("WHATSAPP_AUTOMATION_ENABLED", "false")
        get_settings.cache_clear()
        with pytest.raises(AppException) as e_off:
            await send_absent_whatsapp(
                current_user=admin,
                payload=WhatsAppAbsentSendRequest(attendance_id=att.id, idempotency_key="k-off"),
                session_factory=fake_sf,
            )
        assert e_off.value.status_code == 403
        assert e_off.value.error_code == "WHATSAPP_AUTOMATION_DISABLED"
        assert provider_calls == 0

        # Enable pilot flag for institute
        monkeypatch.setenv("WHATSAPP_AUTOMATION_ENABLED", "true")
        monkeypatch.setenv("WHATSAPP_PILOT_INSTITUTE_IDS", str(inst.id))
        get_settings.cache_clear()

        # 2. Non-today_ist() -> 422 ABSENT_ALERT_DATE_FORBIDDEN
        with pytest.raises(AppException) as e_date:
            await send_absent_whatsapp(
                current_user=admin,
                payload=WhatsAppAbsentSendRequest(attendance_id=att.id, idempotency_key="k-date"),
                session_factory=fake_sf,
            )
        assert e_date.value.status_code == 422
        assert e_date.value.error_code == "ABSENT_ALERT_DATE_FORBIDDEN"

        att.attendance_date = today

        # 3. Not opted in -> 422 WHATSAPP_OPT_IN_REQUIRED
        with pytest.raises(AppException) as e_opt:
            await send_absent_whatsapp(
                current_user=admin,
                payload=WhatsAppAbsentSendRequest(attendance_id=att.id, idempotency_key="k-opt"),
                session_factory=fake_sf,
            )
        assert e_opt.value.status_code == 422
        assert e_opt.value.error_code == "WHATSAPP_OPT_IN_REQUIRED"

        student.whatsapp_opt_in = True
        att.alert_sent = True

        # 4. Manual alert already sent without confirm -> 409 MANUAL_ALERT_ALREADY_SENT
        with pytest.raises(AppException) as e_man:
            await send_absent_whatsapp(
                current_user=admin,
                payload=WhatsAppAbsentSendRequest(attendance_id=att.id, idempotency_key="k-man"),
                session_factory=fake_sf,
            )
        assert e_man.value.status_code == 409
        assert e_man.value.error_code == "MANUAL_ALERT_ALREADY_SENT"

        att.alert_sent = False

        # 5. Provider failure -> 201 status='failed', alert_sent stays False, phone scrubbed (EDGE-064)
        with caplog.at_level(logging.INFO):
            r_fail, code_fail = await send_absent_whatsapp(
                current_user=admin,
                payload=WhatsAppAbsentSendRequest(attendance_id=att.id, idempotency_key="k-fail"),
                session_factory=fake_sf,
            )
        assert code_fail == 201
        assert r_fail.status == "failed"
        assert att.alert_sent is False
        assert att.alert_sent_at is None
        assert "9876543210" not in caplog.text
        assert "9876543210" not in str(audits[-1].metadata_json)

        # 6. Stale queued (>10 min) marked failed (STALE_QUEUED) & retry succeeds -> alert_sent=True
        stale_row = NotificationLog(
            id=uuid4(),
            institute_id=inst.id,
            student_id=student.id,
            attendance_id=att.id,
            channel="whatsapp",
            provider="msg91",
            template_type="absent_inform",
            template_name="absent_inform",
            context_key=f"abs:{att.id}",
            version=1,
            idempotency_key="k-stale",
            recipient_last4="3210",
            status="queued",
            attempt_no=2,
            queued_at=now - timedelta(minutes=15),
            created_by=admin.id,
            created_at=now,
            updated_at=now,
        )
        stored_notifs.append(stale_row)

        next_result = Msg91SendResult(accepted=True, provider_message_id="abs-msg-ok-1")
        r_ok, code_ok = await send_absent_whatsapp(
            current_user=admin,
            payload=WhatsAppAbsentSendRequest(attendance_id=att.id, idempotency_key="k-ok-1"),
            session_factory=fake_sf,
        )
        assert code_ok == 201
        assert r_ok.status == "sent"
        assert stale_row.status == "failed"
        assert stale_row.error_code == "STALE_QUEUED"
        assert att.alert_sent is True
        assert att.alert_sent_at is not None

        # 7. Identical replay -> 200
        r_replay, code_replay = await send_absent_whatsapp(
            current_user=admin,
            payload=WhatsAppAbsentSendRequest(attendance_id=att.id, idempotency_key="k-ok-1"),
            session_factory=fake_sf,
        )
        assert code_replay == 200
        assert r_replay.notification_id == r_ok.notification_id
    finally:
        get_settings.cache_clear()


# ---------------------------------------------------------------------------
# 4. Real scratch PostgreSQL tests:
#    - API-071 concurrent double-send & zero checked-out pool connections
#    - API-072 50-student slicing, multi-click idempotency, 5-failure circuit breaker
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_api_071_and_072_real_scratch_db(monkeypatch):
    url = _scratch_async_url()
    if url is None:
        pytest.skip("No local scratch DB URL available")

    engine = create_async_engine(url, pool_size=10, max_overflow=0)
    sf = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    inst_id = uuid4()
    batch_id = uuid4()
    cb_batch_id = uuid4()
    now = datetime.now(timezone.utc)
    today = today_ist()

    async with sf() as s:
        inst = Institute(
            id=inst_id,
            institute_name="Absent Test Academy",
            address="Main Road",
            phone="9876543210",
            upi_id="absent@upi",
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
            full_name="Absent Admin",
            email=f"absadmin-{uuid4().hex[:6]}@scratch.local",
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
            batch_name=f"AbsBatch-{uuid4().hex[:6]}",
            academic_year="2026-27",
            default_monthly_fee=Decimal("1000.00"),
            is_active=True,
            created_by=admin.id,
            updated_by=admin.id,
            created_at=now,
            updated_at=now,
        )
        cb_batch = Batch(
            id=cb_batch_id,
            institute_id=inst_id,
            batch_name=f"CbBatch-{uuid4().hex[:6]}",
            academic_year="2026-27",
            default_monthly_fee=Decimal("1000.00"),
            is_active=True,
            created_by=admin.id,
            updated_by=admin.id,
            created_at=now,
            updated_at=now,
        )
        s.add_all([batch, cb_batch])
        await s.flush()

        # Single student for API-071 concurrent double-send & pool check
        single_stu = Student(
            id=uuid4(),
            institute_id=inst_id,
            student_code=f"CP-S-{uuid4().hex[:5]}",
            full_name="Single Student",
            normalized_full_name="single student",
            parent_name="Single Parent",
            parent_whatsapp="9876543210",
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
        s.add(single_stu)
        await s.flush()

        single_att = Attendance(
            id=uuid4(),
            institute_id=inst_id,
            attendance_code=f"ATT-S-{uuid4().hex[:5]}",
            attendance_date=today,
            batch_id=batch_id,
            student_id=single_stu.id,
            status="Absent",
            alert_sent=False,
            marked_by=admin.id,
            created_by=admin.id,
            updated_by=admin.id,
            created_at=now,
            updated_at=now,
        )
        s.add(single_att)
        await s.flush()

        # 55 absent students in batch for API-072 50-slice test (already includes single_stu -> add 54 more)
        for i in range(54):
            stu = Student(
                id=uuid4(),
                institute_id=inst_id,
                student_code=f"CP-B-{i:03d}-{uuid4().hex[:6]}",
                full_name=f"Student {i}",
                normalized_full_name=f"student {i}",
                parent_name=f"Parent {i}",
                parent_whatsapp=f"98765{i:05d}",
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
            s.add(stu)
            await s.flush()
            s.add(
                Attendance(
                    id=uuid4(),
                    institute_id=inst_id,
                    attendance_code=f"ATT-B-{i:03d}-{uuid4().hex[:4]}",
                    attendance_date=today,
                    batch_id=batch_id,
                    student_id=stu.id,
                    status="Absent",
                    alert_sent=False,
                    marked_by=admin.id,
                    created_by=admin.id,
                    updated_by=admin.id,
                    created_at=now,
                    updated_at=now,
                )
            )
            await s.flush()

        # 12 absent students in cb_batch for circuit breaker test
        for i in range(12):
            stu = Student(
                id=uuid4(),
                institute_id=inst_id,
                student_code=f"CP-CB-{i:02d}-{uuid4().hex[:6]}",
                full_name=f"CB Student {i}",
                normalized_full_name=f"cb student {i}",
                parent_name=f"CB Parent {i}",
                parent_whatsapp=f"97777{i:05d}",
                batch_id=cb_batch_id,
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
            s.add(stu)
            await s.flush()
            s.add(
                Attendance(
                    id=uuid4(),
                    institute_id=inst_id,
                    attendance_code=f"ATT-CB-{i:02d}-{uuid4().hex[:4]}",
                    attendance_date=today,
                    batch_id=cb_batch_id,
                    student_id=stu.id,
                    status="Absent",
                    alert_sent=False,
                    marked_by=admin.id,
                    created_by=admin.id,
                    updated_by=admin.id,
                    created_at=now,
                    updated_at=now,
                )
            )
            await s.flush()

        await s.commit()

    monkeypatch.setenv("WHATSAPP_AUTOMATION_ENABLED", "true")
    monkeypatch.setenv("WHATSAPP_PILOT_INSTITUTE_IDS", str(inst_id))
    get_settings.cache_clear()

    import app.services.notification_service as notif_service

    async def _get_scratch_db():
        async with sf() as session:
            yield session

    app.dependency_overrides[get_db] = _get_scratch_db
    monkeypatch.setattr(notif_service, "get_session_factory", lambda: sf)

    try:
        # A. Route-level API-071 check: zero checked-out pool connections during HTTP call
        checkedout_during_http: list[int] = []

        class _SingleOkMsg91:
            async def send_template(self, **kwargs):
                checkedout_during_http.append(engine.pool.checkedout())
                await asyncio.sleep(0.03)
                return Msg91SendResult(accepted=True, provider_message_id=f"abs-s-{uuid4().hex[:8]}")

        set_msg91_client_override(_SingleOkMsg91())
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            r_route = await client.post(
                "/api/v1/notifications/whatsapp/absent",
                headers=_auth_headers(admin),
                json={"attendance_id": str(single_att.id), "idempotency_key": f"rt-{uuid4().hex[:6]}"},
            )
            assert r_route.status_code == 201, r_route.text
            assert r_route.json()["status"] == "sent"
            assert checkedout_during_http == [0]

        # B. Concurrent double-send on another student -> [201, 409] or 1 log row
        async with sf() as s:
            second_att = (
                await s.execute(
                    select(Attendance).where(
                        Attendance.batch_id == batch_id,
                        Attendance.id != single_att.id,
                    ).limit(1)
                )
            ).scalar_one()

        conc_calls = 0

        class _ConcMsg91:
            async def send_template(self, **kwargs):
                nonlocal conc_calls
                conc_calls += 1
                await asyncio.sleep(0.04)
                return Msg91SendResult(accepted=True, provider_message_id=f"abs-c-{uuid4().hex[:8]}")

        set_msg91_client_override(_ConcMsg91())

        async def _invoke(idem: str):
            try:
                resp, code = await send_absent_whatsapp(
                    current_user=admin,
                    payload=WhatsAppAbsentSendRequest(attendance_id=second_att.id, idempotency_key=idem),
                    session_factory=sf,
                )
                return code, resp.status
            except AppException as exc:
                return exc.status_code, exc.error_code

        conc_res = await asyncio.gather(_invoke(f"c1-{uuid4().hex[:6]}"), _invoke(f"c2-{uuid4().hex[:6]}"))
        assert sorted(r[0] for r in conc_res) == [201, 409], conc_res
        assert conc_calls == 1

        # C. API-072 50-student slicing on remaining 53 sendable students (55 total, 2 already sent)
        class _BatchOkMsg91:
            async def send_template(self, **kwargs):
                return Msg91SendResult(accepted=True, provider_message_id=f"abs-b-{uuid4().hex[:10]}")

        set_msg91_client_override(_BatchOkMsg91())
        parent_key = f"batch-abs-{uuid4().hex[:6]}"

        b1 = await send_absent_whatsapp_batch(
            current_user=admin,
            payload=WhatsAppAbsentBatchSendRequest(batch_id=batch_id, idempotency_key=parent_key),
            session_factory=sf,
        )
        assert b1.total_eligible == 55
        assert b1.sent_count == 50
        assert b1.skipped_count == 2
        assert b1.failed_count == 0
        assert b1.remaining_count == 3
        assert b1.circuit_breaker_tripped is False

        # Second click finishes the remaining 3 and skips the 52 already sent
        b2 = await send_absent_whatsapp_batch(
            current_user=admin,
            payload=WhatsAppAbsentBatchSendRequest(batch_id=batch_id, idempotency_key=parent_key),
            session_factory=sf,
        )
        assert b2.total_eligible == 55
        assert b2.sent_count == 3
        assert b2.skipped_count == 52
        assert b2.failed_count == 0
        assert b2.remaining_count == 0
        assert b2.circuit_breaker_tripped is False

        # D. API-072 circuit breaker halts at 5 consecutive provider failures
        class _AlwaysFailMsg91:
            async def send_template(self, **kwargs):
                return Msg91SendResult(accepted=False, error_code="PROVIDER_HTTP_500", error_message="down")

        set_msg91_client_override(_AlwaysFailMsg91())
        cb_key = f"cb-{uuid4().hex[:6]}"
        b_cb = await send_absent_whatsapp_batch(
            current_user=admin,
            payload=WhatsAppAbsentBatchSendRequest(
                batch_id=cb_batch_id,
                idempotency_key=cb_key,
            ),
            session_factory=sf,
        )
        assert b_cb.circuit_breaker_tripped is True
        assert b_cb.failed_count >= 5
        assert b_cb.remaining_count > 0
        assert b_cb.sent_count == 0

        # E. Re-calling with the SAME parent_key skips previously failed students (never re-sends)
        #    and only attempts the remaining unattempted students; a NEW parent_key retries them all.
        set_msg91_client_override(_BatchOkMsg91())
        b_cb_same_key = await send_absent_whatsapp_batch(
            current_user=admin,
            payload=WhatsAppAbsentBatchSendRequest(
                batch_id=cb_batch_id,
                idempotency_key=cb_key,
            ),
            session_factory=sf,
        )
        assert b_cb_same_key.skipped_count == b_cb.failed_count
        assert any(r.reason == "ALREADY_ATTEMPTED_WITH_KEY" for r in b_cb_same_key.results)
        assert b_cb_same_key.sent_count == b_cb.remaining_count
        assert b_cb_same_key.remaining_count == 0

        # Now retry the previously failed ones with a NEW parent_key
        b_cb_new_key = await send_absent_whatsapp_batch(
            current_user=admin,
            payload=WhatsAppAbsentBatchSendRequest(
                batch_id=cb_batch_id,
                idempotency_key=f"cb-retry-{uuid4().hex[:6]}",
            ),
            session_factory=sf,
        )
        assert b_cb_new_key.sent_count == b_cb.failed_count
        assert b_cb_new_key.skipped_count == b_cb.remaining_count
        assert b_cb_new_key.remaining_count == 0
    finally:
        app.dependency_overrides.clear()
        await engine.dispose()
        get_settings.cache_clear()


# ---------------------------------------------------------------------------
# 5. Targeted Phase 2b review fixes:
#    - Repeat API-071 after automated send returns NOTIFICATION_ALREADY_SENT
#    - API-071 sets attendance.updated_by on acceptance
#    - API-072 catches unexpected per-student exception as failed/INTERNAL_ERROR
#    - API-072 treats STALE_QUEUED as skipped (not failed, no circuit breaker trip)
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_api_071_repeat_after_automated_send_returns_notification_already_sent_and_sets_updated_by(monkeypatch):
    inst = _make_inst()
    admin = _make_user("admin", inst.id)
    now = datetime.now(timezone.utc)
    today = today_ist()
    batch = Batch(
        id=uuid4(),
        institute_id=inst.id,
        batch_name="Class 10 B",
        academic_year="2026-27",
        default_monthly_fee=Decimal("1000.00"),
        is_active=True,
        created_by=admin.id,
        updated_by=admin.id,
        created_at=now,
        updated_at=now,
    )
    student = Student(
        id=uuid4(),
        institute_id=inst.id,
        student_code="CP-2026-9901",
        full_name="Repeat Student",
        normalized_full_name="repeat student",
        parent_name="Repeat Parent",
        parent_whatsapp="9876500001",
        batch_id=batch.id,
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
    original_marker = uuid4()
    att = Attendance(
        id=uuid4(),
        institute_id=inst.id,
        attendance_code="ATT-REP-1",
        attendance_date=today,
        batch_id=batch.id,
        student_id=student.id,
        status="Absent",
        alert_sent=False,
        alert_sent_at=None,
        marked_by=original_marker,
        created_by=original_marker,
        updated_by=original_marker,
        created_at=now,
        updated_at=now,
    )

    stored_notifs: list[NotificationLog] = []

    def exec_fn(stmt, p):
        s = str(stmt)
        if "FROM institutes" in s:
            return _FakeResult(value=inst)
        if "FROM batches" in s:
            return _FakeResult(value=batch)
        if "FROM attendance" in s:
            return _FakeResult(value=att)
        if "FROM students" in s:
            return _FakeResult(value=student)
        if "max(" in s.lower() and "notification_logs" in s:
            return _FakeResult(value=max((n.attempt_no for n in stored_notifs), default=0))
        if "FROM notification_logs" in s:
            params = set(str(v) for v in stmt.compile().params.values())
            if "WHERE notification_logs.id =" in s:
                for n in stored_notifs:
                    if str(n.id) in params:
                        return _FakeResult(value=n)
            if "idempotency_key" in s:
                for n in stored_notifs:
                    if n.idempotency_key in params:
                        return _FakeResult(value=n)
            if "status IN" in s:
                for n in stored_notifs:
                    if n.status in ("queued", "sent", "delivered", "read"):
                        return _FakeResult(value=n)
            return _FakeResult(value=None)
        return _FakeResult(value=None)

    def _on_add(obj):
        if isinstance(obj, NotificationLog) and obj not in stored_notifs:
            stored_notifs.append(obj)

    @asynccontextmanager
    async def fake_sf():
        yield _FakeSession(exec_fn, on_add=_on_add)

    monkeypatch.setenv("WHATSAPP_AUTOMATION_ENABLED", "true")
    monkeypatch.setenv("WHATSAPP_PILOT_INSTITUTE_IDS", str(inst.id))
    get_settings.cache_clear()

    class _OkClient:
        async def send_template(self, **kwargs):
            return Msg91SendResult(accepted=True, provider_message_id="rep-msg-1")

    set_msg91_client_override(_OkClient())
    try:
        r1, code1 = await send_absent_whatsapp(
            current_user=admin,
            payload=WhatsAppAbsentSendRequest(attendance_id=att.id, idempotency_key="rep-k1"),
            session_factory=fake_sf,
        )
        assert code1 == 201
        assert r1.status == "sent"
        assert att.alert_sent is True
        assert att.updated_by == admin.id

        # Second call with a NEW key and confirm_resend_manual=False must return NOTIFICATION_ALREADY_SENT
        with pytest.raises(AppException) as exc_info:
            await send_absent_whatsapp(
                current_user=admin,
                payload=WhatsAppAbsentSendRequest(
                    attendance_id=att.id,
                    idempotency_key="rep-k2",
                    confirm_resend_manual=False,
                ),
                session_factory=fake_sf,
            )
        assert exc_info.value.status_code == 409
        assert exc_info.value.error_code == "NOTIFICATION_ALREADY_SENT"
    finally:
        get_settings.cache_clear()


@pytest.mark.asyncio
async def test_api_072_internal_error_isolation_and_stale_queued_skipped(monkeypatch):
    inst = _make_inst()
    admin = _make_user("admin", inst.id)
    now = datetime.now(timezone.utc)
    today = today_ist()
    batch = Batch(
        id=uuid4(),
        institute_id=inst.id,
        batch_name="Class 10 C",
        academic_year="2026-27",
        default_monthly_fee=Decimal("1000.00"),
        is_active=True,
        created_by=admin.id,
        updated_by=admin.id,
        created_at=now,
        updated_at=now,
    )
    students_and_atts = []
    for i in range(3):
        stu = Student(
            id=uuid4(),
            institute_id=inst.id,
            student_code=f"CP-ERR-{i:02d}",
            full_name=f"Stu {i}",
            normalized_full_name=f"stu {i}",
            parent_name=f"Par {i}",
            parent_whatsapp=f"987654300{i}",
            batch_id=batch.id,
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
        att = Attendance(
            id=uuid4(),
            institute_id=inst.id,
            attendance_code=f"ATT-ERR-{i:02d}",
            attendance_date=today,
            batch_id=batch.id,
            student_id=stu.id,
            status="Absent",
            alert_sent=False,
            marked_by=admin.id,
            created_by=admin.id,
            updated_by=admin.id,
            created_at=now,
            updated_at=now,
        )
        students_and_atts.append((att, stu))

    def exec_fn(stmt, p):
        s = str(stmt)
        if "FROM batches" in s:
            return _FakeResult(value=batch)
        if "JOIN students" in s:
            return _FakeResult(rows=students_and_atts)
        return _FakeResult(rows=[])

    @asynccontextmanager
    async def fake_sf():
        yield _FakeSession(exec_fn)

    monkeypatch.setenv("WHATSAPP_AUTOMATION_ENABLED", "true")
    monkeypatch.setenv("WHATSAPP_PILOT_INSTITUTE_IDS", str(inst.id))
    get_settings.cache_clear()

    from app.schemas.notification import WhatsAppAbsentSendResponse
    import app.services.notification_service as ns

    async def fake_send_single(*, current_user, payload, session_factory=None):
        if payload.attendance_id == students_and_atts[0][0].id:
            raise RuntimeError("boom secret detail")
        if payload.attendance_id == students_and_atts[1][0].id:
            return (
                WhatsAppAbsentSendResponse(
                    notification_id=uuid4(),
                    attendance_id=payload.attendance_id,
                    student_id=students_and_atts[1][1].id,
                    status="failed",
                    provider_message_id=None,
                    recipient_last4="3001",
                    error_code="STALE_QUEUED",
                ),
                200,
            )
        return (
            WhatsAppAbsentSendResponse(
                notification_id=uuid4(),
                attendance_id=payload.attendance_id,
                student_id=students_and_atts[2][1].id,
                status="sent",
                provider_message_id="ok-2",
                recipient_last4="3002",
                error_code=None,
            ),
            201,
        )

    monkeypatch.setattr(ns, "send_absent_whatsapp", fake_send_single)
    try:
        resp = await send_absent_whatsapp_batch(
            current_user=admin,
            payload=WhatsAppAbsentBatchSendRequest(
                batch_id=batch.id,
                idempotency_key="err-stale-key",
            ),
            session_factory=fake_sf,
        )
        assert resp.total_eligible == 3
        assert resp.failed_count == 1
        assert resp.skipped_count == 1
        assert resp.sent_count == 1
        assert resp.circuit_breaker_tripped is False
        by_code = {r.student_code: r for r in resp.results}
        assert by_code["CP-ERR-00"].status == "failed"
        assert by_code["CP-ERR-00"].reason == "INTERNAL_ERROR"
        assert by_code["CP-ERR-01"].status == "skipped"
        assert by_code["CP-ERR-01"].reason == "STALE_QUEUED"
        assert by_code["CP-ERR-02"].status == "sent"
    finally:
        get_settings.cache_clear()

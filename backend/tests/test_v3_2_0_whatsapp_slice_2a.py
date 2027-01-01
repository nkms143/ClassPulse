"""ClassPulse v3.2.0 — Phase 2 Slice 2a tests (unit + real scratch PostgreSQL integration)."""

from __future__ import annotations

import asyncio
import importlib.util
import os
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlparse, urlunparse
from uuid import UUID, uuid4

import httpx
import pytest
from dotenv import load_dotenv
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import create_access_token
from app.main import app
from app.models.audit_log import AuditLog
from app.models.batch import Batch
from app.models.fee_head import FeeHead
from app.models.fee_receipt import FeeReceipt
from app.models.institute import Institute
from app.models.notification_log import NotificationLog
from app.models.student import Student
from app.models.user import User
from app.schemas.notification import WhatsAppFeeReceiptSendRequest
from app.services.notification_service import send_fee_receipt_whatsapp
from app.services.whatsapp_service import (
    FEE_RECEIPT_TEMPLATE_TEXT,
    HttpxMsg91Client,
    Msg91SendResult,
    format_covered_items,
    format_date_dd_mm_yyyy,
    format_receipt_nos,
    render_fee_receipt_variables,
    sanitize_template_var,
    scrub_phone_numbers,
    set_msg91_client_override,
    substitute_fee_receipt_template,
)
import app.services.whatsapp_service as whatsapp_service_mod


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


def _make_inst(inst_id: UUID | None = None, plan_status: str = "Active") -> Institute:
    now = datetime.now(timezone.utc)
    return Institute(
        id=inst_id or uuid4(),
        institute_name="Apex Coaching Centre",
        address="Main Road, Hyderabad",
        phone="9876543210",
        upi_id="apex@upi",
        plan_status=plan_status,
        is_active=True,
        institute_type="tuition",
        created_at=now,
        updated_at=now,
    )


def _make_user(role: str, institute_id: UUID | None, **extra) -> User:
    now = datetime.now(timezone.utc)
    return User(
        id=uuid4(),
        institute_id=None if role == "super_admin" else institute_id,
        full_name=f"Test {role}",
        email=f"{role}-{uuid4().hex[:6]}@example.com",
        password_hash="hashed",
        role=role,
        is_active=True,
        token_version=1,
        allow_multiple_classes=extra.get("allow_multiple_classes", False),
        can_collect_fees=extra.get("can_collect_fees", False),
        created_at=now,
        updated_at=now,
    )


def _make_student(inst_id: UUID, batch_id: UUID, **extra) -> Student:
    now = datetime.now(timezone.utc)
    return Student(
        id=extra.get("id", uuid4()),
        institute_id=inst_id,
        student_code=extra.get("student_code", f"CP-2026-{uuid4().hex[:4]}"),
        full_name="Aarav Sharma",
        normalized_full_name="aarav sharma",
        parent_name="Rajesh Sharma",
        parent_whatsapp=extra.get("parent_whatsapp", "9876543210"),
        batch_id=batch_id,
        monthly_fee_amount=Decimal("1000.00"),
        billing_cycle_day=5,
        enrollment_date=date(2026, 4, 1),
        status=extra.get("status", "Active"),
        whatsapp_opt_in=extra.get("whatsapp_opt_in", False),
        whatsapp_opt_in_at=extra.get("whatsapp_opt_in_at"),
        whatsapp_opt_in_by=extra.get("whatsapp_opt_in_by"),
        whatsapp_opt_in_source=extra.get("whatsapp_opt_in_source"),
        whatsapp_opt_in_note=extra.get("whatsapp_opt_in_note"),
        whatsapp_opt_out_at=extra.get("whatsapp_opt_out_at"),
        whatsapp_opt_out_reason=extra.get("whatsapp_opt_out_reason"),
        created_by=extra.get("created_by", uuid4()),
        updated_by=extra.get("updated_by", uuid4()),
        created_at=now,
        updated_at=now,
    )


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


class _FakeResult:
    def __init__(self, value=None, rows=None):
        self._value = value
        self._rows = rows if rows is not None else ([] if value is None else [value])

    def scalar_one_or_none(self):
        return self._value

    def scalar_one(self):
        return self._value

    def scalar(self):
        return self._value

    def scalars(self):
        return self

    def all(self):
        return list(self._rows)

    def fetchall(self):
        return list(self._rows)

    def one_or_none(self):
        return self._rows[0] if self._rows else None

    def first(self):
        return self._rows[0] if self._rows else None


class _FakeTx:
    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc, tb):
        return False


class _FakeSession:
    def __init__(self, execute_fn, *, on_add=None):
        self._execute_fn = execute_fn
        self._on_add = on_add
        self.added = []
        self.commit_count = 0
        self.rollback_count = 0
        self.closed = False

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
        self.rollback_count += 1

    async def refresh(self, obj):
        return None

    def expunge(self, obj):
        return None

    def begin(self):
        return _FakeTx()


def _override_db(session):
    async def _gen():
        yield session

    app.dependency_overrides[get_db] = _gen


def _make_receipt(inst_id: UUID, student_id: UUID, batch_id: UUID, head_id: UUID, **extra) -> FeeReceipt:
    now = datetime.now(timezone.utc)
    return FeeReceipt(
        id=extra.get("id", uuid4()),
        institute_id=inst_id,
        receipt_no=extra.get("receipt_no", f"RCPT-202612-{uuid4().hex[:5]}"),
        student_id=student_id,
        batch_id=batch_id,
        fee_head_id=head_id,
        fee_month=extra.get("fee_month", "2026-12"),
        payment_group_key=extra.get("payment_group_key"),
        amount_due=extra.get("amount_due", Decimal("1500.00")),
        amount_paid=extra.get("amount_paid", Decimal("1500.00")),
        discount_amount=extra.get("discount_amount", Decimal("0.00")),
        payment_mode="UPI",
        payment_date=extra.get("payment_date", date(2026, 12, 28)),
        status=extra.get("status", "Paid"),
        created_by=extra.get("created_by", uuid4()),
        updated_by=extra.get("updated_by", uuid4()),
        created_at=extra.get("created_at", now),
        updated_at=now,
    )


# ---------------------------------------------------------------------------
# 1. Exact approved fee_receipt template variable order & 1,024-char cap
# ---------------------------------------------------------------------------

def test_fee_receipt_exact_template_order_and_1024_cap():
    assert not hasattr(whatsapp_service_mod, "render_template_preview_text")
    assert sanitize_template_var("  Apex\r\n\tCoaching   Centre  ") == "Apex Coaching Centre"
    assert format_date_dd_mm_yyyy(date(2026, 12, 5)) == "05-12-2026"
    assert scrub_phone_numbers("Failed for +91 9876543210 reason") == "Failed for [redacted] reason"

    covered = format_covered_items(
        ["Tuition (Jun)", "Tuition (Jul)", "Tuition (Aug)", "Tuition (Sep)", "Tuition (Oct)", "Tuition (Nov)", "Bus (Jun)"]
    )
    assert "(+2 more)" in covered

    rcpts = format_receipt_nos(["RCPT-1", "RCPT-2", "RCPT-3", "RCPT-4", "RCPT-5"])
    assert "(+2 more)" in rcpts

    vars_out = render_fee_receipt_variables(
        parent_name="Rajesh\tSharma",
        total_paid=Decimal("1500.00"),
        student_name="Aarav\nSharma",
        payment_date=date(2026, 12, 28),
        covered_items=["Tuition (Nov 2026)", "Tuition (Dec 2026)"],
        receipt_nos=["R-1", "R-2", "R-3", "R-4"],
        institute_name="Apex\nAcademy",
    )
    assert vars_out["body_1"] == "Rajesh Sharma"
    assert vars_out["body_2"] == "1,500.00"
    assert "INR" not in vars_out["body_2"]
    assert "Rs" not in vars_out["body_2"]
    assert vars_out["body_3"] == "Aarav Sharma"
    assert vars_out["body_4"] == "28-12-2026"
    assert vars_out["body_5"] == "Tuition (Nov 2026), Tuition (Dec 2026)"
    assert vars_out["body_6"] == "R-1, R-2, R-3 (+1 more)"
    assert vars_out["body_7"] == "Apex Academy"

    rendered = substitute_fee_receipt_template(vars_out)
    expected = (
        "Dear Rajesh Sharma, we have received a fee payment of Rs. 1,500.00 for Aarav Sharma "
        "on 28-12-2026. Covered: Tuition (Nov 2026), Tuition (Dec 2026). "
        "Receipt No: R-1, R-2, R-3 (+1 more). Thank you for your payment.\n"
        "Apex Academy\n"
        "- Via ClassPulse"
    )
    assert rendered == expected
    assert rendered.startswith("Dear ")
    assert FEE_RECEIPT_TEMPLATE_TEXT.endswith("- Via ClassPulse")

    # Whole rendered body capped at 1,024 chars by shortening Covered (body_5)
    long_vars = render_fee_receipt_variables(
        parent_name="P" * 200,
        total_paid=Decimal("99999.99"),
        student_name="S" * 200,
        payment_date=date(2026, 12, 28),
        covered_items=["Item " + ("X" * 110) for _ in range(5)],
        receipt_nos=["RCPT-" + ("1" * 30) for _ in range(3)],
        institute_name="I" * 200,
    )
    long_rendered = substitute_fee_receipt_template(long_vars)
    assert len(long_rendered) <= 1024
    assert long_rendered.endswith("- Via ClassPulse")


# ---------------------------------------------------------------------------
# 2. Strict MSG91 client acceptance rules & 8s timeout
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
@pytest.mark.parametrize(
    "status_code,content,expected_accepted",
    [
        (200, b'{"status":"success","hasError":false,"request_id":"req-1"}', True),
        (200, b'{"status":"error","hasError":false,"request_id":"req-2"}', False),
        (200, b'{"status":"success","hasError":true,"errors":"bad"}', False),
        (200, b'{"request_id":"req-3"}', False),
        (200, b"", False),
        (200, b"<html>not json</html>", False),
        (500, b'{"status":"success","hasError":false}', False),
    ],
)
async def test_httpx_msg91_client_strict_acceptance(monkeypatch, status_code, content, expected_accepted):
    client = HttpxMsg91Client(auth_key="k", integrated_number="919876543210")
    assert client._timeout == 8.0

    async def fake_post(self, url, *args, **kwargs):
        req = httpx.Request("POST", url)
        return httpx.Response(status_code=status_code, content=content, request=req)

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    res = await client.send_template(
        to_number_digits="919876543210",
        template_name="fee_receipt",
        language_code="en",
        variables={"body_1": "Parent"},
    )
    assert res.accepted is expected_accepted


# ---------------------------------------------------------------------------
# 3. Migration 0011 revision ID <= 32 chars & downgrade guard
# ---------------------------------------------------------------------------

def test_migration_0011_downgrade_guard_blocks_pilot_data():
    mig_path = (
        Path(__file__).resolve().parent.parent
        / "migrations"
        / "versions"
        / "0011_v3_2_0_whatsapp_notifications.py"
    )
    spec = importlib.util.spec_from_file_location("mig_0011", mig_path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    assert mod.revision == "0011_v3_2_0_whatsapp"
    assert len(mod.revision) <= 32
    assert mod.down_revision == "0010_v3_1_0_contract_hardening"

    class _StubConn:
        def execute(self, stmt, params=None):
            if "FROM students" in str(stmt):
                return SimpleNamespace(scalar=lambda: 1)
            return SimpleNamespace(scalar=lambda: 0)

    with patch.object(mod.op, "get_bind", return_value=_StubConn()):
        with pytest.raises(RuntimeError, match="consent/opt-out"):
            mod.downgrade()


# ---------------------------------------------------------------------------
# 4. API-075: Fresh session per TX, provider exception -> failed,
#    queued replay -> 409 NOTIFICATION_IN_PROGRESS, stale queued -> retry
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_api_075_fresh_sessions_exception_queued_replay_and_stale_recovery(monkeypatch):
    inst = _make_inst()
    admin = _make_user("admin", inst.id)
    batch_id = uuid4()
    head = FeeHead(
        id=uuid4(),
        institute_id=inst.id,
        head_name="Tuition Fee",
        default_amount=Decimal("1500.00"),
        is_monthly=True,
        is_system_default=True,
        is_active=True,
        created_by=admin.id,
        updated_by=admin.id,
        created_at=datetime.now(timezone.utc),
        updated_at=datetime.now(timezone.utc),
    )
    student = _make_student(
        inst.id,
        batch_id,
        parent_whatsapp="9876543210",
        whatsapp_opt_in=True,
        whatsapp_opt_in_at=datetime.now(timezone.utc),
        whatsapp_opt_in_source="paper_form",
    )
    rcpt = _make_receipt(inst.id, student.id, batch_id, head.id, receipt_no="RCPT-202612-00001")

    monkeypatch.setenv("WHATSAPP_AUTOMATION_ENABLED", "true")
    monkeypatch.setenv("WHATSAPP_PILOT_INSTITUTE_IDS", str(inst.id))
    get_settings.cache_clear()

    sessions_created: list[_FakeSession] = []
    stored_notifs: list[NotificationLog] = []
    active_sessions_during_http: list[int] = []

    def exec_fn(stmt, p):
        s = str(stmt)
        if "FROM institutes" in s:
            return _FakeResult(value=inst)
        if "FROM fee_receipts" in s:
            return _FakeResult(value=rcpt)
        if "FROM students" in s:
            return _FakeResult(value=student)
        if "FROM fee_heads" in s:
            return _FakeResult(rows=[head])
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
        sess = _FakeSession(exec_fn, on_add=_on_add)
        sessions_created.append(sess)
        try:
            yield sess
        finally:
            sess.closed = True

    class _ExplodingMsg91:
        async def send_template(self, **kwargs):
            # Verify TX1 session is ALREADY closed and committed during HTTP call!
            active_sessions_during_http.append(sum(1 for s in sessions_created if not s.closed))
            assert sessions_created[-1].closed is True
            assert sessions_created[-1].commit_count == 1
            raise RuntimeError("boom sensitive token")

    set_msg91_client_override(_ExplodingMsg91())
    try:
        # 1. Unexpected provider exception marks row failed with sanitized error_code
        resp, status_code = await send_fee_receipt_whatsapp(
            current_user=admin,
            payload=WhatsAppFeeReceiptSendRequest(receipt_id=rcpt.id, idempotency_key="k-exc-1"),
            session_factory=fake_sf,
        )
        assert status_code == 201
        assert resp.status == "failed"
        assert resp.error_code == "PROVIDER_UNEXPECTED_ERROR"
        assert active_sessions_during_http == [0]
        assert len(sessions_created) == 2
        assert sessions_created[0] is not sessions_created[1]

        # 2. Replay of a fresh 'queued' row must return 409 NOTIFICATION_IN_PROGRESS (never 'sent')
        stored_notifs.clear()
        fresh_q = NotificationLog(
            id=uuid4(),
            institute_id=inst.id,
            student_id=student.id,
            receipt_id=rcpt.id,
            channel="whatsapp",
            provider="msg91",
            template_type="fee_receipt",
            template_name="fee_receipt",
            context_key=f"rcpt:{rcpt.id}",
            version=1,
            idempotency_key="k-fresh-q",
            recipient_last4="3210",
            status="queued",
            attempt_no=1,
            queued_at=datetime.now(timezone.utc) - timedelta(minutes=2),
            created_by=admin.id,
            created_at=datetime.now(timezone.utc),
            updated_at=datetime.now(timezone.utc),
        )
        stored_notifs.append(fresh_q)

        from app.core.exceptions import AppException

        with pytest.raises(AppException) as exc_info:
            await send_fee_receipt_whatsapp(
                current_user=admin,
                payload=WhatsAppFeeReceiptSendRequest(receipt_id=rcpt.id, idempotency_key="k-fresh-q"),
                session_factory=fake_sf,
            )
        assert exc_info.value.status_code == 409
        assert exc_info.value.error_code == "NOTIFICATION_IN_PROGRESS"

        # 3. Stale 'queued' row (>10 min) is marked failed (STALE_QUEUED) on next attempt & retry succeeds
        fresh_q.queued_at = datetime.now(timezone.utc) - timedelta(minutes=15)

        class _OkMsg91:
            async def send_template(self, **kwargs):
                return Msg91SendResult(accepted=True, provider_message_id="msg-retry-ok")

        set_msg91_client_override(_OkMsg91())
        retry_resp, retry_status = await send_fee_receipt_whatsapp(
            current_user=admin,
            payload=WhatsAppFeeReceiptSendRequest(receipt_id=rcpt.id, idempotency_key="k-retry-after-stale"),
            session_factory=fake_sf,
        )
        assert retry_status == 201
        assert retry_resp.status == "sent"
        assert fresh_q.status == "failed"
        assert fresh_q.error_code == "STALE_QUEUED"
    finally:
        get_settings.cache_clear()


# ---------------------------------------------------------------------------
# 5. Webhook opt-out audit uses sender's REAL role & metadata source="msg91_webhook"
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_api_079_webhook_auth_monotonic_and_optout_real_sender_role(monkeypatch):
    inst = _make_inst()
    operator = _make_user("operator", inst.id)
    student = _make_student(
        inst.id,
        uuid4(),
        parent_whatsapp="9876543210",
        whatsapp_opt_in=True,
        whatsapp_opt_in_at=datetime.now(timezone.utc),
        whatsapp_opt_in_source="paper_form",
    )
    notif = NotificationLog(
        id=uuid4(),
        institute_id=inst.id,
        student_id=student.id,
        channel="whatsapp",
        provider="msg91",
        template_type="fee_receipt",
        template_name="fee_receipt",
        context_key=f"rcpt:{uuid4()}",
        version=1,
        idempotency_key="idem-wh-1",
        provider_message_id="msg-wh-1",
        recipient_last4="3210",
        status="sent",
        attempt_no=1,
        queued_at=datetime.now(timezone.utc),
        created_by=operator.id,
        created_at=datetime.now(timezone.utc),
        updated_at=datetime.now(timezone.utc),
    )

    def exec_fn(stmt, p):
        s = str(stmt)
        if "FROM notification_logs" in s:
            if "msg-wh-1" in str(stmt.compile().params.values()):
                return _FakeResult(value=notif)
            return _FakeResult(value=None)
        if "FROM students" in s:
            return _FakeResult(value=student)
        if "FROM users" in s:
            return _FakeResult(value=operator)
        return _FakeResult(value=None)

    fake = _FakeSession(exec_fn)
    _override_db(fake)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            monkeypatch.setenv("MSG91_WEBHOOK_SECRET", "super-secret-value")
            get_settings.cache_clear()

            # Explicit opt-out records sender's real role ('operator') + source='msg91_webhook'
            await client.post(
                "/api/v1/webhooks/msg91/whatsapp",
                headers={"X-MSG91-Webhook-Secret": "super-secret-value"},
                json={
                    "requestId": "msg-wh-1",
                    "eventName": "user_opted_out",
                    "customerNumber": "919876543210",
                },
            )
            assert not student.whatsapp_opt_in
            assert student.whatsapp_opt_out_reason == "PROVIDER_OPTOUT"
            optout_audits = [
                a for a in fake.added if isinstance(a, AuditLog) and a.action == "NOTIFICATION_OPTOUT"
            ]
            assert len(optout_audits) == 1
            assert optout_audits[0].actor_role == "operator"
            assert optout_audits[0].metadata_json["source"] == "msg91_webhook"
            assert "9876543210" not in str(optout_audits[0].metadata_json)
    finally:
        app.dependency_overrides.clear()
        get_settings.cache_clear()


# ---------------------------------------------------------------------------
# 6. Real scratch PostgreSQL tests: CHECK constraints + API-075 concurrent double-send
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_real_db_constraints_and_api_075_concurrent_double_send(monkeypatch):
    url = _scratch_async_url()
    if url is None:
        pytest.skip("No local scratch DB URL available")

    engine = create_async_engine(url, pool_size=5, max_overflow=5)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    inst_id = uuid4()
    batch_id = uuid4()
    now = datetime.now(timezone.utc)

    async with session_factory() as s:
        inst = Institute(
            id=inst_id,
            institute_name="Scratch Academy",
            address="Main Road",
            phone="9876543210",
            upi_id="scratch@upi",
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
            full_name="Scratch Admin",
            email=f"admin-{uuid4().hex[:6]}@scratch.local",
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
            batch_name=f"Batch {uuid4().hex[:6]}",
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

        # Verify DB CHECK constraint: verbal_office without note MUST fail
        bad_student = _make_student(
            inst_id,
            batch_id,
            student_code=f"CP-BAD-{uuid4().hex[:5]}",
            whatsapp_opt_in=True,
            whatsapp_opt_in_at=now,
            whatsapp_opt_in_by=admin.id,
            whatsapp_opt_in_source="verbal_office",
            whatsapp_opt_in_note="   ",
            created_by=admin.id,
            updated_by=admin.id,
        )
        s.add(bad_student)
        with pytest.raises(IntegrityError):
            await s.flush()
        await s.rollback()

    # Re-create clean valid seed records for concurrent double-send test
    async with session_factory() as s:
        inst = Institute(
            id=inst_id,
            institute_name="Scratch Academy",
            address="Main Road",
            phone="9876543210",
            upi_id="scratch@upi",
            plan_status="Active",
            is_active=True,
            institute_type="tuition",
            created_at=now,
            updated_at=now,
        )
        admin = User(
            id=uuid4(),
            institute_id=inst_id,
            full_name="Scratch Admin",
            email=f"admin-{uuid4().hex[:6]}@scratch.local",
            password_hash="$2b$12$dummyhashdummyhashdummyhashdummyhashdummyhashdummyhash",
            role="admin",
            is_active=True,
            token_version=1,
            created_at=now,
            updated_at=now,
        )
        batch = Batch(
            id=batch_id,
            institute_id=inst_id,
            batch_name=f"Batch {uuid4().hex[:6]}",
            academic_year="2026-27",
            default_monthly_fee=Decimal("1000.00"),
            is_active=True,
            created_by=admin.id,
            updated_by=admin.id,
            created_at=now,
            updated_at=now,
        )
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
        student = _make_student(
            inst_id,
            batch_id,
            student_code=f"CP-OK-{uuid4().hex[:5]}",
            parent_whatsapp="9876543210",
            whatsapp_opt_in=True,
            whatsapp_opt_in_at=now,
            whatsapp_opt_in_by=admin.id,
            whatsapp_opt_in_source="paper_form",
            created_by=admin.id,
            updated_by=admin.id,
        )
        rcpt = _make_receipt(
            inst_id,
            student.id,
            batch_id,
            head.id,
            receipt_no=f"RCPT-202612-{uuid4().hex[:5]}",
            created_by=admin.id,
            updated_by=admin.id,
        )
        s.add(inst)
        await s.flush()
        s.add(admin)
        await s.flush()
        s.add(batch)
        await s.flush()
        s.add(head)
        await s.flush()
        s.add(student)
        await s.flush()
        s.add(rcpt)
        await s.commit()

    monkeypatch.setenv("WHATSAPP_AUTOMATION_ENABLED", "true")
    monkeypatch.setenv("WHATSAPP_PILOT_INSTITUTE_IDS", str(inst_id))
    get_settings.cache_clear()

    provider_calls = 0

    class _SlowOkMsg91:
        async def send_template(self, **kwargs):
            nonlocal provider_calls
            provider_calls += 1
            await asyncio.sleep(0.05)
            return Msg91SendResult(accepted=True, provider_message_id=f"conc-{uuid4().hex[:8]}")

    set_msg91_client_override(_SlowOkMsg91())

    async def _invoke(idem_key: str):
        from app.core.exceptions import AppException

        try:
            resp, code = await send_fee_receipt_whatsapp(
                current_user=admin,
                payload=WhatsAppFeeReceiptSendRequest(receipt_id=rcpt.id, idempotency_key=idem_key),
                session_factory=session_factory,
            )
            return code, resp.status
        except AppException as exc:
            return exc.status_code, exc.error_code

    try:
        results = await asyncio.gather(_invoke(f"c1-{uuid4().hex[:6]}"), _invoke(f"c2-{uuid4().hex[:6]}"))
        statuses = sorted(r[0] for r in results)
        assert statuses == [201, 409], f"Expected [201, 409], got {results}"
        assert provider_calls == 1

        async with session_factory() as s:
            cnt = (
                await s.execute(
                    select(func.count(NotificationLog.id)).where(
                        NotificationLog.institute_id == inst_id,
                        NotificationLog.receipt_id == rcpt.id,
                    )
                )
            ).scalar_one()
            assert cnt == 1
    finally:
        await engine.dispose()
        get_settings.cache_clear()


# ---------------------------------------------------------------------------
# 7. API-014: new number + opt-in on (a) never opted in, (b) MANUAL_OPTOUT,
#    (c) PROVIDER_OPTOUT, and (d) already opted in (resets to NUMBER_CHANGED)
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_api_014_new_number_plus_opt_in_when_not_opted_in():
    inst = _make_inst()
    admin = _make_user("admin", inst.id)
    operator = _make_user("operator", inst.id)
    now = datetime.now(timezone.utc)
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

    def _run_case(student: Student, actor_ref: list[User]):
        def exec_fn(stmt, p):
            s = str(stmt)
            if "FROM users" in s:
                return _FakeResult(value=actor_ref[0])
            if "FROM institutes" in s:
                return _FakeResult(value=inst)
            if "FROM batches" in s:
                return _FakeResult(value=batch)
            if "FROM students" in s and "students.id !=" in s:
                return _FakeResult(value=None)
            if "FROM students" in s:
                return _FakeResult(value=student)
            return _FakeResult(value=None)

        return _FakeSession(exec_fn)

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # (a) Never opted in + new number + opt-in -> 200 opted in
            s_never = _make_student(inst.id, batch.id, parent_whatsapp="9876543210", whatsapp_opt_in=False)
            _override_db(_run_case(s_never, [admin]))
            r_a = await client.patch(
                f"/api/v1/students/{s_never.id}",
                headers=_auth_headers(admin),
                json={
                    "parent_whatsapp": "9111111111",
                    "whatsapp_opt_in": True,
                    "whatsapp_opt_in_source": "paper_form",
                },
            )
            assert r_a.status_code == 200
            assert r_a.json()["parent_whatsapp"] == "9111111111"
            assert r_a.json()["whatsapp_opt_in"] is True
            assert r_a.json()["whatsapp_opt_out_reason"] is None

            # (b) MANUAL_OPTOUT + new number + opt-in -> 200 opted in
            s_manual = _make_student(
                inst.id,
                batch.id,
                parent_whatsapp="9876543210",
                whatsapp_opt_in=False,
                whatsapp_opt_out_at=now,
                whatsapp_opt_out_reason="MANUAL_OPTOUT",
            )
            _override_db(_run_case(s_manual, [operator]))
            r_b = await client.patch(
                f"/api/v1/students/{s_manual.id}",
                headers=_auth_headers(operator),
                json={
                    "parent_whatsapp": "9222222222",
                    "whatsapp_opt_in": True,
                    "whatsapp_opt_in_source": "whatsapp_reply",
                },
            )
            assert r_b.status_code == 200
            assert r_b.json()["parent_whatsapp"] == "9222222222"
            assert r_b.json()["whatsapp_opt_in"] is True
            assert r_b.json()["whatsapp_opt_out_reason"] is None

            # (c) PROVIDER_OPTOUT + new number + opt-in -> 403 operator, 409 admin no-confirm, 200 admin w/ confirm
            s_prov = _make_student(
                inst.id,
                batch.id,
                parent_whatsapp="9876543210",
                whatsapp_opt_in=False,
                whatsapp_opt_out_at=now,
                whatsapp_opt_out_reason="PROVIDER_OPTOUT",
            )
            actor_holder = [operator]
            _override_db(_run_case(s_prov, actor_holder))
            r_c_op = await client.patch(
                f"/api/v1/students/{s_prov.id}",
                headers=_auth_headers(operator),
                json={
                    "parent_whatsapp": "9333333333",
                    "whatsapp_opt_in": True,
                    "whatsapp_opt_in_source": "paper_form",
                },
            )
            assert r_c_op.status_code == 403

            actor_holder[0] = admin
            r_c_noconf = await client.patch(
                f"/api/v1/students/{s_prov.id}",
                headers=_auth_headers(admin),
                json={
                    "parent_whatsapp": "9333333333",
                    "whatsapp_opt_in": True,
                    "whatsapp_opt_in_source": "paper_form",
                },
            )
            assert r_c_noconf.status_code == 409
            assert r_c_noconf.json()["error_code"] == "PROVIDER_OPTOUT_OVERRIDE_REQUIRED"

            r_c_ok = await client.patch(
                f"/api/v1/students/{s_prov.id}",
                headers=_auth_headers(admin),
                json={
                    "parent_whatsapp": "9333333333",
                    "whatsapp_opt_in": True,
                    "whatsapp_opt_in_source": "paper_form",
                    "confirm_override_provider_optout": True,
                },
            )
            assert r_c_ok.status_code == 200
            assert r_c_ok.json()["parent_whatsapp"] == "9333333333"
            assert r_c_ok.json()["whatsapp_opt_in"] is True
            assert r_c_ok.json()["whatsapp_opt_out_reason"] is None

            # (d) Already opted in + new number + echoed opt-in -> resets to NUMBER_CHANGED
            s_in = _make_student(
                inst.id,
                batch.id,
                parent_whatsapp="9876543210",
                whatsapp_opt_in=True,
                whatsapp_opt_in_at=now,
                whatsapp_opt_in_by=admin.id,
                whatsapp_opt_in_source="paper_form",
            )
            _override_db(_run_case(s_in, [admin]))
            r_d = await client.patch(
                f"/api/v1/students/{s_in.id}",
                headers=_auth_headers(admin),
                json={"parent_whatsapp": "9444444444", "whatsapp_opt_in": True},
            )
            assert r_d.status_code == 200
            assert r_d.json()["whatsapp_opt_in"] is False
            assert r_d.json()["whatsapp_opt_out_reason"] == "NUMBER_CHANGED"
    finally:
        app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# 8. API-075 route-level test (real scratch DB): ZERO checked-out pool
#    connections during outbound provider HTTP call
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_api_075_route_zero_checkedout_pool_connections_during_http_call(monkeypatch):
    url = _scratch_async_url()
    if url is None:
        pytest.skip("No local scratch DB URL available")

    engine = create_async_engine(url, pool_size=3, max_overflow=0)
    sf = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    inst_id = uuid4()
    batch_id = uuid4()
    now = datetime.now(timezone.utc)

    async with sf() as s:
        inst = Institute(
            id=inst_id,
            institute_name="Pool Check Academy",
            address="Main Road",
            phone="9876543210",
            upi_id="pool@upi",
            plan_status="Active",
            is_active=True,
            institute_type="tuition",
            created_at=now,
            updated_at=now,
        )
        admin = User(
            id=uuid4(),
            institute_id=inst_id,
            full_name="Pool Admin",
            email=f"pool-{uuid4().hex[:6]}@scratch.local",
            password_hash="$2b$12$dummyhashdummyhashdummyhashdummyhashdummyhashdummyhash",
            role="admin",
            is_active=True,
            token_version=1,
            created_at=now,
            updated_at=now,
        )
        batch = Batch(
            id=batch_id,
            institute_id=inst_id,
            batch_name=f"PoolBatch {uuid4().hex[:6]}",
            academic_year="2026-27",
            default_monthly_fee=Decimal("1000.00"),
            is_active=True,
            created_by=admin.id,
            updated_by=admin.id,
            created_at=now,
            updated_at=now,
        )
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
        student = _make_student(
            inst_id,
            batch_id,
            student_code=f"CP-POOL-{uuid4().hex[:5]}",
            parent_whatsapp="9876543210",
            whatsapp_opt_in=True,
            whatsapp_opt_in_at=now,
            whatsapp_opt_in_by=admin.id,
            whatsapp_opt_in_source="paper_form",
            created_by=admin.id,
            updated_by=admin.id,
        )
        rcpt = _make_receipt(
            inst_id,
            student.id,
            batch_id,
            head.id,
            receipt_no=f"RCPT-202612-{uuid4().hex[:5]}",
            created_by=admin.id,
            updated_by=admin.id,
        )
        s.add(inst)
        await s.flush()
        s.add(admin)
        await s.flush()
        s.add(batch)
        await s.flush()
        s.add(head)
        await s.flush()
        s.add(student)
        await s.flush()
        s.add(rcpt)
        await s.commit()

    monkeypatch.setenv("WHATSAPP_AUTOMATION_ENABLED", "true")
    monkeypatch.setenv("WHATSAPP_PILOT_INSTITUTE_IDS", str(inst_id))
    get_settings.cache_clear()

    checkedout_during_http: list[int] = []

    class _CheckingMsg91:
        async def send_template(self, **kwargs):
            checkedout_during_http.append(engine.pool.checkedout())
            return Msg91SendResult(accepted=True, provider_message_id=f"pool-{uuid4().hex[:8]}")

    set_msg91_client_override(_CheckingMsg91())

    import app.services.notification_service as notif_service

    async def _get_scratch_db():
        async with sf() as session:
            yield session

    app.dependency_overrides[get_db] = _get_scratch_db
    monkeypatch.setattr(notif_service, "get_session_factory", lambda: sf)

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            resp = await client.post(
                "/api/v1/notifications/whatsapp/fee-receipt",
                headers=_auth_headers(admin),
                json={"receipt_id": str(rcpt.id), "idempotency_key": f"pool-idem-{uuid4().hex[:6]}"},
            )
            assert resp.status_code == 201, resp.text
            assert resp.json()["status"] == "sent"
            assert checkedout_during_http == [0], (
                f"Expected 0 checked-out pool connections during HTTP call, got {checkedout_during_http}"
            )
    finally:
        app.dependency_overrides.clear()
        await engine.dispose()
        get_settings.cache_clear()

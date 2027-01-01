"""Adversarial security verification suite for ClassPulse v3.2.0 MSG91 WhatsApp pilot.

Covers Sections 0-6 of the v3.2.0 Red-Team Security Audit:
0. Target & Config Hygiene + backend/scripts/phase3/ + .dockerignore check
1. Cross-Tenant IDOR & Isolation (API-071..078, API-077)
2. RBAC, Privilege Escalation, Kill-Switch & JWT Integrity (including API-068)
3. Input Tampering, Consent Bypass & Injection
4. Spam, Cost Amplification, Batch Bounds, TOCTOU & Real-PG Concurrency
5. Webhook API-079 (Auth Fail-Closed, Pre-Auth Parsing DoS, Monotonic State, Replay/Optout)
6. PII, Secret, Allowlist Leakage & API-002 / API-026 Checks
"""

from __future__ import annotations

import asyncio
import hmac
import inspect
import logging
import os
import re
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlparse, urlunparse
from uuid import UUID, uuid4

import httpx
import jwt as pyjwt
import pytest
from dotenv import load_dotenv
from httpx import ASGITransport, AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import Settings, get_settings
from app.core.database import Base, get_db
from app.core.exceptions import AppException
from app.core.security import create_access_token
from app.core.utils import IST, today_ist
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
from app.schemas.student import StudentCreateRequest, StudentUpdateRequest
from app.services import notification_service
from app.services.notification_service import (
    _normalize_failure_reason,
    send_absent_whatsapp,
    send_absent_whatsapp_batch,
    send_fee_receipt_whatsapp,
    send_marks_whatsapp,
    send_marks_whatsapp_batch,
)
from app.services.whatsapp_service import (
    Msg91SendResult,
    sanitize_template_var,
    set_msg91_client_override,
)

FAKE_PHONE_A = "9000000101"
FAKE_PHONE_B = "9000000202"
FAKE_PHONE_NEW = "9000000303"
DUMMY_HASH = "$2b$12$dummyhashdummyhashdummyhashdummyhashdummyhashdummyhash"


# ---------------------------------------------------------------------------
# Mandatory network isolation & settings hygiene
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _block_msg91_network(monkeypatch):
    """Block all real outbound network requests to MSG91 in every test."""
    orig_async_post = httpx.AsyncClient.post
    orig_sync_post = httpx.Client.post

    async def _guarded_async_post(self, url, *args, **kwargs):
        if "msg91.com" in str(url):
            raise AssertionError(f"Blocked real network call to MSG91: {url}")
        return await orig_async_post(self, url, *args, **kwargs)

    def _guarded_sync_post(self, url, *args, **kwargs):
        if "msg91.com" in str(url):
            raise AssertionError(f"Blocked real sync network call to MSG91: {url}")
        return orig_sync_post(self, url, *args, **kwargs)

    monkeypatch.setattr(httpx.AsyncClient, "post", _guarded_async_post)
    monkeypatch.setattr(httpx.Client, "post", _guarded_sync_post)
    yield
    set_msg91_client_override(None)
    get_settings.cache_clear()


# ---------------------------------------------------------------------------
# Shared helpers & lightweight mocked DB session
# ---------------------------------------------------------------------------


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


class FakeAsyncSession:
    """In-memory programmable AsyncSession stub."""

    def __init__(self, execute_fn=None):
        self._execute_fn = execute_fn
        self.added: list[object] = []
        self.executed_sql: list[str] = []
        self.committed = False
        self.rolled_back = False

    def add(self, obj):
        if getattr(obj, "id", None) is None:
            try:
                obj.id = uuid4()
            except Exception:
                pass
        if getattr(obj, "created_at", None) is None:
            try:
                obj.created_at = datetime.now(timezone.utc)
            except Exception:
                pass
        if getattr(obj, "updated_at", None) is None:
            try:
                obj.updated_at = datetime.now(timezone.utc)
            except Exception:
                pass
        self.added.append(obj)

    def begin(self):
        return _FakeTx()

    async def flush(self):
        return None

    async def commit(self):
        self.committed = True

    async def rollback(self):
        self.rolled_back = True

    async def refresh(self, obj):
        if getattr(obj, "id", None) is None:
            try:
                obj.id = uuid4()
            except Exception:
                pass

    def expunge(self, obj):
        return None

    async def execute(self, stmt, *args, **kwargs):
        sql = str(stmt)
        self.executed_sql.append(sql)
        if self._execute_fn is not None:
            res = self._execute_fn(stmt, sql, self)
            if inspect.isawaitable(res):
                return await res
            return res
        return _FakeResult(None, [])


def _make_inst(inst_id: UUID | None = None, plan_status: str = "Active", is_active: bool = True) -> Institute:
    now = datetime.now(timezone.utc)
    return Institute(
        id=inst_id or uuid4(),
        institute_name="SecTest Academy",
        address="Test Road",
        phone=FAKE_PHONE_A,
        upi_id="sectest@upi",
        plan_status=plan_status,
        is_active=is_active,
        institute_type="tuition",
        trial_ends_at=now + timedelta(days=30),
        created_at=now,
        updated_at=now,
    )


def _make_user(
    inst_id: UUID | None,
    *,
    role: str = "admin",
    can_collect_fees: bool = False,
    is_active: bool = True,
    token_version: int = 1,
) -> User:
    now = datetime.now(timezone.utc)
    return User(
        id=uuid4(),
        institute_id=inst_id,
        full_name=f"Sec {role}",
        email=f"{role}-{uuid4().hex[:6]}@sectest.local",
        password_hash=DUMMY_HASH,
        role=role,
        can_collect_fees=can_collect_fees,
        is_active=is_active,
        token_version=token_version,
        created_at=now,
        updated_at=now,
    )


def _make_student(
    inst_id: UUID,
    batch_id: UUID,
    *,
    phone: str = FAKE_PHONE_A,
    opt_in: bool = True,
    opt_out_reason: str | None = None,
    opt_in_source: str | None = "admission_form",
    status: str = "Active",
    full_name: str = "Test Student",
) -> Student:
    now = datetime.now(timezone.utc)
    return Student(
        id=uuid4(),
        institute_id=inst_id,
        student_code=f"CP-SEC-{uuid4().hex[:4]}",
        full_name=full_name,
        normalized_full_name=full_name.lower(),
        parent_name="Parent Test",
        parent_whatsapp=phone,
        batch_id=batch_id,
        monthly_fee_amount=Decimal("1000.00"),
        billing_cycle_day=5,
        enrollment_date=date(2026, 4, 1),
        status=status,
        whatsapp_opt_in=opt_in,
        whatsapp_opt_in_at=now if opt_in else None,
        whatsapp_opt_in_by=uuid4() if opt_in else None,
        whatsapp_opt_in_source=opt_in_source if opt_in else None,
        whatsapp_opt_in_note=None,
        whatsapp_opt_out_at=now if (not opt_in and opt_out_reason) else None,
        whatsapp_opt_out_reason=opt_out_reason,
        created_by=uuid4(),
        updated_by=uuid4(),
        created_at=now,
        updated_at=now,
    )


def _auth_header(user: User) -> dict[str, str]:
    token, _ = create_access_token(
        user_id=user.id,
        email=user.email,
        full_name=user.full_name,
        role=user.role,
        institute_id=user.institute_id,
        token_version=user.token_version,
    )
    return {"Authorization": f"Bearer {token}"}


def _enable_pilot(monkeypatch, *inst_ids: UUID, window_days: int = 7, webhook_secret: str = "sec-webhook-secret-xyz"):
    monkeypatch.setenv("WHATSAPP_AUTOMATION_ENABLED", "true")
    monkeypatch.setenv("WHATSAPP_PILOT_INSTITUTE_IDS", ",".join(str(i) for i in inst_ids))
    monkeypatch.setenv("WHATSAPP_OPERATOR_RECEIPT_WINDOW_DAYS", str(window_days))
    monkeypatch.setenv("MSG91_WEBHOOK_SECRET", webhook_secret)
    monkeypatch.setenv("MSG91_AUTH_KEY", "fake-msg91-auth-key-never-real")
    monkeypatch.setenv("MSG91_INTEGRATED_NUMBER", "910000000099")
    get_settings.cache_clear()


class _RecordingMsg91Client:
    def __init__(self, *, accepted: bool = True, fail_after: int | None = None, error_code: str = "PROVIDER_FAILURE"):
        self.calls: list[dict] = []
        self.accepted = accepted
        self.fail_after = fail_after
        self.error_code = error_code

    async def send_template(self, **kwargs) -> Msg91SendResult:
        self.calls.append(kwargs)
        if not self.accepted or (self.fail_after is not None and len(self.calls) > self.fail_after):
            return Msg91SendResult(accepted=False, error_code=self.error_code, error_message="simulated failure")
        return Msg91SendResult(accepted=True, provider_message_id=f"req-{uuid4().hex[:12]}")


def _override_db_user_and_inst(user: User, inst: Institute, extra_execute=None):
    """Build a FastAPI app.dependency_overrides[get_db] that resolves auth lookup + custom SQL."""

    async def _get_db_override():
        def _exec(stmt, sql, sess):
            # Auth single-query dependency: fallback branch calls scalar_one_or_none() for User then Institute
            if "FROM users" in sql:
                return _FakeResult(value=user, rows=[user])
            if "FROM institutes" in sql:
                return _FakeResult(value=inst, rows=[inst])
            if extra_execute is not None:
                return extra_execute(stmt, sql, sess)
            return _FakeResult(None, [])

        yield FakeAsyncSession(_exec)

    return _get_db_override


def _make_session_factory(execute_fn):
    sessions: list[FakeAsyncSession] = []

    @asynccontextmanager
    async def _sf():
        s = FakeAsyncSession(execute_fn)
        sessions.append(s)
        yield s

    return _sf, sessions


# ---------------------------------------------------------------------------
# Section 0: Config, Phase3 Scripts & Dockerignore Hygiene
# ---------------------------------------------------------------------------


def test_v32_config_hygiene_and_phase3_scripts():
    assert Settings.model_fields["WHATSAPP_AUTOMATION_ENABLED"].default is False
    assert Settings.model_fields["WHATSAPP_OPERATOR_RECEIPT_WINDOW_DAYS"].default == 7

    repo_root = Path(__file__).resolve().parents[3]
    for env_rel in ("backend/.env.example", "frontend/.env.example", "backend/Dockerfile", ".github/workflows/ci.yml"):
        p = repo_root / env_rel
        if p.exists():
            txt = p.read_text(encoding="utf-8")
            assert "WHATSAPP_AUTOMATION_ENABLED=true" not in txt.lower()
            assert "VITE_WHATSAPP_AUTOMATION_UI=true" not in txt.lower()

    phase3_dir = repo_root / "backend" / "scripts" / "phase3"
    assert phase3_dir.is_dir()
    for py_file in phase3_dir.glob("*.py"):
        src = py_file.read_text(encoding="utf-8")
        assert "live_msg91" not in src.lower() or "probe" in py_file.name
        # No hardcoded real Indian 10-digit mobiles outside obvious 9100000000 dummy
        for m in re.finditer(r'(?<!\d)(?:91)?([6-9]\d{9})(?!\d)', src):
            if m.group(1) == "9100000000":
                continue
            raise AssertionError(f"Potential real mobile number literal {m.group(0)} in {py_file.name}")
        assert not re.search(r'AUTH_KEY\s*=\s*["\'][A-Za-z0-9]{10,}', src)

    probe_src = (phase3_dir / "probe_send.py").read_text(encoding="utf-8")
    assert "PHASE3_TEST_PHONE" in probe_src
    assert "REFUSING to send" in probe_src


def test_v32_dockerignore_excludes_phase3_scripts():
    repo_root = Path(__file__).resolve().parents[3]
    dockerignore = (repo_root / "backend" / ".dockerignore").read_text(encoding="utf-8")
    lines = {ln.strip().rstrip("/") for ln in dockerignore.splitlines() if ln.strip() and not ln.strip().startswith("#")}
    assert "scripts" in lines or "scripts/phase3" in lines


# ---------------------------------------------------------------------------
# Section 1: Cross-Tenant IDOR & Isolation
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_v32_cross_tenant_idor_zero_data_leak_and_no_provider_calls(monkeypatch):
    inst_a = _make_inst()
    inst_b = _make_inst()
    admin_a = _make_user(inst_a.id, role="admin")
    operator_a = _make_user(inst_a.id, role="operator")
    _enable_pilot(monkeypatch, inst_a.id, inst_b.id)

    client_rec = _RecordingMsg91Client()
    set_msg91_client_override(client_rec)

    foreign_att_id = uuid4()
    foreign_batch_id = uuid4()
    foreign_exam_id = uuid4()
    foreign_student_id = uuid4()
    foreign_receipt_id = uuid4()

    # DB returns None for everything queried with inst_a because records belong to inst_b
    sf, _ = _make_session_factory(lambda stmt, sql, sess: _FakeResult(None, []))

    # 1) API-071 absent single (foreign attendance_id)
    with pytest.raises(AppException) as exc1:
        await send_absent_whatsapp(
            current_user=admin_a,
            payload=WhatsAppAbsentSendRequest(attendance_id=foreign_att_id, idempotency_key=f"k1-{uuid4().hex[:6]}"),
            session_factory=sf,
        )
    assert exc1.value.status_code == 404
    assert exc1.value.error_code == "ATTENDANCE_NOT_FOUND"

    # 2) API-072 absent batch (foreign batch_id -> 404 BATCH_NOT_FOUND, zero existence oracle, never touches Inst B)
    with pytest.raises(AppException) as exc2:
        await send_absent_whatsapp_batch(
            current_user=admin_a,
            payload=WhatsAppAbsentBatchSendRequest(batch_id=foreign_batch_id, idempotency_key=f"k2-{uuid4().hex[:6]}"),
            session_factory=sf,
        )
    assert exc2.value.status_code == 404
    assert exc2.value.error_code == "BATCH_NOT_FOUND"

    # 3) API-073 marks single (foreign exam_id)
    with pytest.raises(AppException) as exc3:
        await send_marks_whatsapp(
            current_user=admin_a,
            payload=WhatsAppMarksSendRequest(
                exam_id=foreign_exam_id,
                student_id=foreign_student_id,
                idempotency_key=f"k3-{uuid4().hex[:6]}",
            ),
            session_factory=sf,
        )
    assert exc3.value.status_code == 404
    assert exc3.value.error_code == "EXAM_NOT_FOUND"

    # 4) API-074 marks batch (foreign exam_id)
    with pytest.raises(AppException) as exc4:
        await send_marks_whatsapp_batch(
            current_user=admin_a,
            payload=WhatsAppMarksBatchSendRequest(exam_id=foreign_exam_id, idempotency_key=f"k4-{uuid4().hex[:6]}"),
            session_factory=sf,
        )
    assert exc4.value.status_code == 404
    assert exc4.value.error_code == "EXAM_NOT_FOUND"

    # 5) API-075 fee receipt single & group (foreign receipt_id & payment_group_key for admin & operator)
    for actor in (admin_a, operator_a):
        with pytest.raises(AppException) as exc5a:
            await send_fee_receipt_whatsapp(
                current_user=actor,
                payload=WhatsAppFeeReceiptSendRequest(receipt_id=foreign_receipt_id, idempotency_key=f"k5-{uuid4().hex[:6]}"),
                session_factory=sf,
            )
        assert exc5a.value.status_code == 404
        assert exc5a.value.error_code == "RECEIPT_NOT_FOUND"

        with pytest.raises(AppException) as exc5b:
            await send_fee_receipt_whatsapp(
                current_user=actor,
                payload=WhatsAppFeeReceiptSendRequest(
                    payment_group_key=f"grp:{uuid4().hex}",
                    idempotency_key=f"k5g-{uuid4().hex[:6]}",
                ),
                session_factory=sf,
            )
        assert exc5b.value.status_code == 404
        assert exc5b.value.error_code == "PAYMENT_GROUP_NOT_FOUND"

    # 6) API-078 summary (HTTP route test with foreign exam_id)
    app.dependency_overrides[get_db] = _override_db_user_and_inst(admin_a, inst_a)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            res = await ac.get(f"/api/v1/notifications/whatsapp/exams/{foreign_exam_id}/summary", headers=_auth_header(admin_a))
        assert res.status_code == 404
        assert res.json()["error_code"] == "EXAM_NOT_FOUND"
    finally:
        app.dependency_overrides.clear()

    assert len(client_rec.calls) == 0


@pytest.mark.asyncio
async def test_v32_api076_log_isolation_and_api077_bulk_consent_scoping(monkeypatch):
    inst_a = _make_inst()
    inst_b = _make_inst()
    admin_a = _make_user(inst_a.id, role="admin")
    _enable_pilot(monkeypatch, inst_a.id, inst_b.id)

    foreign_stu_id = uuid4()
    foreign_exam_id = uuid4()
    foreign_batch_id = uuid4()
    own_batch = Batch(
        id=uuid4(), institute_id=inst_a.id, batch_name="OwnB", academic_year="2026-27",
        default_monthly_fee=Decimal("1000.00"), is_active=True, created_by=admin_a.id, updated_by=admin_a.id,
        created_at=datetime.now(timezone.utc), updated_at=datetime.now(timezone.utc),
    )
    captured_sqls: list[str] = []
    batch_lookup_calls = 0

    def _exec(stmt, sql, sess):
        nonlocal batch_lookup_calls
        captured_sqls.append(sql)
        if "count(" in sql.lower() and "notification_logs" in sql:
            return _FakeResult(0)
        if "FROM notification_logs" in sql:
            return _FakeResult(rows=[])
        if "FROM batches" in sql:
            batch_lookup_calls += 1
            if batch_lookup_calls == 1:
                return _FakeResult(None, [])
            return _FakeResult(own_batch)
        if "FROM students" in sql:
            return _FakeResult(rows=[])
        return _FakeResult(None, [])

    app.dependency_overrides[get_db] = _override_db_user_and_inst(admin_a, inst_a, _exec)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            # API-076 with foreign filter IDs must scope strictly to institute_id
            r_logs = await ac.get(
                "/api/v1/notifications/whatsapp",
                params={"student_id": str(foreign_stu_id), "exam_id": str(foreign_exam_id), "page": 1, "page_size": 50},
                headers=_auth_header(admin_a),
            )
            assert r_logs.status_code == 200
            assert r_logs.json()["items"] == []
            assert any("notification_logs.institute_id" in s for s in captured_sqls)

            # API-077 bulk consent targeting foreign batch_id -> 404 BATCH_NOT_FOUND
            r_bulk_foreign_batch = await ac.post(
                "/api/v1/students/whatsapp-consent/bulk",
                json={
                    "batch_id": str(foreign_batch_id),
                    "student_ids": [str(foreign_stu_id)],
                    "consent_source": "paper_form",
                    "consent_note": "Parent signed consent sheet",
                    "confirmed": True,
                },
                headers=_auth_header(admin_a),
            )
            assert r_bulk_foreign_batch.status_code == 404

            # API-077 bulk consent targeting own batch_id with foreign student_ids -> 0 updates
            r_bulk = await ac.post(
                "/api/v1/students/whatsapp-consent/bulk",
                json={
                    "batch_id": str(own_batch.id),
                    "student_ids": [str(foreign_stu_id)],
                    "consent_source": "paper_form",
                    "consent_note": "Parent signed consent sheet",
                    "confirmed": True,
                },
                headers=_auth_header(admin_a),
            )
            assert r_bulk.status_code == 200
            body = r_bulk.json()
            assert body["updated_count"] == 0
    finally:
        app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# Section 2: RBAC, Privilege Escalation, Kill-Switch & JWT Integrity
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_v32_rbac_roles_403_and_api068_hides_whatsapp_consent_fields(monkeypatch):
    inst = _make_inst()
    _enable_pilot(monkeypatch, inst.id)

    teacher_collector = _make_user(inst.id, role="teacher", can_collect_fees=True)
    teacher_plain = _make_user(inst.id, role="teacher", can_collect_fees=False)
    viewer = _make_user(inst.id, role="viewer")
    super_admin = _make_user(None, role="super_admin")

    routes = [
        ("POST", "/api/v1/notifications/whatsapp/absent", {"attendance_id": str(uuid4()), "idempotency_key": "k1"}),
        ("POST", "/api/v1/notifications/whatsapp/absent/batch", {"batch_id": str(uuid4()), "idempotency_key": "k2"}),
        ("POST", "/api/v1/notifications/whatsapp/marks", {"exam_id": str(uuid4()), "student_id": str(uuid4()), "idempotency_key": "k3"}),
        ("POST", "/api/v1/notifications/whatsapp/marks/batch", {"exam_id": str(uuid4()), "idempotency_key": "k4"}),
        ("POST", "/api/v1/notifications/whatsapp/fee-receipt", {"receipt_id": str(uuid4()), "idempotency_key": "k5"}),
        ("GET", "/api/v1/notifications/whatsapp", None),
        ("GET", f"/api/v1/notifications/whatsapp/exams/{uuid4()}/summary", None),
        ("POST", "/api/v1/students/whatsapp-consent/bulk", {"student_ids": [str(uuid4())], "whatsapp_opt_in": False}),
    ]

    for actor in (teacher_collector, teacher_plain, viewer, super_admin):
        app.dependency_overrides[get_db] = _override_db_user_and_inst(actor, inst)
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                hdrs = _auth_header(actor)
                for method, path, payload in routes:
                    res = await ac.request(method, path, json=payload, headers=hdrs)
                    assert res.status_code == 403, f"Expected 403 for {actor.role} on {method} {path}, got {res.status_code}"
        finally:
            app.dependency_overrides.clear()

    # API-068 GET /api/v1/teacher/students must NOT expose whatsapp_opt_* fields
    batch = Batch(
        id=uuid4(),
        institute_id=inst.id,
        batch_name="B1",
        academic_year="2026-27",
        default_monthly_fee=Decimal("1000.00"),
        is_active=True,
        created_by=uuid4(),
        updated_by=uuid4(),
        created_at=datetime.now(timezone.utc),
        updated_at=datetime.now(timezone.utc),
    )
    stu = _make_student(inst.id, batch.id, opt_in=True)

    def _exec_teacher_students(stmt, sql, sess):
        if "FROM teacher_batches" in sql:
            return _FakeResult(rows=[batch.id])
        if "FROM batches" in sql:
            return _FakeResult(rows=[batch])
        if "FROM students" in sql:
            return _FakeResult(rows=[stu])
        return _FakeResult(None, [])

    app.dependency_overrides[get_db] = _override_db_user_and_inst(teacher_collector, inst, _exec_teacher_students)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            r_ts = await ac.get("/api/v1/teacher/students", headers=_auth_header(teacher_collector))
        assert r_ts.status_code == 200
        text = r_ts.text
        assert "whatsapp_opt_" not in text
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_v32_operator_rbac_and_filter_tampering(monkeypatch):
    inst = _make_inst()
    _enable_pilot(monkeypatch, inst.id)
    operator = _make_user(inst.id, role="operator")
    batch = Batch(
        id=uuid4(), institute_id=inst.id, batch_name="B1", academic_year="2026-27",
        default_monthly_fee=Decimal("1000.00"), is_active=True, created_by=operator.id, updated_by=operator.id,
        created_at=datetime.now(timezone.utc), updated_at=datetime.now(timezone.utc),
    )
    stu = _make_student(inst.id, batch.id, opt_in=False, opt_out_reason="PROVIDER_OPTOUT")

    def _exec(stmt, sql, sess):
        if "FROM students" in sql:
            return _FakeResult(stu)
        if "FROM batches" in sql:
            return _FakeResult(batch)
        if "count(" in sql.lower() and "notification_logs" in sql:
            return _FakeResult(0)
        return _FakeResult(None, [])

    app.dependency_overrides[get_db] = _override_db_user_and_inst(operator, inst, _exec)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            hdrs = _auth_header(operator)
            for method, path, payload in (
                ("POST", "/api/v1/notifications/whatsapp/absent", {"attendance_id": str(uuid4()), "idempotency_key": "k1"}),
                ("POST", "/api/v1/notifications/whatsapp/absent/batch", {"batch_id": str(uuid4()), "idempotency_key": "k2"}),
                ("POST", "/api/v1/notifications/whatsapp/marks", {"exam_id": str(uuid4()), "student_id": str(uuid4()), "idempotency_key": "k3"}),
                ("POST", "/api/v1/notifications/whatsapp/marks/batch", {"exam_id": str(uuid4()), "idempotency_key": "k4"}),
                ("GET", f"/api/v1/notifications/whatsapp/exams/{uuid4()}/summary", None),
                ("POST", "/api/v1/students/whatsapp-consent/bulk", {"student_ids": [str(uuid4())], "whatsapp_opt_in": True}),
            ):
                res = await ac.request(method, path, json=payload, headers=hdrs)
                assert res.status_code == 403

            # API-076 operator template_type tampering
            assert (await ac.get("/api/v1/notifications/whatsapp?template_type=absent_inform", headers=hdrs)).status_code == 403
            assert (await ac.get("/api/v1/notifications/whatsapp?template_type=marks_secured", headers=hdrs)).status_code == 403
            assert (await ac.get("/api/v1/notifications/whatsapp?template_type=", headers=hdrs)).status_code == 422
            # Duplicated query param: last wins (fee_receipt -> 200 scoped to fee_receipt; reverse -> 403)
            r_dup = await ac.get(
                "/api/v1/notifications/whatsapp?template_type=fee_receipt&template_type=absent_inform",
                headers=hdrs,
            )
            assert r_dup.status_code == 403
            assert (await ac.get("/api/v1/notifications/whatsapp", headers=hdrs)).status_code == 200

            # API-014 operator cannot override PROVIDER_OPTOUT
            r_ovr = await ac.patch(
                f"/api/v1/students/{stu.id}",
                json={
                    "whatsapp_opt_in": True,
                    "whatsapp_opt_in_source": "paper_form",
                    "confirm_override_provider_optout": True,
                },
                headers=hdrs,
            )
            assert r_ovr.status_code == 403
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_v32_operator_receipt_window_edge_cases(monkeypatch):
    inst = _make_inst()
    _enable_pilot(monkeypatch, inst.id, window_days=0)
    operator = _make_user(inst.id, role="operator")
    batch_id = uuid4()
    head_id = uuid4()
    stu = _make_student(inst.id, batch_id, opt_in=True)

    # Just before today IST midnight: today_ist() at 00:00 IST minus 1 minute -> yesterday IST!
    today_midnight_ist = datetime.combine(today_ist(), datetime.min.time(), tzinfo=IST)
    yesterday_2359_utc = (today_midnight_ist - timedelta(minutes=1)).astimezone(timezone.utc)
    today_0001_utc = (today_midnight_ist + timedelta(minutes=1)).astimezone(timezone.utc)

    old_rcpt = FeeReceipt(
        id=uuid4(),
        institute_id=inst.id,
        receipt_no="RCPT-OLD",
        student_id=stu.id,
        batch_id=batch_id,
        fee_head_id=head_id,
        fee_month="2026-12",
        idempotency_key="r-old",
        payment_group_key="grp:edge1",
        amount_due=Decimal("500.00"),
        amount_paid=Decimal("500.00"),
        discount_amount=Decimal("0.00"),
        payment_mode="Cash",
        payment_date=today_ist(),
        status="Paid",
        created_by=operator.id,
        updated_by=operator.id,
        created_at=yesterday_2359_utc,
        updated_at=yesterday_2359_utc,
    )
    new_rcpt = FeeReceipt(
        id=uuid4(),
        institute_id=inst.id,
        receipt_no="RCPT-NEW",
        student_id=stu.id,
        batch_id=batch_id,
        fee_head_id=head_id,
        fee_month="2027-01",
        idempotency_key="r-new",
        payment_group_key="grp:edge1",
        amount_due=Decimal("500.00"),
        amount_paid=Decimal("500.00"),
        discount_amount=Decimal("0.00"),
        payment_mode="Cash",
        payment_date=today_ist(),
        status="Paid",
        created_by=operator.id,
        updated_by=operator.id,
        created_at=today_0001_utc,
        updated_at=today_0001_utc,
    )

    # Bulk group contains BOTH old (23:59 yesterday IST) and new (00:01 today IST) -> MIN(created_at) fails window=0!
    def _exec_bulk(stmt, sql, sess):
        if "FROM notification_logs" in sql:
            return _FakeResult(None, [])
        if "FROM fee_receipts" in sql:
            return _FakeResult(rows=[old_rcpt, new_rcpt])
        return _FakeResult(None, [])

    sf_bulk, _ = _make_session_factory(_exec_bulk)
    with pytest.raises(AppException) as exc:
        await send_fee_receipt_whatsapp(
            current_user=operator,
            payload=WhatsAppFeeReceiptSendRequest(payment_group_key="grp:edge1", idempotency_key=f"op-{uuid4().hex[:6]}"),
            session_factory=sf_bulk,
        )
    assert exc.value.status_code == 403
    assert exc.value.error_code == "OPERATOR_RECEIPT_WINDOW_EXCEEDED"


@pytest.mark.asyncio
async def test_v32_killswitch_suspended_trial_expired_and_jwt_tampering(monkeypatch):
    inst_active = _make_inst(plan_status="Active")
    admin = _make_user(inst_active.id, role="admin")

    # 1) Kill-switch OFF -> 403 WHATSAPP_AUTOMATION_DISABLED BEFORE any DB session opens!
    monkeypatch.setenv("WHATSAPP_AUTOMATION_ENABLED", "false")
    monkeypatch.setenv("WHATSAPP_PILOT_INSTITUTE_IDS", str(inst_active.id))
    get_settings.cache_clear()

    db_opened = False

    @asynccontextmanager
    async def _fail_if_db_opened():
        nonlocal db_opened
        db_opened = True
        yield FakeAsyncSession()

    for call in (
        lambda: send_fee_receipt_whatsapp(
            current_user=admin,
            payload=WhatsAppFeeReceiptSendRequest(receipt_id=uuid4(), idempotency_key="ks1"),
            session_factory=_fail_if_db_opened,
        ),
        lambda: send_absent_whatsapp(
            current_user=admin,
            payload=WhatsAppAbsentSendRequest(attendance_id=uuid4(), idempotency_key="ks2"),
            session_factory=_fail_if_db_opened,
        ),
        lambda: send_absent_whatsapp_batch(
            current_user=admin,
            payload=WhatsAppAbsentBatchSendRequest(batch_id=uuid4(), idempotency_key="ks3"),
            session_factory=_fail_if_db_opened,
        ),
        lambda: send_marks_whatsapp(
            current_user=admin,
            payload=WhatsAppMarksSendRequest(exam_id=uuid4(), student_id=uuid4(), idempotency_key="ks4"),
            session_factory=_fail_if_db_opened,
        ),
        lambda: send_marks_whatsapp_batch(
            current_user=admin,
            payload=WhatsAppMarksBatchSendRequest(exam_id=uuid4(), idempotency_key="ks5"),
            session_factory=_fail_if_db_opened,
        ),
    ):
        with pytest.raises(AppException) as exc:
            await call()
        assert exc.value.status_code == 403
        assert exc.value.error_code == "WHATSAPP_AUTOMATION_DISABLED"
    assert db_opened is False

    # 2) Non-allowlisted institute -> 403 WHATSAPP_AUTOMATION_DISABLED before DB insert
    other_inst = _make_inst()
    _enable_pilot(monkeypatch, other_inst.id)
    with pytest.raises(AppException) as exc_allow:
        await send_fee_receipt_whatsapp(
            current_user=admin,
            payload=WhatsAppFeeReceiptSendRequest(receipt_id=uuid4(), idempotency_key="ks6"),
            session_factory=_fail_if_db_opened,
        )
    assert exc_allow.value.status_code == 403
    assert exc_allow.value.error_code == "WHATSAPP_AUTOMATION_DISABLED"
    assert db_opened is False

    # 3) Suspended / Trial_Expired + JWT tampering (forged sig, expired, missing token_version, role claim mismatch)
    _enable_pilot(monkeypatch, inst_active.id)
    settings = get_settings()
    expired_trial_inst = _make_inst(inst_id=inst_active.id, plan_status="Trial")
    expired_trial_inst.trial_ends_at = datetime.now(timezone.utc) - timedelta(days=1)
    suspended_inst = _make_inst(inst_id=inst_active.id, plan_status="Suspended")
    for bad_inst, expected_code in ((suspended_inst, "INSTITUTE_SUSPENDED"), (expired_trial_inst, "TRIAL_EXPIRED")):
        app.dependency_overrides[get_db] = _override_db_user_and_inst(admin, bad_inst)
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                r = await ac.get("/api/v1/notifications/whatsapp", headers=_auth_header(admin))
                assert r.status_code == 403
                assert r.json()["error_code"] == expected_code
        finally:
            app.dependency_overrides.clear()

    # Forged / expired / tampered JWT
    viewer_db = _make_user(inst_active.id, role="viewer")
    app.dependency_overrides[get_db] = _override_db_user_and_inst(viewer_db, inst_active)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            forged = pyjwt.encode(
                {"sub": str(viewer_db.id), "role": "admin", "institute_id": str(inst_active.id), "token_version": 1,
                 "exp": int((datetime.now(timezone.utc) + timedelta(hours=1)).timestamp())},
                "wrong-secret-key",
                algorithm="HS256",
            )
            assert (await ac.get("/api/v1/notifications/whatsapp", headers={"Authorization": f"Bearer {forged}"})).status_code == 401

            expired = pyjwt.encode(
                {"sub": str(viewer_db.id), "role": "viewer", "institute_id": str(inst_active.id), "token_version": 1,
                 "exp": int((datetime.now(timezone.utc) - timedelta(minutes=5)).timestamp())},
                settings.JWT_SECRET_KEY,
                algorithm=settings.JWT_ALGORITHM,
            )
            assert (await ac.get("/api/v1/notifications/whatsapp", headers={"Authorization": f"Bearer {expired}"})).status_code == 401

            no_tv = pyjwt.encode(
                {"sub": str(viewer_db.id), "role": "viewer", "institute_id": str(inst_active.id),
                 "exp": int((datetime.now(timezone.utc) + timedelta(hours=1)).timestamp())},
                settings.JWT_SECRET_KEY,
                algorithm=settings.JWT_ALGORITHM,
            )
            assert (await ac.get("/api/v1/notifications/whatsapp", headers={"Authorization": f"Bearer {no_tv}"})).status_code == 401

            # Role escalation claim inside valid token against DB viewer -> dependencies rejects user.role != token_role with 401
            escalated = pyjwt.encode(
                {"sub": str(viewer_db.id), "role": "admin", "institute_id": str(inst_active.id), "token_version": 1,
                 "exp": int((datetime.now(timezone.utc) + timedelta(hours=1)).timestamp())},
                settings.JWT_SECRET_KEY,
                algorithm=settings.JWT_ALGORITHM,
            )
            assert (await ac.get("/api/v1/notifications/whatsapp", headers={"Authorization": f"Bearer {escalated}"})).status_code == 401
    finally:
        app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# Section 3: Input Tampering, Consent Bypass & Injection
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_v32_readonly_consent_fields_422_and_provider_optout_number_changed_invariants(monkeypatch):
    # Read-only consent fields rejected with ValueError -> 422
    for ro_field in ("whatsapp_opt_in_at", "whatsapp_opt_in_by", "whatsapp_opt_out_at", "whatsapp_opt_out_reason"):
        with pytest.raises(Exception):
            StudentCreateRequest(
                full_name="Test Stu",
                parent_name="Parent",
                parent_whatsapp=FAKE_PHONE_A,
                batch_id=uuid4(),
                enrollment_date=date(2026, 4, 1),
                **{ro_field: "tamper"},
            )
        with pytest.raises(Exception):
            StudentUpdateRequest(**{ro_field: "tamper"})

    # Test API-014 invariants via HTTP route with FakeAsyncSession
    inst = _make_inst()
    admin = _make_user(inst.id, role="admin")
    batch = Batch(
        id=uuid4(), institute_id=inst.id, batch_name="B-Inv", academic_year="2026-27",
        default_monthly_fee=Decimal("1000.00"), is_active=True, created_by=admin.id, updated_by=admin.id,
        created_at=datetime.now(timezone.utc), updated_at=datetime.now(timezone.utc),
    )
    stu_opt_in = _make_student(inst.id, batch.id, phone=FAKE_PHONE_A, opt_in=True)
    stu_provider_out = _make_student(inst.id, batch.id, phone=FAKE_PHONE_A, opt_in=False, opt_out_reason="PROVIDER_OPTOUT")

    # 1) Phone edit with whatsapp_opt_in=True MUST reset to NUMBER_CHANGED
    def _exec_stu1(stmt, sql, sess):
        if "FROM students" in sql:
            if "students.id !=" in sql:
                return _FakeResult(None, [])
            return _FakeResult(stu_opt_in)
        if "FROM batches" in sql:
            return _FakeResult(batch)
        return _FakeResult(None, [])

    app.dependency_overrides[get_db] = _override_db_user_and_inst(admin, inst, _exec_stu1)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            r1 = await ac.patch(
                f"/api/v1/students/{stu_opt_in.id}",
                json={
                    "parent_whatsapp": FAKE_PHONE_NEW,
                    "whatsapp_opt_in": True,
                    "whatsapp_opt_in_source": "paper_form",
                },
                headers=_auth_header(admin),
            )
        assert r1.status_code == 200
        d1 = r1.json()
        assert d1["whatsapp_opt_in"] is False
        assert d1["whatsapp_opt_out_reason"] == "NUMBER_CHANGED"
    finally:
        app.dependency_overrides.clear()

    # 2) Phone edit on PROVIDER_OPTOUT row MUST NEVER clear PROVIDER_OPTOUT
    def _exec_stu2(stmt, sql, sess):
        if "FROM students" in sql:
            if "students.id !=" in sql:
                return _FakeResult(None, [])
            return _FakeResult(stu_provider_out)
        if "FROM batches" in sql:
            return _FakeResult(batch)
        return _FakeResult(None, [])

    app.dependency_overrides[get_db] = _override_db_user_and_inst(admin, inst, _exec_stu2)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            r2 = await ac.patch(
                f"/api/v1/students/{stu_provider_out.id}",
                json={"parent_whatsapp": FAKE_PHONE_NEW},
                headers=_auth_header(admin),
            )
        assert r2.status_code == 200
        d2 = r2.json()
        assert d2["whatsapp_opt_in"] is False
        assert d2["whatsapp_opt_out_reason"] == "PROVIDER_OPTOUT"
    finally:
        app.dependency_overrides.clear()

    # 3) API-077 bulk consent MUST NEVER clear PROVIDER_OPTOUT
    def _exec_bulk(stmt, sql, sess):
        if "FROM batches" in sql:
            return _FakeResult(batch)
        if "FROM students" in sql:
            return _FakeResult(rows=[stu_provider_out])
        return _FakeResult(None, [])

    app.dependency_overrides[get_db] = _override_db_user_and_inst(admin, inst, _exec_bulk)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            r3 = await ac.post(
                "/api/v1/students/whatsapp-consent/bulk",
                json={
                    "batch_id": str(batch.id),
                    "student_ids": [str(stu_provider_out.id)],
                    "consent_source": "paper_form",
                    "consent_note": "Parent signed consent form",
                    "confirmed": True,
                },
                headers=_auth_header(admin),
            )
        assert r3.status_code == 200
        b3 = r3.json()
        assert b3["updated_count"] == 0
        assert b3["skipped_provider_optout_count"] == 1
        assert stu_provider_out.whatsapp_opt_out_reason == "PROVIDER_OPTOUT"
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_v32_server_authoritative_payloads_and_voided_receipts(monkeypatch):
    inst = _make_inst()
    admin = _make_user(inst.id, role="admin")
    _enable_pilot(monkeypatch, inst.id)
    rec = _RecordingMsg91Client()
    set_msg91_client_override(rec)

    stu = _make_student(inst.id, uuid4(), phone=FAKE_PHONE_A, opt_in=True)
    voided = FeeReceipt(
        id=uuid4(),
        institute_id=inst.id,
        receipt_no="RCPT-V1",
        student_id=stu.id,
        batch_id=stu.batch_id,
        fee_head_id=uuid4(),
        fee_month="2026-12",
        idempotency_key="v1",
        amount_due=Decimal("500.00"),
        amount_paid=Decimal("500.00"),
        discount_amount=Decimal("0.00"),
        payment_mode="Cash",
        payment_date=today_ist(),
        status="Voided",
        created_by=admin.id,
        updated_by=admin.id,
        created_at=datetime.now(timezone.utc),
        updated_at=datetime.now(timezone.utc),
    )
    sf, _ = _make_session_factory(
        lambda stmt, sql, sess: _FakeResult(voided) if "FROM fee_receipts" in sql else _FakeResult(None, [])
    )
    with pytest.raises(AppException) as exc:
        await send_fee_receipt_whatsapp(
            current_user=admin,
            payload=WhatsAppFeeReceiptSendRequest(receipt_id=voided.id, idempotency_key="try-void"),
            session_factory=sf,
        )
    assert exc.value.status_code == 400
    assert exc.value.error_code == "ALL_RECEIPTS_VOIDED"
    assert len(rec.calls) == 0


def test_v32_template_var_sanitization_basic_and_lengths():
    cleaned = sanitize_template_var("Aarav\r\n\tSharma     Test")
    assert "\r" not in cleaned and "\n" not in cleaned and "\t" not in cleaned
    assert "  " not in cleaned
    assert len(sanitize_template_var("A" * 1500)) <= 1024

    for bad_key in ("", "   ", "a" * 81):
        with pytest.raises(Exception):
            WhatsAppAbsentBatchSendRequest(batch_id=uuid4(), idempotency_key=bad_key)
        with pytest.raises(Exception):
            WhatsAppMarksBatchSendRequest(exam_id=uuid4(), idempotency_key=bad_key)


def test_v32_template_var_strips_control_chars_and_unicode_bidi_marks():
    crafted = "Aarav\x00\x07\x1b[31m\x7f\x85\x9f\u200e\u202eamrahS\u202c\u2066test\u2069\u200f"
    cleaned = sanitize_template_var(crafted)
    for ch in ("\x00", "\x07", "\x1b", "\x7f", "\x85", "\x9f", "\u200e", "\u200f", "\u202a", "\u202e", "\u202c", "\u2066", "\u2069"):
        assert ch not in cleaned

    # Indic ZWJ (\u200d) and ZWNJ (\u200c) MUST be preserved while control/bidi chars are stripped
    indic_zwj_zwnj = "അവൻ\u200d क\u200cख\x00\u202e"
    cleaned_indic = sanitize_template_var(indic_zwj_zwnj)
    assert "\u200d" in cleaned_indic
    assert "\u200c" in cleaned_indic
    assert "\x00" not in cleaned_indic and "\u202e" not in cleaned_indic

    from app.services.whatsapp_service import render_absent_inform_variables, render_marks_secured_variables

    v_abs = render_absent_inform_variables(
        parent_name="Parent\x07\u202eName",
        student_name="അവൻ\u200d\x1b",
        batch_name="Batch\u2066A",
        attendance_date=date(2026, 12, 31),
        institute_name="Academy\x7f\u200f",
    )
    for val in v_abs.values():
        assert not any(c in val for c in ("\x07", "\x1b", "\x7f", "\u202e", "\u2066", "\u200f"))
    assert "\u200d" in v_abs["body_2"]

    v_mrk = render_marks_secured_variables(
        parent_name="P\x00",
        exam_name="Mid\u202eTerm",
        exam_date=date(2026, 12, 31),
        student_name="क\u200cख",
        source_result_text="45/50",
        institute_name="Inst\x9f",
    )
    assert "\x00" not in v_mrk["body_1"] and "\u202e" not in v_mrk["body_2"] and "\x9f" not in v_mrk["body_6"]
    assert "\u200c" in v_mrk["body_4"]


# ---------------------------------------------------------------------------
# Section 4: Spam, Cost Amplification, Batch Bounds, TOCTOU & Concurrency
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_v32_fresh_idempotency_key_dedupe_and_marks_version_rule(monkeypatch):
    inst = _make_inst()
    admin = _make_user(inst.id, role="admin")
    _enable_pilot(monkeypatch, inst.id)
    rec = _RecordingMsg91Client()
    set_msg91_client_override(rec)

    exam_id = uuid4()
    batch_id = uuid4()
    stu = _make_student(inst.id, batch_id, opt_in=True)
    now = datetime.now(timezone.utc)
    exam = Exam(
        id=exam_id,
        institute_id=inst.id,
        batch_id=batch_id,
        exam_name="Unit Test",
        exam_date=today_ist(),
        max_marks=Decimal("50.00"),
        created_by=admin.id,
        updated_by=admin.id,
        created_at=now,
        updated_at=now,
    )
    score = ExamScore(
        id=uuid4(),
        institute_id=inst.id,
        exam_id=exam_id,
        student_id=stu.id,
        marks_obtained=Decimal("40.00"),
        is_absent=False,
        alert_sent=True,
        created_by=admin.id,
        updated_by=admin.id,
        created_at=now - timedelta(hours=1),
        updated_at=now,  # newer timestamp, BUT same source_result_text ("40/50")!
    )
    prior_sent = NotificationLog(
        id=uuid4(),
        institute_id=inst.id,
        student_id=stu.id,
        exam_id=exam_id,
        channel="whatsapp",
        provider="msg91",
        template_type="marks_secured",
        template_name="marks_secured",
        context_key=f"mrk:{exam_id}:v1",
        version=1,
        idempotency_key="prev-key",
        recipient_last4="0101",
        status="sent",
        attempt_no=1,
        source_score_updated_at=now - timedelta(minutes=10),
        source_result_text="40/50",
        queued_at=now - timedelta(minutes=5),
        created_by=admin.id,
        created_at=now - timedelta(minutes=5),
        updated_at=now - timedelta(minutes=5),
    )

    def _exec(stmt, sql, sess):
        if "FROM notification_logs" in sql and "notification_logs.idempotency_key =" in sql:
            return _FakeResult(None, [])
        if "FROM exams" in sql:
            return _FakeResult(exam)
        if "FROM students" in sql and "batches" not in sql:
            if "FOR UPDATE" in sql:
                return _FakeResult(stu)
            return _FakeResult(rows=[stu])
        if "FROM exam_scores" in sql:
            return _FakeResult(rows=[score])
        if "FROM attendance" in sql:
            return _FakeResult(rows=[])
        if "FROM notification_logs" in sql:
            return _FakeResult(rows=[prior_sent])
        return _FakeResult(None, [])

    sf, _ = _make_session_factory(_exec)
    with pytest.raises(AppException) as exc:
        await send_marks_whatsapp(
            current_user=admin,
            payload=WhatsAppMarksSendRequest(exam_id=exam_id, student_id=stu.id, idempotency_key="fresh-abuse-key"),
            session_factory=sf,
        )
    assert exc.value.status_code == 409
    assert exc.value.error_code == "NOTIFICATION_ALREADY_SENT"
    assert len(rec.calls) == 0


@pytest.mark.asyncio
async def test_v32_batch_50_cap_skipped_no_slot_consumption_and_circuit_breaker(monkeypatch):
    inst = _make_inst()
    admin = _make_user(inst.id, role="admin")
    _enable_pilot(monkeypatch, inst.id)

    # 10 opted-out (skipped) + 55 eligible = 65 total absent students; cap must send 50 and defer 5
    batch_id = uuid4()
    students = []
    att_rows = []
    now = datetime.now(timezone.utc)
    for idx in range(65):
        opt_in = idx >= 10
        stu = _make_student(inst.id, batch_id, opt_in=opt_in, full_name=f"Stu {idx:02d}")
        stu.student_code = f"CP-{idx:03d}"
        students.append(stu)
        att_rows.append(
            Attendance(
                id=uuid4(),
                institute_id=inst.id,
                student_id=stu.id,
                batch_id=batch_id,
                attendance_date=today_ist(),
                status="Absent",
                alert_sent=False,
                created_by=admin.id,
                updated_by=admin.id,
                created_at=now,
                updated_at=now,
            )
        )

    rec = _RecordingMsg91Client(accepted=True)
    set_msg91_client_override(rec)

    stu_by_id = {s.id: s for s in students}
    att_by_id = {a.id: a for a in att_rows}
    batch = Batch(
        id=batch_id, institute_id=inst.id, batch_name="Batch Cap", academic_year="2026-27",
        default_monthly_fee=Decimal("1000.00"), is_active=True, created_by=admin.id, updated_by=admin.id,
        created_at=now, updated_at=now,
    )
    notifs_by_id: dict[UUID, NotificationLog] = {}

    async def _fake_single_absent(*, current_user, payload, session_factory=None):
        from app.services.whatsapp_service import get_msg91_client

        a = att_by_id[payload.attendance_id]
        s = stu_by_id[a.student_id]
        res = await get_msg91_client().send_template(student_id=s.id)
        nid = uuid4()
        return SimpleNamespace(
            notification_id=nid,
            attendance_id=a.id,
            student_id=s.id,
            status="sent" if res.accepted else "failed",
            provider_message_id=res.provider_message_id,
            recipient_last4=s.parent_whatsapp[-4:],
            error_code=res.error_code,
        ), 201

    monkeypatch.setattr(notification_service, "send_absent_whatsapp", _fake_single_absent)

    def _exec(stmt, sql, sess):
        if "FROM batches" in sql:
            return _FakeResult(batch)
        if "FROM attendance" in sql and "JOIN students" in sql:
            return _FakeResult(rows=[(att_rows[i], students[i]) for i in range(len(students))])
        if "FROM notification_logs" in sql:
            return _FakeResult(rows=[])
        return _FakeResult(None, [])

    sf, _ = _make_session_factory(_exec)
    resp = await send_absent_whatsapp_batch(
        current_user=admin,
        payload=WhatsAppAbsentBatchSendRequest(batch_id=batch_id, idempotency_key="cap-test"),
        session_factory=sf,
    )
    assert resp.total_eligible == 65
    assert resp.skipped_count == 10
    assert resp.sent_count == 50
    assert resp.remaining_count == 5
    assert len(rec.calls) == 50

    # Circuit breaker: all provider calls fail -> stops at >=5 consecutive failures and counts remaining
    rec_fail = _RecordingMsg91Client(accepted=False, error_code="PROVIDER_HTTP_500")
    set_msg91_client_override(rec_fail)
    resp_cb = await send_absent_whatsapp_batch(
        current_user=admin,
        payload=WhatsAppAbsentBatchSendRequest(batch_id=batch_id, idempotency_key="cb-test"),
        session_factory=sf,
    )
    assert resp_cb.circuit_breaker_tripped is True
    assert resp_cb.failed_count >= 5
    assert resp_cb.remaining_count >= 5


@pytest.mark.asyncio
async def test_v32_api076_pagination_bounds(monkeypatch):
    inst = _make_inst()
    admin = _make_user(inst.id, role="admin")
    _enable_pilot(monkeypatch, inst.id)

    app.dependency_overrides[get_db] = _override_db_user_and_inst(admin, inst)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            hdrs = _auth_header(admin)
            for params in (
                {"page": 1, "page_size": 1000},
                {"page": 1, "page_size": 0},
                {"page": 0, "page_size": 20},
                {"page": "abc", "page_size": 20},
            ):
                r = await ac.get("/api/v1/notifications/whatsapp", params=params, headers=hdrs)
                assert r.status_code == 422
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_v32_real_postgres_concurrent_duplicate_sends(monkeypatch):
    """Real PostgreSQL test on fresh classpulse_sec_scratch DB (created & dropped in test)."""
    env_path = Path(__file__).resolve().parents[2] / ".env"
    load_dotenv(env_path)
    raw = os.getenv("DATABASE_URL", "")
    if not raw:
        pytest.skip("No DATABASE_URL configured for localhost scratch test")
    p = urlparse(raw)
    if p.hostname not in ("localhost", "127.0.0.1"):
        pytest.skip("Refusing non-localhost PostgreSQL host")

    scratch_name = "classpulse_sec_scratch"
    print(f"DB_HOST={p.hostname} DB_NAME={scratch_name}")
    admin_url = urlunparse(p._replace(scheme="postgresql+asyncpg", path="/postgres"))
    scratch_url = urlunparse(p._replace(scheme="postgresql+asyncpg", path=f"/{scratch_name}"))

    import asyncpg

    conn = await asyncpg.connect(
        host=p.hostname,
        port=p.port or 5432,
        user=p.username or "postgres",
        password=p.password or "",
        database="postgres",
    )
    try:
        await conn.execute(f'DROP DATABASE IF EXISTS "{scratch_name}"')
        await conn.execute(f'CREATE DATABASE "{scratch_name}"')
    finally:
        await conn.close()

    engine = create_async_engine(scratch_url, pool_size=5, max_overflow=5)
    try:
        async with engine.begin() as c:
            await c.run_sync(Base.metadata.create_all)

        sf = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
        now = datetime.now(timezone.utc)
        inst = _make_inst()
        admin = _make_user(inst.id, role="admin")
        batch = Batch(
            id=uuid4(), institute_id=inst.id, batch_name="PG Conc", academic_year="2026-27",
            default_monthly_fee=Decimal("1000.00"), is_active=True, created_by=admin.id, updated_by=admin.id,
            created_at=now, updated_at=now,
        )
        head = FeeHead(
            id=uuid4(), institute_id=inst.id, head_name="Tuition Fee", default_amount=Decimal("1000.00"),
            is_monthly=True, is_system_default=True, is_active=True, created_by=admin.id, updated_by=admin.id,
            created_at=now, updated_at=now,
        )
        stu = _make_student(inst.id, batch.id, phone=FAKE_PHONE_A, opt_in=True)
        stu.whatsapp_opt_in_by = admin.id
        stu.created_by = admin.id
        stu.updated_by = admin.id
        rcpt = FeeReceipt(
            id=uuid4(), institute_id=inst.id, receipt_no=f"RCPT-PG-{uuid4().hex[:5]}",
            student_id=stu.id, batch_id=batch.id, fee_head_id=head.id, fee_month="2026-12",
            idempotency_key=f"rcpt-{uuid4().hex[:6]}", amount_due=Decimal("1000.00"),
            amount_paid=Decimal("1000.00"), discount_amount=Decimal("0.00"), payment_mode="Cash",
            payment_date=today_ist(), status="Paid", created_by=admin.id, updated_by=admin.id,
            created_at=now, updated_at=now,
        )
        async with sf() as s:
            for obj in (inst, admin, batch, head, stu, rcpt):
                s.add(obj)
                await s.flush()
            await s.commit()

        _enable_pilot(monkeypatch, inst.id)

        class _SlowClient:
            def __init__(self):
                self.calls = 0

            async def send_template(self, **kwargs):
                self.calls += 1
                await asyncio.sleep(0.05)
                return Msg91SendResult(accepted=True, provider_message_id=f"pg-{uuid4().hex[:8]}")

        client = _SlowClient()
        set_msg91_client_override(client)

        async def _send_one(key: str):
            try:
                resp, code = await send_fee_receipt_whatsapp(
                    current_user=admin,
                    payload=WhatsAppFeeReceiptSendRequest(receipt_id=rcpt.id, idempotency_key=key),
                    session_factory=sf,
                )
                return code, resp.status
            except AppException as exc:
                return exc.status_code, exc.error_code

        results = await asyncio.gather(_send_one(f"pgk1-{uuid4().hex[:6]}"), _send_one(f"pgk2-{uuid4().hex[:6]}"))
        assert sorted(r[0] for r in results) == [201, 409]
        assert client.calls == 1

        async with sf() as s:
            cnt = (
                await s.execute(select(func.count(NotificationLog.id)).where(NotificationLog.institute_id == inst.id))
            ).scalar_one()
            assert cnt == 1
    finally:
        await engine.dispose()
        drop_conn = await asyncpg.connect(
            host=p.hostname,
            port=p.port or 5432,
            user=p.username or "postgres",
            password=p.password or "",
            database="postgres",
        )
        try:
            await drop_conn.execute(f'DROP DATABASE IF EXISTS "{scratch_name}"')
        finally:
            await drop_conn.close()


# ---------------------------------------------------------------------------
# Section 5: Webhook API-079
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_v32_webhook_fail_closed_503_401_and_compare_digest(monkeypatch):
    # Check hmac.compare_digest usage directly in handle_msg91_webhook
    src = inspect.getsource(notification_service.handle_msg91_webhook)
    assert "hmac.compare_digest" in src

    monkeypatch.setenv("MSG91_WEBHOOK_SECRET", "")
    get_settings.cache_clear()
    app.dependency_overrides[get_db] = _override_db_user_and_inst(_make_user(uuid4()), _make_inst())
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            r503 = await ac.post("/api/v1/webhooks/msg91/whatsapp", json={"eventName": "sent", "requestId": "r1"})
            assert r503.status_code == 503
            assert r503.json()["error_code"] == "WEBHOOK_SECRET_NOT_CONFIGURED"

            monkeypatch.setenv("MSG91_WEBHOOK_SECRET", "super-secret-webhook-val")
            get_settings.cache_clear()
            r401_missing = await ac.post("/api/v1/webhooks/msg91/whatsapp", json={"eventName": "sent", "requestId": "r1"})
            r401_wrong = await ac.post(
                "/api/v1/webhooks/msg91/whatsapp",
                json={"eventName": "sent", "requestId": "r1"},
                headers={"X-MSG91-Webhook-Secret": "wrong"},
            )
            assert r401_missing.status_code == 401
            assert r401_wrong.status_code == 401
            assert "super-secret-webhook-val" not in r401_wrong.text
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_v32_webhook_rejects_unauthenticated_before_json_validation(monkeypatch):
    db_opened = 0

    async def _counting_get_db():
        nonlocal db_opened
        db_opened += 1
        yield FakeAsyncSession()

    app.dependency_overrides[get_db] = _counting_get_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            # 1) Secret unset -> 503 before body parse or get_db
            monkeypatch.setenv("MSG91_WEBHOOK_SECRET", "")
            get_settings.cache_clear()
            r503 = await ac.post(
                "/api/v1/webhooks/msg91/whatsapp",
                content="{not-valid-json",
                headers={"Content-Type": "application/json"},
            )
            assert r503.status_code == 503
            assert db_opened == 0

            # 2) Missing/wrong secret with malformed JSON or oversized body -> 401 before body parse/413/422 or get_db
            monkeypatch.setenv("MSG91_WEBHOOK_SECRET", "super-secret-webhook-val")
            get_settings.cache_clear()
            r401_malformed = await ac.post(
                "/api/v1/webhooks/msg91/whatsapp",
                content="{not-valid-json",
                headers={"Content-Type": "application/json"},
            )
            assert r401_malformed.status_code == 401
            r401_big = await ac.post(
                "/api/v1/webhooks/msg91/whatsapp",
                content="x" * (100 * 1024),
                headers={"X-MSG91-Webhook-Secret": "wrong-secret", "Content-Type": "application/json"},
            )
            assert r401_big.status_code == 401
            assert db_opened == 0
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_v32_webhook_64kb_body_cap_and_bypass_attempts(monkeypatch):
    monkeypatch.setenv("MSG91_WEBHOOK_SECRET", "wh-cap-secret")
    get_settings.cache_clear()
    app.dependency_overrides[get_db] = _override_db_user_and_inst(_make_user(uuid4()), _make_inst())
    hdrs = {"X-MSG91-Webhook-Secret": "wh-cap-secret", "Content-Type": "application/json"}
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            # 1) Exact 64 KB valid JSON object is accepted (200 ignored for unknown requestId)
            prefix = '{"eventName":"sent","requestId":"cap1","pad":"'
            suffix = '"}'
            exact_64kb = prefix + ("a" * (65536 - len(prefix) - len(suffix))) + suffix
            assert len(exact_64kb.encode("utf-8")) == 65536
            r_ok = await ac.post("/api/v1/webhooks/msg91/whatsapp", content=exact_64kb, headers=hdrs)
            assert r_ok.status_code == 200

            # 2) 64 KB + 1 byte -> 413 PAYLOAD_TOO_LARGE
            over_64kb = prefix + ("a" * (65537 - len(prefix) - len(suffix))) + suffix
            r_413 = await ac.post("/api/v1/webhooks/msg91/whatsapp", content=over_64kb, headers=hdrs)
            assert r_413.status_code == 413
            assert r_413.json()["error_code"] == "PAYLOAD_TOO_LARGE"

            # 3) Spoofed huge Content-Length header -> 413 before streaming
            r_cl_huge = await ac.post(
                "/api/v1/webhooks/msg91/whatsapp",
                content='{"eventName":"sent"}',
                headers={**hdrs, "Content-Length": "9999999"},
            )
            assert r_cl_huge.status_code == 413

            # 4) Invalid or negative Content-Length attempting header-check bypass with >64KB body -> stream cap enforces 413
            for bad_cl in ("not-a-number", "-1"):
                r_cl_bad = await ac.post(
                    "/api/v1/webhooks/msg91/whatsapp",
                    content=over_64kb,
                    headers={**hdrs, "Content-Length": bad_cl},
                )
                assert r_cl_bad.status_code == 413

            # 5) Chunked streaming body without Content-Length exceeding 64 KB -> stream cap enforces 413
            async def _chunked_over():
                for _ in range(9):
                    yield b"a" * 8192

            r_chunked = await ac.post(
                "/api/v1/webhooks/msg91/whatsapp",
                content=_chunked_over(),
                headers=hdrs,
            )
            assert r_chunked.status_code == 413

            # 6) Non-object JSON types with valid secret -> 422 VALIDATION_ERROR (never 500)
            for non_dict in ('["array"]', '"just-a-string"', "12345"):
                r_non_dict = await ac.post("/api/v1/webhooks/msg91/whatsapp", content=non_dict, headers=hdrs)
                assert r_non_dict.status_code == 422
                assert r_non_dict.json()["error_code"] == "VALIDATION_ERROR"
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_v32_webhook_resilience_low_v32_002_monotonic_and_spoof_guard(monkeypatch):
    monkeypatch.setenv("MSG91_WEBHOOK_SECRET", "wh-sec-ok")
    get_settings.cache_clear()

    inst = _make_inst()
    stu = _make_student(inst.id, uuid4(), phone=FAKE_PHONE_A, opt_in=True)
    now = datetime.now(timezone.utc)
    notif = NotificationLog(
        id=uuid4(),
        institute_id=inst.id,
        student_id=stu.id,
        channel="whatsapp",
        provider="msg91",
        template_type="absent_inform",
        template_name="absent_inform",
        context_key=f"abs:{uuid4()}",
        version=1,
        idempotency_key="wh1",
        provider_message_id="req-live-1",
        recipient_last4="0101",
        status="read",
        attempt_no=1,
        queued_at=now - timedelta(minutes=10),
        sent_at=now - timedelta(minutes=9),
        delivered_at=now - timedelta(minutes=8),
        read_at=now - timedelta(minutes=7),
        last_provider_event_at=now - timedelta(minutes=7),
        created_by=uuid4(),
        created_at=now - timedelta(minutes=10),
        updated_at=now - timedelta(minutes=7),
    )

    def _exec(stmt, sql, sess):
        if "FROM notification_logs" in sql:
            # Return notif only for req-live-1
            return _FakeResult(notif if "req-live-1" in str(stmt.compile(compile_kwargs={"literal_binds": True})) else None)
        if "FROM students" in sql:
            return _FakeResult(stu)
        return _FakeResult(None, [])

    async def _get_db_wh():
        yield FakeAsyncSession(_exec)

    app.dependency_overrides[get_db] = _get_db_wh
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            hdrs = {"X-MSG91-Webhook-Secret": "wh-sec-ok"}
            # Malformed JSON -> 422 (no 500)
            assert (await ac.post("/api/v1/webhooks/msg91/whatsapp", content="{bad", headers={**hdrs, "Content-Type": "application/json"})).status_code == 422
            # Direction 0 / inbound text / uuid-only (LOW-V32-002 verified fixed) -> 200 ignored
            for body in (
                {"direction": 0, "eventName": "sent", "requestId": "req-live-1"},
                {"messageType": "text", "uuid": "only-uuid-no-request-id"},
                {"eventName": "delivered", "uuid": "msg91-uuid-without-requestId"},
                {"eventName": "delivered", "requestId": "unknown-req"},
                {"eventName": [1, 2], "requestId": 12345},
            ):
                r = await ac.post("/api/v1/webhooks/msg91/whatsapp", json=body, headers=hdrs)
                assert r.status_code == 200
                assert r.json() == {"status": "ignored"}

            # Downgrade read -> delivered -> sent -> failed blocked by monotonic rank + stale ts
            for ev in ("delivered", "sent", "failed"):
                r = await ac.post(
                    "/api/v1/webhooks/msg91/whatsapp",
                    json={"direction": "1", "eventName": ev, "requestId": "req-live-1", "statusUpdatedAt": "2020-01-01T00:00:00Z"},
                    headers=hdrs,
                )
                assert r.status_code == 200
                assert notif.status == "read"

            # Spoofed customerNumber mismatch -> must NOT set PROVIDER_OPTOUT even on explicit opt_out event
            r_spoof = await ac.post(
                "/api/v1/webhooks/msg91/whatsapp",
                json={
                    "direction": "1",
                    "eventName": "opt_out",
                    "requestId": "req-live-1",
                    "customerNumber": "919999999999",
                },
                headers=hdrs,
            )
            assert r_spoof.status_code == 200
            assert stu.whatsapp_opt_in is True
            assert stu.whatsapp_opt_out_reason is None
    finally:
        app.dependency_overrides.clear()


def test_v32_webhook_low_v32_001_anchored_codes_and_no_reason_text_provider_optout():
    # Verified fixed LOW-V32-001: mid-sentence codes do NOT match WA_*
    assert _normalize_failure_reason("step 190 failed", None)[0] == "PROVIDER_FAILURE"
    assert _normalize_failure_reason("error code 368 seen", None)[0] == "PROVIDER_FAILURE"
    assert _normalize_failure_reason("user opted out via keyword", None)[0] == "PROVIDER_FAILURE"
    assert _normalize_failure_reason("190: expired token", None)[0] == "WA_190"
    assert _normalize_failure_reason("Error 368: blocked", None)[0] == "WA_368"

    # Only _EXPLICIT_OPTOUT_EVENTS set PROVIDER_OPTOUT in handle_msg91_webhook
    src = inspect.getsource(notification_service.handle_msg91_webhook)
    assert "if is_explicit_optout:" in src
    assert 'student.whatsapp_opt_out_reason = "PROVIDER_OPTOUT"' in src
    # Verify failed branch does not mutate student consent
    failed_block = src.split('if mapped_status == "failed":')[1].split("if is_explicit_optout:")[0]
    assert "PROVIDER_OPTOUT" not in failed_block


# ---------------------------------------------------------------------------
# Section 6: PII, Secret, Allowlist Leakage & API-002 / API-026
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_v32_api002_allowlist_non_leak_and_window_gating(monkeypatch):
    inst_enabled = _make_inst()
    inst_other = _make_inst()
    inst_disabled = _make_inst()
    _enable_pilot(monkeypatch, inst_enabled.id, inst_other.id, window_days=7)

    admin = _make_user(inst_enabled.id, role="admin")
    op_en = _make_user(inst_enabled.id, role="operator")
    op_dis = _make_user(inst_disabled.id, role="operator")
    teacher = _make_user(inst_enabled.id, role="teacher")
    viewer = _make_user(inst_enabled.id, role="viewer")
    super_admin = _make_user(None, role="super_admin")

    cases = [
        (admin, inst_enabled, True, None),
        (op_en, inst_enabled, True, 7),
        (op_dis, inst_disabled, False, None),
        (teacher, inst_enabled, True, None),
        (viewer, inst_enabled, True, None),
        (super_admin, inst_enabled, False, None),
    ]
    for user, inst_obj, exp_enabled, exp_win in cases:
        app.dependency_overrides[get_db] = _override_db_user_and_inst(user, inst_obj)
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
                r = await ac.get("/api/v1/auth/me", headers=_auth_header(user))
            assert r.status_code == 200
            body = r.json()
            assert body["whatsapp_automation_enabled"] is exp_enabled
            assert body["whatsapp_operator_receipt_window_days"] == exp_win
            # Never leak allowlist or foreign allowlisted UUID or secrets
            assert str(inst_other.id) not in r.text
            assert "fake-msg91-auth-key" not in r.text
            assert "sec-webhook-secret-xyz" not in r.text
            for hk, hv in r.headers.items():
                assert str(inst_other.id) not in f"{hk}:{hv}"
        finally:
            app.dependency_overrides.clear()

    # Unauthenticated API-002 -> 401
    app.dependency_overrides[get_db] = _override_db_user_and_inst(admin, inst_enabled)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            assert (await ac.get("/api/v1/auth/me")).status_code == 401
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_v32_no_raw_phones_or_secrets_in_logs_and_api026_pdf_auth(monkeypatch, caplog):
    inst = _make_inst()
    admin = _make_user(inst.id, role="admin")
    _enable_pilot(monkeypatch, inst.id)

    # Capture app logs during rejected MSG91 response containing a raw phone number
    caplog.set_level(logging.INFO)
    from app.services.whatsapp_service import scrub_phone_numbers

    scrubbed = scrub_phone_numbers(f"Delivery failed for +91{FAKE_PHONE_A} token fake-msg91-auth-key-never-real")
    assert FAKE_PHONE_A not in scrubbed

    # API-026 PDF endpoint requires JWT and enforces institute scoping (401 unauth, 404 cross-tenant)
    app.dependency_overrides[get_db] = _override_db_user_and_inst(admin, inst)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            r_unauth = await ac.get(f"/api/v1/fees/receipts/{uuid4()}/pdf")
            assert r_unauth.status_code == 401
            r_foreign = await ac.get(f"/api/v1/fees/receipts/{uuid4()}/pdf", headers=_auth_header(admin))
            assert r_foreign.status_code == 404
    finally:
        app.dependency_overrides.clear()

    for rec in caplog.records:
        msg = rec.getMessage()
        assert FAKE_PHONE_A not in msg
        assert "fake-msg91-auth-key" not in msg
        assert "sec-webhook-secret-xyz" not in msg


@pytest.mark.asyncio
async def test_v32_server_authoritative_idempotency_conflict_and_toctou_isolation(monkeypatch):
    inst = _make_inst()
    admin = _make_user(inst.id, role="admin")
    _enable_pilot(monkeypatch, inst.id)

    stu = _make_student(inst.id, uuid4(), phone=FAKE_PHONE_A, opt_in=True)
    head = FeeHead(
        id=uuid4(), institute_id=inst.id, head_name="Tuition Fee", default_amount=Decimal("1000.00"),
        is_monthly=True, is_system_default=True, is_active=True, created_by=admin.id, updated_by=admin.id,
        created_at=datetime.now(timezone.utc), updated_at=datetime.now(timezone.utc),
    )
    rcpt = FeeReceipt(
        id=uuid4(), institute_id=inst.id, receipt_no="RCPT-AUTH-1",
        student_id=stu.id, batch_id=stu.batch_id, fee_head_id=head.id, fee_month="2026-12",
        idempotency_key="r-auth-1", amount_due=Decimal("1000.00"),
        amount_paid=Decimal("500.00"), discount_amount=Decimal("0.00"), payment_mode="Cash",
        payment_date=today_ist(), status="Paid", created_by=admin.id, updated_by=admin.id,
        created_at=datetime.now(timezone.utc), updated_at=datetime.now(timezone.utc),
    )

    # 1) Spoofed client fields in HTTP JSON must NEVER override phone/amount/template_name sent to MSG91
    rec = _RecordingMsg91Client(accepted=True)
    set_msg91_client_override(rec)
    notif_holder: list[NotificationLog] = []

    def _exec_srv(stmt, sql, sess):
        if "coalesce(" in sql.lower() and "notification_logs" in sql:
            return _FakeResult(0)
        if "FROM notification_logs" in sql and re.search(r"WHERE\s+notification_logs\.id\s*=", sql):
            return _FakeResult(notif_holder[0])
        if "FROM notification_logs" in sql:
            return _FakeResult(None, [])
        if "FROM fee_receipts" in sql:
            return _FakeResult(rcpt)
        if "FROM students" in sql:
            return _FakeResult(stu)
        if "FROM institutes" in sql:
            return _FakeResult(inst)
        if "FROM fee_heads" in sql:
            return _FakeResult(rows=[head])
        return _FakeResult(None, [])

    @asynccontextmanager
    async def _sf_srv():
        s = FakeAsyncSession(_exec_srv)
        orig_add = s.add

        def _capture_add(obj):
            orig_add(obj)
            if isinstance(obj, NotificationLog):
                notif_holder.append(obj)

        s.add = _capture_add  # type: ignore[method-assign]
        yield s

    monkeypatch.setattr(notification_service, "get_session_factory", lambda: _sf_srv)
    app.dependency_overrides[get_db] = _override_db_user_and_inst(admin, inst)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            r_srv = await ac.post(
                "/api/v1/notifications/whatsapp/fee-receipt",
                json={
                    "receipt_id": str(rcpt.id),
                    "idempotency_key": "srv-auth-1",
                    "phone": "9999999999",
                    "amount": "1.00",
                    "upi_id": "attacker@upi",
                    "template_name": "evil_tmpl",
                },
                headers=_auth_header(admin),
            )
            assert r_srv.status_code == 201
    finally:
        app.dependency_overrides.clear()

    assert len(rec.calls) == 1
    assert rec.calls[0]["to_number_digits"] == f"91{FAKE_PHONE_A}"
    assert "evil_tmpl" != rec.calls[0]["template_name"]
    assert "attacker@upi" not in str(rec.calls[0]["variables"])

    # 2) Reusing idempotency_key with an altered target -> 409 IDEMPOTENCY_CONFLICT
    existing_log = notif_holder[0]
    sf_conflict, _ = _make_session_factory(
        lambda stmt, sql, sess: _FakeResult(existing_log) if "FROM notification_logs" in sql else _FakeResult(None, [])
    )
    with pytest.raises(AppException) as exc_conf:
        await send_fee_receipt_whatsapp(
            current_user=admin,
            payload=WhatsAppFeeReceiptSendRequest(receipt_id=uuid4(), idempotency_key="srv-auth-1"),
            session_factory=sf_conflict,
        )
    assert exc_conf.value.status_code == 409
    assert exc_conf.value.error_code == "IDEMPOTENCY_CONFLICT"

    # 3) TOCTOU: if student opts out / changes phone between TX1 and TX2, TX2 ONLY updates NotificationLog
    # and never writes back to Student or reverts the new opt-out state.
    tx_sessions: list[FakeAsyncSession] = []
    toctou_notifs: list[NotificationLog] = []

    class _ToctouMsg91:
        async def send_template(self, **kwargs):
            # Simulate concurrent opt-out & phone change while outbound HTTP is in flight
            stu.whatsapp_opt_in = False
            stu.whatsapp_opt_out_reason = "MANUAL_OPTOUT"
            stu.parent_whatsapp = FAKE_PHONE_NEW
            return Msg91SendResult(accepted=True, provider_message_id="toctou-msg-1")

    set_msg91_client_override(_ToctouMsg91())
    stu.whatsapp_opt_in = True
    stu.whatsapp_opt_out_reason = None
    stu.parent_whatsapp = FAKE_PHONE_A

    @asynccontextmanager
    async def _sf_toctou():
        s = FakeAsyncSession(_exec_srv)
        orig_add = s.add

        def _cap(obj):
            orig_add(obj)
            if isinstance(obj, NotificationLog):
                toctou_notifs.append(obj)
                notif_holder[:] = [obj]

        s.add = _cap  # type: ignore[method-assign]
        tx_sessions.append(s)
        yield s

    resp_toctou, code_toctou = await send_fee_receipt_whatsapp(
        current_user=admin,
        payload=WhatsAppFeeReceiptSendRequest(receipt_id=rcpt.id, idempotency_key="toctou-k1"),
        session_factory=_sf_toctou,
    )
    assert code_toctou == 201
    assert len(tx_sessions) == 2
    # Confirm student's concurrent opt-out & new phone number were NEVER reverted by TX2
    assert stu.whatsapp_opt_in is False
    assert stu.whatsapp_opt_out_reason == "MANUAL_OPTOUT"
    assert stu.parent_whatsapp == FAKE_PHONE_NEW
    # Confirm TX2 SQL never updated students table
    assert not any("UPDATE students" in sql for sql in tx_sessions[1].executed_sql)

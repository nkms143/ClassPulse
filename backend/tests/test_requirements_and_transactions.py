"""Comprehensive endpoint, business-logic, edge-case, and transaction-rollback tests."""

from collections.abc import AsyncGenerator
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import io
from types import SimpleNamespace
from unittest.mock import patch
from uuid import UUID, uuid4

from openpyxl import load_workbook
from pypdf import PdfReader
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.exc import IntegrityError

from app.core.database import get_db
from app.core.security import create_access_token, hash_password
from app.core.utils import today_ist
from app.main import app
from app.models.attendance import Attendance
from app.models.audit_log import AuditLog
from app.models.fee_receipt import FeeReceipt
from app.models.student import Student
from app.models.user import User


class _FakeResult:
    """Mimics SQLAlchemy Result for scalar_one, scalar_one_or_none, scalars().all(), all(), one_or_none()."""

    def __init__(self, value=None, rows=None):
        self._value = value
        self._rows = rows if rows is not None else []

    def scalar_one(self):
        return self._value

    def scalar_one_or_none(self):
        return self._value

    def one_or_none(self):
        return self._value

    def scalars(self):
        rows = self._rows

        class _Scalars:
            def all(self_inner):
                return rows

        return _Scalars()

    def all(self):
        return self._rows


class _FakeTx:
    """Async context manager tracking commit vs rollback on `async with db.begin():`."""

    def __init__(self, session: "FakeSession") -> None:
        self.session = session

    async def __aenter__(self):
        self.session.begin_count += 1
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        if exc_type is None:
            self.session.commit_count += 1
        else:
            self.session.rollback_count += 1
        return False


class FakeSession:
    """Scriptable AsyncSession double that preserves real FastAPI/service/transaction control flow."""

    def __init__(self, execute_fn=None) -> None:
        self._execute_fn = execute_fn
        self.added: list[object] = []
        self.begin_count = 0
        self.commit_count = 0
        self.rollback_count = 0
        self.flush_count = 0

    def begin(self) -> _FakeTx:
        return _FakeTx(self)

    def add(self, obj: object) -> None:
        # Assign UUID & timestamps if ORM model lacks them pre-flush
        if getattr(obj, "id", None) is None:
            setattr(obj, "id", uuid4())
        now = datetime.now(timezone.utc)
        if hasattr(obj, "created_at") and getattr(obj, "created_at", None) is None:
            setattr(obj, "created_at", now)
        if hasattr(obj, "updated_at") and getattr(obj, "updated_at", None) is None:
            setattr(obj, "updated_at", now)
        self.added.append(obj)

    async def flush(self) -> None:
        self.flush_count += 1

    async def rollback(self) -> None:
        self.rollback_count += 1

    def expunge(self, _obj: object) -> None:
        pass

    async def execute(self, stmt, *_args, **_kwargs):
        if self._execute_fn is None:
            return _FakeResult()
        res = self._execute_fn(stmt)
        if "FROM institutes" in str(stmt) and isinstance(res, _FakeResult) and not hasattr(res._value, "plan_status"):
            return _FakeResult(
                value=SimpleNamespace(
                    id=uuid4(),
                    institute_name="Test Institute",
                    address="123 Main Rd",
                    phone="+91-9876543210",
                    upi_id="cp@upi",
                    plan_status="Active",
                    trial_ends_at=None,
                    is_active=True,
                )
            )
        return res


def _make_user(role: str = "admin", is_active: bool = True, email: str | None = None) -> User:
    now = datetime.now(timezone.utc)
    uid = uuid4()
    return User(
        id=uid,
        institute_id=None if role == "super_admin" else uuid4(),
        full_name=f"Test {role.title()}",
        email=email or f"{role}.{uid.hex[:6]}@classpulse.local",
        password_hash=hash_password("StrongPass@123"),
        role=role,
        is_active=is_active,
        created_by=None,
        updated_by=None,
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
    )
    return {"Authorization": f"Bearer {token}"}


def _override_session(session: FakeSession) -> None:
    async def _gen() -> AsyncGenerator[FakeSession, None]:
        yield session

    app.dependency_overrides[get_db] = _gen


def _is_auth_user_lookup(stmt, user: User) -> bool:
    sql_text = str(stmt)
    return "FROM users" in sql_text and "users.id =" in sql_text


# ---------------------------------------------------------------------------
# REQ-001 & API-032: Auth & Health
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_health_ok_and_503_unavailable() -> None:
    """API-032 / REQ-001: Health check returns 200 when DB responds and 503 when DB fails."""
    ok_session = FakeSession(execute_fn=lambda _s: _FakeResult(value=1))
    _override_session(ok_session)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r_ok = await client.get("/api/v1/health")
        assert r_ok.status_code == 200
        assert r_ok.json() == {"status": "ok", "database": "connected"}

    def _fail(_s):
        raise RuntimeError("DB down")

    _override_session(FakeSession(execute_fn=_fail))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r_err = await client.get("/api/v1/health")
        assert r_err.status_code == 503
        assert r_err.json()["error_code"] == "DATABASE_UNAVAILABLE"

    app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_login_happy_path_and_invalid_or_inactive_401() -> None:
    """REQ-001 / API-001: Valid login returns JWT; wrong password or inactive user returns generic 401."""
    active_admin = _make_user("admin", is_active=True, email="owner@classpulse.local")
    inactive_user = _make_user("operator", is_active=False, email="inactive@classpulse.local")

    def exec_login(stmt):
        sql = str(stmt)
        if "lower(users.email)" in sql:
            # Determine target by compiled params
            params = stmt.compile().params
            email_val = next(iter(params.values()), "")
            if email_val == active_admin.email:
                return _FakeResult(value=active_admin)
            if email_val == inactive_user.email:
                return _FakeResult(value=inactive_user)
        return _FakeResult(value=None)

    _override_session(FakeSession(execute_fn=exec_login))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r_ok = await client.post(
            "/api/v1/auth/login",
            json={"email": "owner@classpulse.local", "password": "StrongPass@123"},
        )
        assert r_ok.status_code == 200
        body = r_ok.json()
        assert body["token_type"] == "bearer"
        assert body["user"]["role"] == "admin"
        assert "password_hash" not in body["user"]

        r_bad_pw = await client.post(
            "/api/v1/auth/login",
            json={"email": "owner@classpulse.local", "password": "WrongPassword!"},
        )
        r_no_user = await client.post(
            "/api/v1/auth/login",
            json={"email": "nobody@classpulse.local", "password": "StrongPass@123"},
        )
        r_inactive = await client.post(
            "/api/v1/auth/login",
            json={"email": "inactive@classpulse.local", "password": "StrongPass@123"},
        )
        # All 3 must return identical generic 401 message (no account enumeration)
        for resp in (r_bad_pw, r_no_user, r_inactive):
            assert resp.status_code == 401
            assert resp.json()["detail"] == "Invalid email or password."

    app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# REQ-002: Users CRUD, 409 Duplicate, 400 Self-Deactivation, 404, Audit Log
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_users_crud_409_duplicate_400_self_deactivate_404_and_audit() -> None:
    """REQ-002 / REQ-015 / API-003..005: Admin user CRUD, duplicate email 409, self-deactivate 400."""
    admin = _make_user("admin", email="admin@classpulse.local")
    op = _make_user("operator", email="op@classpulse.local")

    # 1. List users
    def exec_list(stmt):
        if _is_auth_user_lookup(stmt, admin):
            return _FakeResult(value=admin)
        if "count(users.id)" in str(stmt):
            return _FakeResult(value=2)
        return _FakeResult(rows=[admin, op])

    _override_session(FakeSession(execute_fn=exec_list))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r_list = await client.get("/api/v1/users?role=operator", headers=_auth_header(admin))
        assert r_list.status_code == 200
        assert r_list.json()["total"] == 2

    # 2. Create user -> 201 + AuditLog CREATE
    def exec_create(stmt):
        if _is_auth_user_lookup(stmt, admin):
            return _FakeResult(value=admin)
        return _FakeResult(value=None)

    create_session = FakeSession(execute_fn=exec_create)
    _override_session(create_session)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r_create = await client.post(
            "/api/v1/users",
            json={
                "full_name": "New Viewer",
                "email": "Viewer@ClassPulse.local",
                "password": "Password@123",
                "role": "viewer",
            },
            headers=_auth_header(admin),
        )
        assert r_create.status_code == 201
        assert r_create.json()["email"] == "viewer@classpulse.local"
        assert create_session.commit_count == 1
        assert any(isinstance(x, AuditLog) and x.action == "CREATE" for x in create_session.added)

    # 3. Duplicate email -> 409
    def exec_dup(stmt):
        if _is_auth_user_lookup(stmt, admin):
            return _FakeResult(value=admin)
        return _FakeResult(value=uuid4())

    dup_session = FakeSession(execute_fn=exec_dup)
    _override_session(dup_session)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r_dup = await client.post(
            "/api/v1/users",
            json={
                "full_name": "Dup User",
                "email": "op@classpulse.local",
                "password": "Password@123",
                "role": "operator",
            },
            headers=_auth_header(admin),
        )
        assert r_dup.status_code == 409
        assert r_dup.json()["error_code"] == "DUPLICATE_EMAIL"
        assert dup_session.rollback_count >= 1

    # 4. Self-deactivation -> 400; 404 missing user; 200 deactivate + DEACTIVATE audit log
    def exec_patch(stmt):
        if _is_auth_user_lookup(stmt, admin):
            params = stmt.compile().params
            target_id = next(iter(params.values()), None)
            if target_id == admin.id:
                return _FakeResult(value=admin)
            if target_id == op.id:
                return _FakeResult(value=op)
            return _FakeResult(value=None)
        return _FakeResult(value=None)

    patch_session = FakeSession(execute_fn=exec_patch)
    _override_session(patch_session)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r_self = await client.patch(
            f"/api/v1/users/{admin.id}", json={"is_active": False}, headers=_auth_header(admin)
        )
        assert r_self.status_code == 400
        assert r_self.json()["error_code"] == "SELF_DEACTIVATION_FORBIDDEN"

        r_404 = await client.patch(
            f"/api/v1/users/{uuid4()}", json={"is_active": False}, headers=_auth_header(admin)
        )
        assert r_404.status_code == 404

        r_deact = await client.patch(
            f"/api/v1/users/{op.id}", json={"is_active": False}, headers=_auth_header(admin)
        )
        assert r_deact.status_code == 200
        assert r_deact.json()["is_active"] is False
        assert any(
            isinstance(x, AuditLog) and x.action == "DEACTIVATE" for x in patch_session.added
        )

    app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# REQ-003: Institute Settings & Batches (409, 400 active students, 404)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_settings_and_batches_lifecycle() -> None:
    """REQ-003 / REQ-015 / API-006..010: Settings read/write and Batch CRUD + constraints."""
    admin = _make_user("admin")
    now = datetime.now(timezone.utc)
    inst = SimpleNamespace(
        id=admin.institute_id,
        institute_name="Old Name",
        address="123 Main Rd",
        phone="+91-9876543210",
        upi_id="old@upi",
        plan_status="Active",
        trial_ends_at=None,
        is_active=True,
        created_by=None,
        updated_by=None,
        created_at=now,
        updated_at=now,
    )
    batch = SimpleNamespace(
        id=uuid4(),
        batch_name="Grade 10 Maths",
        schedule_description="Mon-Fri 7AM",
        default_monthly_fee=Decimal("2500.00"),
        is_active=True,
        created_by=admin.id,
        updated_by=admin.id,
        created_at=now,
        updated_at=now,
    )

    # Settings GET & PUT
    def exec_settings(stmt):
        if _is_auth_user_lookup(stmt, admin):
            return _FakeResult(value=admin)
        return _FakeResult(value=inst)

    s_session = FakeSession(execute_fn=exec_settings)
    _override_session(s_session)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r_get = await client.get("/api/v1/settings/institute", headers=_auth_header(admin))
        assert r_get.status_code == 200
        assert r_get.json()["upi_id"] == "old@upi"

        r_put = await client.put(
            "/api/v1/settings/institute",
            json={
                "institute_name": "ClassPulse Academy",
                "address": "42 MG Road, Bengaluru",
                "phone": "+91-9876543210",
                "upi_id": "academy@okicici",
            },
            headers=_auth_header(admin),
        )
        assert r_put.status_code == 200
        assert r_put.json()["upi_id"] == "academy@okicici"
        assert any(
            isinstance(x, AuditLog) and x.entity_type == "institute_settings" for x in s_session.added
        )

    # Batches list (200), create duplicate (409), deactivate with active students (400), 404
    def exec_batch_ops(stmt):
        sql = str(stmt)
        if _is_auth_user_lookup(stmt, admin):
            return _FakeResult(value=admin)
        if "LEFT OUTER JOIN" in sql:
            return _FakeResult(rows=[(batch, 12)])
        if "SELECT batches.id \nFROM batches" in sql or "SELECT batches.id FROM batches" in sql:
            return _FakeResult(value=batch.id)
        if "FROM batches" in sql:
            params = stmt.compile().params
            bid = next(iter(params.values()), None)
            return _FakeResult(value=batch if bid == batch.id else None)
        if "count(students.id)" in sql:
            return _FakeResult(value=5)
        return _FakeResult(value=None)

    _override_session(FakeSession(execute_fn=exec_batch_ops))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r_list = await client.get("/api/v1/batches", headers=_auth_header(admin))
        assert r_list.status_code == 200
        assert r_list.json()["items"][0]["active_student_count"] == 12

        r_dup = await client.post(
            "/api/v1/batches",
            json={"batch_name": "  grade 10   maths ", "default_monthly_fee": 2500},
            headers=_auth_header(admin),
        )
        assert r_dup.status_code == 409
        assert r_dup.json()["error_code"] == "DUPLICATE_BATCH_NAME"

        r_deact = await client.patch(
            f"/api/v1/batches/{batch.id}", json={"is_active": False}, headers=_auth_header(admin)
        )
        assert r_deact.status_code == 400
        assert r_deact.json()["error_code"] == "BATCH_HAS_ACTIVE_STUDENTS"

        r_404 = await client.patch(
            f"/api/v1/batches/{uuid4()}", json={"batch_name": "New"}, headers=_auth_header(admin)
        )
        assert r_404.status_code == 404

    app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# REQ-004, REQ-005, EDGE-001: Students Enrollment, Fee Auto-Fill, 409 Dup, Deactivation
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_students_enrollment_default_fee_override_duplicate_and_deactivate() -> None:
    """REQ-004 / REQ-005 / EDGE-001: Auto-fill batch fee, override fee, 409 duplicate, deactivate."""
    op = _make_user("operator")
    now = datetime.now(timezone.utc)
    active_batch = SimpleNamespace(
        id=uuid4(),
        batch_name="Physics Morning",
        default_monthly_fee=Decimal("3000.00"),
        is_active=True,
    )
    inactive_batch = SimpleNamespace(
        id=uuid4(),
        batch_name="Archived Batch",
        default_monthly_fee=Decimal("1500.00"),
        is_active=False,
    )

    # 1. Create student omitting monthly_fee_amount -> auto-fills 3000.00
    def exec_create(stmt):
        sql = str(stmt)
        if _is_auth_user_lookup(stmt, op):
            return _FakeResult(value=op)
        if "FROM batches" in sql:
            params = stmt.compile().params
            bid = next(iter(params.values()), None)
            if bid == active_batch.id:
                return _FakeResult(value=active_batch)
            if bid == inactive_batch.id:
                return _FakeResult(value=inactive_batch)
            return _FakeResult(value=None)
        if "nextval('student_code_seq')" in sql:
            return _FakeResult(value=7)
        return _FakeResult(value=None)

    session = FakeSession(execute_fn=exec_create)
    _override_session(session)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r_ok = await client.post(
            "/api/v1/students",
            json={
                "full_name": "  Aarav   Sharma ",
                "parent_name": "Rajesh Sharma",
                "parent_whatsapp": "+91 98765-43210",
                "batch_id": str(active_batch.id),
                "billing_cycle_day": 31,
                "enrollment_date": "2026-12-01",
            },
            headers=_auth_header(op),
        )
        assert r_ok.status_code == 201
        data = r_ok.json()
        assert data["monthly_fee_amount"] == 3000.0
        assert data["parent_whatsapp"] == "9876543210"
        assert data["student_code"] == f"CP-{today_ist().year}-0007"
        assert any(isinstance(x, Student) for x in session.added)
        assert any(isinstance(x, AuditLog) and x.action == "CREATE" for x in session.added)

        # Inactive batch -> 400
        r_inact_batch = await client.post(
            "/api/v1/students",
            json={
                "full_name": "Riya Verma",
                "parent_name": "Suresh Verma",
                "parent_whatsapp": "9876543211",
                "batch_id": str(inactive_batch.id),
                "billing_cycle_day": 5,
                "enrollment_date": "2026-12-01",
            },
            headers=_auth_header(op),
        )
        assert r_inact_batch.status_code == 400

        # Missing batch -> 404
        r_no_batch = await client.post(
            "/api/v1/students",
            json={
                "full_name": "Riya Verma",
                "parent_name": "Suresh Verma",
                "parent_whatsapp": "9876543211",
                "batch_id": str(uuid4()),
                "billing_cycle_day": 5,
                "enrollment_date": "2026-12-01",
            },
            headers=_auth_header(op),
        )
        assert r_no_batch.status_code == 404

    # 2. Duplicate student check -> 409
    def exec_dup(stmt):
        sql = str(stmt)
        if _is_auth_user_lookup(stmt, op):
            return _FakeResult(value=op)
        if "FROM batches" in sql:
            return _FakeResult(value=active_batch)
        if "SELECT students.id" in sql:
            return _FakeResult(value=uuid4())
        return _FakeResult(value=None)

    _override_session(FakeSession(execute_fn=exec_dup))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r_dup = await client.post(
            "/api/v1/students",
            json={
                "full_name": "aarav sharma",
                "parent_name": "Rajesh Sharma",
                "parent_whatsapp": "09876543210",
                "batch_id": str(active_batch.id),
                "billing_cycle_day": 5,
                "enrollment_date": "2026-12-01",
            },
            headers=_auth_header(op),
        )
        assert r_dup.status_code == 409
        assert r_dup.json()["error_code"] == "DUPLICATE_STUDENT"

    # 3. Deactivate student -> 200 + DEACTIVATE audit log; 404 on missing student
    stu = Student(
        id=uuid4(),
        student_code="CP-2026-0007",
        full_name="Aarav Sharma",
        normalized_full_name="aarav sharma",
        parent_name="Rajesh Sharma",
        parent_whatsapp="9876543210",
        batch_id=active_batch.id,
        monthly_fee_amount=Decimal("2500.00"),
        billing_cycle_day=5,
        enrollment_date=date(2026, 12, 1),
        status="Active",
        created_by=op.id,
        updated_by=op.id,
        created_at=now,
        updated_at=now,
    )

    def exec_patch(stmt):
        sql = str(stmt)
        if _is_auth_user_lookup(stmt, op):
            return _FakeResult(value=op)
        if "FROM students" in sql and "students.id =" in sql and "students.id !=" not in sql:
            params = stmt.compile().params
            sid = next(iter(params.values()), None)
            return _FakeResult(value=stu if sid == stu.id else None)
        if "FROM batches" in sql:
            return _FakeResult(value=active_batch)
        return _FakeResult(value=None)

    patch_session = FakeSession(execute_fn=exec_patch)
    _override_session(patch_session)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r_deact = await client.patch(
            f"/api/v1/students/{stu.id}",
            json={"status": "Inactive"},
            headers=_auth_header(op),
        )
        assert r_deact.status_code == 200
        assert r_deact.json()["status"] == "Inactive"
        assert any(isinstance(x, AuditLog) and x.action == "DEACTIVATE" for x in patch_session.added)

        r_missing = await client.get(f"/api/v1/students/{uuid4()}", headers=_auth_header(op))
        assert r_missing.status_code == 404

    app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# REQ-006, REQ-007, REQ-008, EDGE-002, EDGE-005, EDGE-013, EDGE-016: Attendance
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_attendance_sheet_bulk_upsert_logs_and_absent_alert() -> None:
    """REQ-006..008 / EDGE-002 / EDGE-005 / EDGE-013: Sheet, bulk upsert, date RBAC, absent alert."""
    op = _make_user("operator")
    admin = _make_user("admin")
    viewer = _make_user("viewer")
    today = today_ist()
    yesterday = today - timedelta(days=1)
    old_day = today - timedelta(days=5)
    now = datetime.now(timezone.utc)

    batch = SimpleNamespace(id=uuid4(), batch_name="Grade 10", is_active=True)
    stu_active = SimpleNamespace(
        id=uuid4(),
        student_code="CP-2026-0001",
        full_name="Aarav Sharma",
        parent_name="Rajesh Sharma",
        parent_whatsapp="9876543210",
        batch_id=batch.id,
        status="Active",
    )
    stu_inactive = SimpleNamespace(
        id=uuid4(),
        student_code="CP-2026-0002",
        full_name="Inactive Student",
        parent_name="Parent",
        parent_whatsapp="9876543211",
        batch_id=batch.id,
        status="Inactive",
    )

    # 1. Attendance sheet: defaults to Present, checks is_editable per role/date
    def exec_sheet(stmt):
        sql = str(stmt)
        if _is_auth_user_lookup(stmt, op):
            params = stmt.compile().params
            uid = next(iter(params.values()), None)
            if uid == op.id:
                return _FakeResult(value=op)
            if uid == viewer.id:
                return _FakeResult(value=viewer)
            return _FakeResult(value=admin)
        if "FROM batches" in sql:
            return _FakeResult(value=batch)
        if "FROM students" in sql:
            return _FakeResult(rows=[stu_active])
        return _FakeResult(rows=[])

    _override_session(FakeSession(execute_fn=exec_sheet))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r_op_today = await client.get(
            f"/api/v1/attendance/sheet?batch_id={batch.id}&attendance_date={today.isoformat()}",
            headers=_auth_header(op),
        )
        assert r_op_today.status_code == 200
        assert r_op_today.json()["is_editable"] is True
        assert r_op_today.json()["students"][0]["status"] == "Present"

        r_op_old = await client.get(
            f"/api/v1/attendance/sheet?batch_id={batch.id}&attendance_date={old_day.isoformat()}",
            headers=_auth_header(op),
        )
        assert r_op_old.status_code == 200
        assert r_op_old.json()["is_editable"] is False

        r_viewer = await client.get(
            f"/api/v1/attendance/sheet?batch_id={batch.id}&attendance_date={today.isoformat()}",
            headers=_auth_header(viewer),
        )
        assert r_viewer.status_code == 200
        assert r_viewer.json()["is_editable"] is False

    # 2. Bulk upsert: operator allowed yesterday, admin allowed old_day, inactive student -> 400
    att_row = Attendance(
        id=uuid4(),
        attendance_code="ATT-20261209-00001",
        attendance_date=yesterday,
        batch_id=batch.id,
        student_id=stu_active.id,
        status="Absent",
        marked_by=op.id,
        alert_sent=False,
        alert_sent_at=None,
        created_by=op.id,
        updated_by=op.id,
        created_at=now,
        updated_at=now,
    )

    def exec_bulk(stmt):
        sql = str(stmt)
        if _is_auth_user_lookup(stmt, op):
            params = stmt.compile().params
            uid = next(iter(params.values()), None)
            return _FakeResult(value=op if uid == op.id else admin)
        if "FROM batches" in sql:
            return _FakeResult(value=batch)
        if "FROM students" in sql:
            params = stmt.compile().params
            flat_vals = []
            for v in params.values():
                if isinstance(v, (list, tuple, set)):
                    flat_vals.extend(v)
                else:
                    flat_vals.append(v)
            if stu_inactive.id in flat_vals:
                return _FakeResult(rows=[stu_inactive])
            return _FakeResult(rows=[stu_active])
        if "nextval('attendance_code_seq')" in sql:
            return _FakeResult(value=1)
        if "INSERT INTO attendance" in sql:
            return _FakeResult(rows=[att_row])
        return _FakeResult(value=None)

    bulk_session = FakeSession(execute_fn=exec_bulk)
    _override_session(bulk_session)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r_bulk = await client.put(
            "/api/v1/attendance/bulk",
            json={
                "batch_id": str(batch.id),
                "attendance_date": yesterday.isoformat(),
                "records": [{"student_id": str(stu_active.id), "status": "Absent"}],
            },
            headers=_auth_header(op),
        )
        assert r_bulk.status_code == 200
        assert r_bulk.json()["total_processed"] == 1
        assert any(
            isinstance(x, AuditLog) and x.action == "BULK_UPSERT" for x in bulk_session.added
        )

        # Inactive student rejected with 400
        r_inact = await client.put(
            "/api/v1/attendance/bulk",
            json={
                "batch_id": str(batch.id),
                "attendance_date": today.isoformat(),
                "records": [{"student_id": str(stu_inactive.id), "status": "Present"}],
            },
            headers=_auth_header(admin),
        )
        assert r_inact.status_code == 400
        assert r_inact.json()["error_code"] == "INACTIVE_STUDENT"

    # 3. Absent alert: 200 marks alert_sent=True and builds encoded wa.me URL; Present record -> 400
    present_att = Attendance(
        id=uuid4(),
        attendance_code="ATT-20261209-00002",
        attendance_date=today,
        batch_id=batch.id,
        student_id=stu_active.id,
        status="Present",
        marked_by=op.id,
        alert_sent=False,
        alert_sent_at=None,
        created_by=op.id,
        updated_by=op.id,
        created_at=now,
        updated_at=now,
    )

    def exec_alert(stmt):
        if _is_auth_user_lookup(stmt, op):
            return _FakeResult(value=op)
        params = stmt.compile().params
        aid = next(iter(params.values()), None)
        if aid == att_row.id:
            return _FakeResult(value=(att_row, stu_active, batch))
        if aid == present_att.id:
            return _FakeResult(value=(present_att, stu_active, batch))
        return _FakeResult(value=None)

    alert_session = FakeSession(execute_fn=exec_alert)
    _override_session(alert_session)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r_alert = await client.post(
            f"/api/v1/attendance/{att_row.id}/absent-alert", headers=_auth_header(op)
        )
        assert r_alert.status_code == 200
        assert r_alert.json()["alert_sent"] is True
        assert r_alert.json()["whatsapp_url"].startswith("https://wa.me/919876543210?text=")
        assert any(
            isinstance(x, AuditLog) and x.action == "ALERT_SENT" for x in alert_session.added
        )

        r_not_absent = await client.post(
            f"/api/v1/attendance/{present_att.id}/absent-alert", headers=_auth_header(op)
        )
        assert r_not_absent.status_code == 400

        r_404 = await client.post(
            f"/api/v1/attendance/{uuid4()}/absent-alert", headers=_auth_header(op)
        )
        assert r_404.status_code == 404

    app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# REQ-009..012, EDGE-003, EDGE-004, EDGE-006: Fees, Partials, Void, PDF, Reminder
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_fees_partial_full_409_overpay_400_void_pdf_and_reminder() -> None:
    """REQ-009..012 / EDGE-003 / EDGE-006: Partial receipts, 409 full paid, 400 overpay, void & PDF."""
    op = _make_user("operator")
    admin = _make_user("admin")
    today = today_ist()
    now = datetime.now(timezone.utc)
    batch = SimpleNamespace(id=uuid4(), batch_name="Class 12 Science")
    stu = SimpleNamespace(
        id=uuid4(),
        student_code="CP-2026-0010",
        full_name="Diya Nair",
        parent_name="Suresh Nair",
        parent_whatsapp="9876501234",
        batch_id=batch.id,
        monthly_fee_amount=Decimal("2000.00"),
        billing_cycle_day=10,
        enrollment_date=date(2026, 1, 1),
        status="Active",
    )
    inst = SimpleNamespace(
        id=op.institute_id,
        institute_name="ClassPulse Academy",
        address="Bengaluru",
        phone="+91-9876543210",
        upi_id="academy@upi",
        plan_status="Active",
        trial_ends_at=None,
        is_active=True,
        created_by=None,
        updated_by=None,
        created_at=now,
        updated_at=now,
    )

    existing_receipts: list[FeeReceipt] = []

    def exec_fees(stmt):
        sql = str(stmt)
        if _is_auth_user_lookup(stmt, op):
            params = stmt.compile().params
            uid = next(iter(params.values()), None)
            return _FakeResult(value=op if uid == op.id else admin)
        if "FROM students" in sql:
            params = stmt.compile().params
            sid = next(iter(params.values()), None)
            return _FakeResult(value=stu if sid == stu.id else None)
        if "FROM batches" in sql:
            return _FakeResult(value=batch)
        if "FROM institutes" in sql:
            return _FakeResult(value=inst)
        if "nextval('receipt_no_seq')" in sql:
            return _FakeResult(value=len(existing_receipts) + 1)
        if "FROM fee_receipts" in sql and "JOIN students" in sql:
            params = stmt.compile().params
            rid = next(iter(params.values()), None)
            found = next((r for r in existing_receipts if r.id == rid), None)
            return _FakeResult(value=(found, stu, batch) if found else None)
        if "FROM fee_receipts" in sql and "fee_receipts.id =" in sql:
            params = stmt.compile().params
            rid = next(iter(params.values()), None)
            found = next((r for r in existing_receipts if r.id == rid), None)
            return _FakeResult(value=found)
        if "FROM fee_receipts" in sql:
            return _FakeResult(rows=[r for r in existing_receipts if r.status != "Voided"])
        return _FakeResult(value=None)

    fee_session = FakeSession(execute_fn=exec_fees)
    _override_session(fee_session)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # 1. Partial payment 1200 of 2000 -> 201 status='Partial', balance=800
        r_p1 = await client.post(
            "/api/v1/fees/receipts",
            json={
                "student_id": str(stu.id),
                "fee_month": "2026-12",
                "amount_paid": 1200,
                "payment_mode": "UPI",
                "payment_date": today.isoformat(),
            },
            headers=_auth_header(op),
        )
        assert r_p1.status_code == 201
        assert r_p1.json()["status"] == "Partial"
        assert r_p1.json()["balance_remaining"] == 800.0
        existing_receipts.extend([x for x in fee_session.added if isinstance(x, FeeReceipt) and x not in existing_receipts])

        # 2. Overpayment 800.01 when 800 remains -> 400
        r_over = await client.post(
            "/api/v1/fees/receipts",
            json={
                "student_id": str(stu.id),
                "fee_month": "2026-12",
                "amount_paid": 800.01,
                "payment_mode": "Cash",
                "payment_date": today.isoformat(),
            },
            headers=_auth_header(op),
        )
        assert r_over.status_code == 400
        assert r_over.json()["error_code"] == "OVERPAYMENT_EXCEEDS_BALANCE"

        # 3. Reminder link when balance=800 -> 200 with UPI ID and exact pending_amount
        r_rem = await client.get(
            f"/api/v1/fees/reminder-link?student_id={stu.id}&fee_month=2026-12",
            headers=_auth_header(op),
        )
        assert r_rem.status_code == 200
        assert r_rem.json()["pending_amount"] == 800.0
        assert r_rem.json()["upi_id"] == "academy@upi"
        assert "https://wa.me/919876501234?text=" in r_rem.json()["whatsapp_url"]

        # 4. Second partial completing balance (800) -> 201 status='Paid', balance=0
        r_p2 = await client.post(
            "/api/v1/fees/receipts",
            json={
                "student_id": str(stu.id),
                "fee_month": "2026-12",
                "amount_paid": 800,
                "payment_mode": "Bank Transfer",
                "payment_date": today.isoformat(),
            },
            headers=_auth_header(op),
        )
        assert r_p2.status_code == 201
        assert r_p2.json()["status"] == "Paid"
        assert r_p2.json()["balance_remaining"] == 0.0
        existing_receipts.extend([x for x in fee_session.added if isinstance(x, FeeReceipt) and x not in existing_receipts])

        # 5. Duplicate payment when fully paid -> 409; reminder when balance=0 -> 400
        r_dup_paid = await client.post(
            "/api/v1/fees/receipts",
            json={
                "student_id": str(stu.id),
                "fee_month": "2026-12",
                "amount_paid": 100,
                "payment_mode": "Cash",
                "payment_date": today.isoformat(),
            },
            headers=_auth_header(op),
        )
        assert r_dup_paid.status_code == 409
        assert r_dup_paid.json()["error_code"] == "ALREADY_FULLY_PAID"

        r_rem_zero = await client.get(
            f"/api/v1/fees/reminder-link?student_id={stu.id}&fee_month=2026-12",
            headers=_auth_header(op),
        )
        assert r_rem_zero.status_code == 400

        # 6. Admin voids second receipt -> 200, restores balance, PDF renders VOID watermark
        target_rcpt = existing_receipts[1]
        r_void = await client.post(
            f"/api/v1/fees/receipts/{target_rcpt.id}/void",
            json={"void_reason": "Cheque bounced"},
            headers=_auth_header(admin),
        )
        assert r_void.status_code == 200
        assert r_void.json()["status"] == "Voided"
        assert r_void.json()["void_reason"] == "Cheque bounced"

        # Already voided -> 409
        r_revoid = await client.post(
            f"/api/v1/fees/receipts/{target_rcpt.id}/void",
            json={"void_reason": "Again"},
            headers=_auth_header(admin),
        )
        assert r_revoid.status_code == 409

        # Download voided PDF -> application/pdf with VOID watermark
        r_pdf = await client.get(
            f"/api/v1/fees/receipts/{target_rcpt.id}/pdf",
            headers=_auth_header(op),
        )
        assert r_pdf.status_code == 200
        assert r_pdf.headers["content-type"] == "application/pdf"
        pdf_text = "\n".join(p.extract_text() or "" for p in PdfReader(io.BytesIO(r_pdf.content)).pages)
        assert "VOID" in pdf_text
        assert "Cheque bounced" in pdf_text

    app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# REQ-013, EDGE-012, EDGE-016: Dashboard Summary (0% safe div, unmarked batches, overdue, viewer null)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_dashboard_summary_zero_marked_unmarked_batches_overdue_and_viewer_mask() -> None:
    """REQ-013 / EDGE-012 / EDGE-016: Safe 0% attendance, unmarked batches, clamped overdue, viewer URL=None."""
    admin = _make_user("admin")
    viewer = _make_user("viewer")
    now = datetime.now(timezone.utc)
    batch = SimpleNamespace(id=uuid4(), batch_name="Morning Batch", is_active=True)
    # Enrolled Jan 2026 with billing_cycle_day=31 -> Feb 2026 clamps to Feb 28 -> overdue in Mar 2026+
    stu = SimpleNamespace(
        id=uuid4(),
        student_code="CP-2026-0001",
        full_name="Aarav Sharma",
        parent_name="Rajesh Sharma",
        parent_whatsapp="9876543210",
        batch_id=batch.id,
        monthly_fee_amount=Decimal("2500.00"),
        billing_cycle_day=31,
        enrollment_date=date(2026, 1, 15),
        status="Active",
    )
    inst = SimpleNamespace(
        id=uuid4(),
        institute_name="ClassPulse",
        address="Bengaluru",
        phone="+91-9876543210",
        upi_id="cp@upi",
        plan_status="Active",
        trial_ends_at=None,
        is_active=True,
        created_by=None,
        updated_by=None,
        created_at=now,
        updated_at=now,
    )

    def exec_dash(stmt):
        sql = str(stmt)
        if _is_auth_user_lookup(stmt, admin):
            params = stmt.compile().params
            uid = next(iter(params.values()), None)
            return _FakeResult(value=admin if uid == admin.id else viewer)
        if "FROM students" in sql:
            return _FakeResult(rows=[(stu, batch.batch_name)])
        if "FROM batches" in sql:
            return _FakeResult(rows=[batch])
        if "FROM attendance" in sql:
            return _FakeResult(rows=[])
        if "FROM institutes" in sql:
            return _FakeResult(value=inst)
        if "FROM fee_receipts" in sql:
            return _FakeResult(rows=[])
        return _FakeResult(rows=[])

    _override_session(FakeSession(execute_fn=exec_dash))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r_admin = await client.get("/api/v1/dashboard/summary", headers=_auth_header(admin))
        assert r_admin.status_code == 200
        d = r_admin.json()
        assert d["total_active_students"] == 1
        assert d["today_attendance"]["total_marked"] == 0
        assert d["today_attendance"]["attendance_percentage"] == 0.0
        assert len(d["today_attendance"]["unmarked_batches"]) == 1
        assert len(d["overdue_students"]) >= 1
        assert d["overdue_students"][0]["whatsapp_reminder_url"].startswith("https://wa.me/91")

        r_viewer = await client.get("/api/v1/dashboard/summary", headers=_auth_header(viewer))
        assert r_viewer.status_code == 200
        assert r_viewer.json()["overdue_students"][0]["whatsapp_reminder_url"] is None

    app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# REQ-014 & REQ-015: Exports (including XML-escape PDF bug check) & Audit Logs
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_reports_exports_and_pdf_special_characters() -> None:
    """REQ-014: CSV/XLSX formula safety & PDF export with angle brackets in student/remarks."""
    admin = _make_user("admin")
    batch = SimpleNamespace(id=uuid4(), batch_name="Batch <A & B>")
    rcpt = SimpleNamespace(
        id=uuid4(),
        receipt_no="RCPT-202612-00001",
        student_id=uuid4(),
        batch_id=batch.id,
        fee_month="2026-12",
        amount_due=Decimal("2000.00"),
        amount_paid=Decimal("1000.00"),
        payment_mode="UPI",
        transaction_ref_no="=REF123",
        payment_date=date(2026, 12, 9),
        status="Partial",
        void_reason=None,
    )

    def exec_rep(stmt):
        sql = str(stmt)
        if _is_auth_user_lookup(stmt, admin):
            return _FakeResult(value=admin)
        if "FROM fee_receipts" in sql:
            return _FakeResult(rows=[(rcpt, "CP-2026-0001", "<b>Aarav", batch.batch_name)])
        return _FakeResult(rows=[])

    _override_session(FakeSession(execute_fn=exec_rep))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r_csv = await client.get(
            "/api/v1/reports/fees/export?fee_month=2026-12&format=csv",
            headers=_auth_header(admin),
        )
        assert r_csv.status_code == 200
        assert "'=REF123" in r_csv.text

        r_xlsx = await client.get(
            "/api/v1/reports/fees/export?fee_month=2026-12&format=xlsx",
            headers=_auth_header(admin),
        )
        assert r_xlsx.status_code == 200
        wb = load_workbook(io.BytesIO(r_xlsx.content))
        assert wb.active.cell(row=2, column=10).value == "'=REF123"

        # PDF export must handle '<' / HTML-like characters in student/batch names without 500
        r_pdf = await client.get(
            "/api/v1/reports/fees/export?fee_month=2026-12&format=pdf",
            headers=_auth_header(admin),
        )
        assert r_pdf.status_code == 200
        assert r_pdf.headers["content-type"] == "application/pdf"

    app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_audit_logs_viewer_and_invalid_date_range() -> None:
    """REQ-015 / API-031: Admin can query audit logs; invalid date_from > date_to returns 422."""
    admin = _make_user("admin")
    now = datetime.now(timezone.utc)
    entry = AuditLog(
        id=uuid4(),
        actor_user_id=admin.id,
        actor_role="admin",
        entity_type="fee_receipt",
        entity_id=uuid4(),
        action="VOID",
        reason="Wrong amount",
        metadata_json={"receipt_no": "RCPT-202612-00001"},
        created_by=admin.id,
        updated_by=admin.id,
        created_at=now,
        updated_at=now,
    )

    def exec_audit(stmt):
        sql = str(stmt)
        if _is_auth_user_lookup(stmt, admin):
            return _FakeResult(value=admin)
        if "count(audit_logs.id)" in sql:
            return _FakeResult(value=1)
        return _FakeResult(rows=[(entry, admin.full_name)])

    _override_session(FakeSession(execute_fn=exec_audit))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r_ok = await client.get("/api/v1/audit-logs?action=VOID", headers=_auth_header(admin))
        assert r_ok.status_code == 200
        assert r_ok.json()["total"] == 1
        assert r_ok.json()["items"][0]["reason"] == "Wrong amount"

        r_422 = await client.get(
            "/api/v1/audit-logs?date_from=2026-12-10&date_to=2026-12-01",
            headers=_auth_header(admin),
        )
        assert r_422.status_code == 422

    app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# Transaction Rollback & IntegrityError Verification
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_failed_multi_step_write_rolls_back_atomically() -> None:
    """Verify multi-step fee receipt creation rolls back transaction if PDF write fails."""
    op = _make_user("operator")
    today = today_ist()
    now = datetime.now(timezone.utc)
    batch = SimpleNamespace(id=uuid4(), batch_name="Maths")
    stu = SimpleNamespace(
        id=uuid4(),
        student_code="CP-2026-0001",
        full_name="Aarav",
        parent_name="Rajesh",
        parent_whatsapp="9876543210",
        batch_id=batch.id,
        monthly_fee_amount=Decimal("2000.00"),
    )
    inst = SimpleNamespace(
        id=uuid4(),
        institute_name="ClassPulse",
        address="Bengaluru",
        phone="+91-9876543210",
        upi_id="cp@upi",
        plan_status="Active",
        trial_ends_at=None,
        is_active=True,
        created_by=None,
        updated_by=None,
        created_at=now,
        updated_at=now,
    )

    def exec_tx(stmt):
        sql = str(stmt)
        if _is_auth_user_lookup(stmt, op):
            return _FakeResult(value=op)
        if "FROM students" in sql:
            return _FakeResult(value=stu)
        if "FROM batches" in sql:
            return _FakeResult(value=batch)
        if "FROM institutes" in sql:
            return _FakeResult(value=inst)
        if "nextval('receipt_no_seq')" in sql:
            return _FakeResult(value=1)
        return _FakeResult(rows=[])

    tx_session = FakeSession(execute_fn=exec_tx)
    _override_session(tx_session)

    with patch(
        "app.services.fee_service.generate_fee_receipt_pdf",
        side_effect=OSError("Disk full"),
    ):
        async with AsyncClient(
            transport=ASGITransport(app=app, raise_app_exceptions=False), base_url="http://test"
        ) as client:
            resp = await client.post(
                "/api/v1/fees/receipts",
                json={
                    "student_id": str(stu.id),
                    "fee_month": "2026-12",
                    "amount_paid": 1000,
                    "payment_mode": "UPI",
                    "payment_date": today.isoformat(),
                },
                headers=_auth_header(op),
            )
            assert resp.status_code == 500
            # Transaction started and rolled back, never committed, no AuditLog appended
            assert tx_session.begin_count == 1
            assert tx_session.commit_count == 0
            assert tx_session.rollback_count >= 1
            assert not any(isinstance(x, AuditLog) for x in tx_session.added)

    app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_integrity_error_returns_409_and_rolls_back() -> None:
    """Verify race-condition DB IntegrityError on student insert rolls back and returns 409."""
    op = _make_user("operator")
    batch = SimpleNamespace(
        id=uuid4(),
        batch_name="Maths",
        default_monthly_fee=Decimal("2000.00"),
        is_active=True,
    )

    def exec_race(stmt):
        sql = str(stmt)
        if _is_auth_user_lookup(stmt, op):
            return _FakeResult(value=op)
        if "FROM batches" in sql:
            return _FakeResult(value=batch)
        if "nextval('student_code_seq')" in sql:
            return _FakeResult(value=1)
        return _FakeResult(value=None)

    race_session = FakeSession(execute_fn=exec_race)

    async def flush_raise():
        raise IntegrityError("INSERT", {}, Exception("uq_students_normalized_name_whatsapp"))

    race_session.flush = flush_raise  # type: ignore[method-assign]
    _override_session(race_session)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.post(
            "/api/v1/students",
            json={
                "full_name": "Aarav Sharma",
                "parent_name": "Rajesh Sharma",
                "parent_whatsapp": "9876543210",
                "batch_id": str(batch.id),
                "billing_cycle_day": 5,
                "enrollment_date": "2026-12-01",
            },
            headers=_auth_header(op),
        )
        assert resp.status_code == 409
        assert resp.json()["error_code"] == "DUPLICATE_STUDENT"
        assert race_session.commit_count == 0
        assert race_session.rollback_count >= 1

    app.dependency_overrides.clear()



@pytest.mark.asyncio
async def test_attendance_logs_fee_ledger_receipts_and_attendance_export() -> None:
    """REQ-007 / REQ-009 / REQ-014: Attendance logs, fee ledger, receipt list, and attendance export."""
    op = _make_user("operator")
    viewer = _make_user("viewer")
    now = datetime.now(timezone.utc)
    today = today_ist()
    batch = SimpleNamespace(id=uuid4(), batch_name="Grade 10 Maths")
    stu = SimpleNamespace(
        id=uuid4(),
        student_code="CP-2026-0001",
        full_name="Aarav Sharma",
        parent_name="Rajesh Sharma",
        parent_whatsapp="9876543210",
        batch_id=batch.id,
        monthly_fee_amount=Decimal("2500.00"),
        billing_cycle_day=10,
        enrollment_date=date(2026, 1, 1),
        status="Active",
    )
    att = SimpleNamespace(
        id=uuid4(),
        attendance_code="ATT-20261209-00001",
        attendance_date=today,
        batch_id=batch.id,
        student_id=stu.id,
        status="Present",
        marked_by=op.id,
        alert_sent=False,
        alert_sent_at=None,
        updated_at=now,
    )
    rcpt = SimpleNamespace(
        id=uuid4(),
        receipt_no="RCPT-202612-00001",
        student_id=stu.id,
        batch_id=batch.id,
        fee_month="2026-12",
        amount_due=Decimal("2500.00"),
        amount_paid=Decimal("1000.00"),
        payment_mode="UPI",
        transaction_ref_no="UTR123",
        payment_date=today,
        status="Partial",
        remarks=None,
        void_reason=None,
        voided_by=None,
        voided_at=None,
        created_by=op.id,
        created_at=now,
    )

    def exec_queries(stmt):
        sql = str(stmt)
        if _is_auth_user_lookup(stmt, op):
            params = stmt.compile().params
            uid = next(iter(params.values()), None)
            return _FakeResult(value=op if uid == op.id else viewer)
        if "count(attendance.id)" in sql or "count(fee_receipts.id)" in sql:
            return _FakeResult(value=1)
        if "FROM attendance" in sql and "JOIN batches" in sql:
            return _FakeResult(
                rows=[(att, batch.batch_name, stu.student_code, stu.full_name, stu.parent_whatsapp, op.full_name)]
            )
        if "FROM attendance" in sql:
            return _FakeResult(rows=[att])
        if "FROM students" in sql:
            return _FakeResult(rows=[(stu, batch.batch_name)])
        if "FROM fee_receipts" in sql and "DISTINCT" in sql:
            return _FakeResult(rows=[])
        if "FROM fee_receipts" in sql and "JOIN students" in sql:
            return _FakeResult(rows=[(rcpt, stu.student_code, stu.full_name, batch.batch_name)])
        if "FROM fee_receipts" in sql:
            return _FakeResult(rows=[rcpt])
        if "SELECT batches.id" in sql:
            params = stmt.compile().params
            bid = next(iter(params.values()), None)
            return _FakeResult(value=batch.id if bid == batch.id else None)
        return _FakeResult(rows=[])

    _override_session(FakeSession(execute_fn=exec_queries))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # API-017: attendance logs 200 & 422 invalid date range
        r_att = await client.get("/api/v1/attendance?status=Present", headers=_auth_header(viewer))
        assert r_att.status_code == 200
        assert r_att.json()["total"] == 1

        r_att_bad = await client.get(
            "/api/v1/attendance?date_from=2026-12-10&date_to=2026-12-01",
            headers=_auth_header(viewer),
        )
        assert r_att_bad.status_code == 422

        # API-019: monthly fee ledger 200
        r_ledger = await client.get(
            "/api/v1/fees/ledger?fee_month=2026-12", headers=_auth_header(viewer)
        )
        assert r_ledger.status_code == 200
        assert r_ledger.json()["items"][0]["ledger_status"] == "Partial"
        assert r_ledger.json()["items"][0]["balance_remaining"] == 1500.0

        # API-020: receipts list 200
        r_rcpts = await client.get("/api/v1/fees/receipts", headers=_auth_header(viewer))
        assert r_rcpts.status_code == 200
        assert r_rcpts.json()["total"] == 1

        # API-030: operator CAN export attendance report (CSV/XLSX/PDF), and missing batch -> 404
        r_exp = await client.get(
            "/api/v1/reports/attendance/export?fee_month=2026-12&format=csv",
            headers=_auth_header(op),
        )
        assert r_exp.status_code == 200
        assert "Attendance %" in r_exp.text

        r_exp_pdf = await client.get(
            "/api/v1/reports/attendance/export?fee_month=2026-12&format=pdf",
            headers=_auth_header(op),
        )
        assert r_exp_pdf.status_code == 200
        assert r_exp_pdf.headers["content-type"] == "application/pdf"

        r_exp_404 = await client.get(
            f"/api/v1/reports/attendance/export?fee_month=2026-12&batch_id={uuid4()}&format=csv",
            headers=_auth_header(op),
        )
        assert r_exp_404.status_code == 404

    app.dependency_overrides.clear()

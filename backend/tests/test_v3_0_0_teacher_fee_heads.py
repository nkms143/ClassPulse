"""ClassPulse v3.0.0 tests: Teacher RBAC allowlist, fee heads, opt-in overrides, idempotency, handover (EDGE-023..EDGE-041)."""

from collections.abc import AsyncGenerator
from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from typing import cast
from uuid import uuid4

import pytest
from fastapi.routing import APIRoute
from httpx import ASGITransport, AsyncClient

from app.core.database import get_db
from app.core.security import create_access_token, hash_password
from app.main import app
from app.models.batch import Batch
from app.models.fee_head import FeeHead
from app.models.fee_receipt import FeeReceipt
from app.models.institute import Institute
from app.models.student import Student
from app.models.student_fee_override import StudentFeeOverride
from app.models.teacher_assignment import TeacherClassAssignment, TeacherFeeHeadPermission
from app.models.user import User


class _FakeResult:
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
    def __init__(self, session: "FakeSession") -> None:
        self.session = session

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, _exc_val, _exc_tb):
        if exc_type is not None:
            self.session.rolled_back = True
        return False


class FakeSession:
    def __init__(self, execute_fn=None) -> None:
        self._execute_fn = execute_fn
        self.added: list[object] = []
        self.rolled_back = False

    def begin(self) -> _FakeTx:
        return _FakeTx(self)

    def add(self, obj: object) -> None:
        if getattr(obj, "id", None) is None:
            setattr(obj, "id", uuid4())
        now = datetime.now(timezone.utc)
        if hasattr(obj, "created_at") and getattr(obj, "created_at", None) is None:
            setattr(obj, "created_at", now)
        if hasattr(obj, "updated_at") and getattr(obj, "updated_at", None) is None:
            setattr(obj, "updated_at", now)
        self.added.append(obj)

    async def flush(self) -> None:
        pass

    async def commit(self) -> None:
        pass

    async def rollback(self) -> None:
        self.rolled_back = True

    def expunge(self, _obj: object) -> None:
        pass

    async def execute(self, stmt, *_args, **_kwargs):
        if self._execute_fn is None:
            return _FakeResult()
        return self._execute_fn(stmt)


def _override_db(session: FakeSession) -> None:
    async def _gen() -> AsyncGenerator[FakeSession, None]:
        yield session

    app.dependency_overrides[get_db] = _gen


def _make_institute(
    inst_id=None,
    *,
    plan_status: str = "Active",
    trial_ends_at=None,
) -> Institute:
    now = datetime.now(timezone.utc)
    return Institute(
        id=inst_id or uuid4(),
        institute_name="Pulse Academy",
        address="Bengaluru",
        phone="9876543210",
        upi_id="pulse@upi",
        plan_status=plan_status,
        trial_ends_at=trial_ends_at,
        is_active=True,
        institute_type="school",
        features={},
        created_at=now,
        updated_at=now,
    )


def _make_user(
    role: str,
    institute_id=None,
    *,
    allow_multiple_classes: bool = False,
    can_collect_fees: bool = False,
) -> User:
    now = datetime.now(timezone.utc)
    uid = uuid4()
    resolved_inst = None if role == "super_admin" else (institute_id or uuid4())
    return User(
        id=uid,
        institute_id=resolved_inst,
        full_name=f"User {role}",
        email=f"{role}.{uid.hex[:6]}@classpulse.local",
        password_hash=hash_password("StrongPass@123"),
        role=role,
        allow_multiple_classes=allow_multiple_classes,
        can_collect_fees=can_collect_fees,
        is_active=True,
        token_version=1,
        created_by=None,
        updated_by=None,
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


@pytest.mark.asyncio
async def test_teacher_deny_by_default_route_allowlist() -> None:
    """EDGE-028 / Deny-by-default: Every non-allowlisted /api/v1 route MUST reject role='teacher' with 403."""
    inst = _make_institute()
    teacher = _make_user("teacher", inst.id, can_collect_fees=True)

    teacher_allowed = {
        ("GET", "/api/v1/health"),
        ("POST", "/api/v1/auth/login"),
        ("POST", "/api/v1/auth/register-institute/send-otp"),
        ("POST", "/api/v1/auth/register-institute/verify"),
        ("POST", "/api/v1/auth/forgot-password/send-otp"),
        ("POST", "/api/v1/auth/forgot-password/reset"),
        ("POST", "/api/v1/super-admin/login"),
        ("GET", "/api/v1/auth/me"),
        ("POST", "/api/v1/auth/logout"),
        ("GET", "/api/v1/batches"),
        ("GET", "/api/v1/attendance/sheet"),
        ("PUT", "/api/v1/attendance/bulk"),
        ("GET", "/api/v1/attendance"),
        ("POST", "/api/v1/attendance/{attendance_id}/absent-alert"),
        ("GET", "/api/v1/fees/ledger"),
        ("GET", "/api/v1/fees/receipts"),
        ("POST", "/api/v1/fees/receipts"),
        ("POST", "/api/v1/fees/receipts/bulk"),
        ("POST", "/api/v1/fees/receipts/bulk-pdf"),
        ("GET", "/api/v1/fees/receipts/{receipt_id}/pdf"),
        ("GET", "/api/v1/fees/student-ledger"),
        ("GET", "/api/v1/fees/handover-summary"),
        ("GET", "/api/v1/fee-heads"),
        ("GET", "/api/v1/teacher/dashboard"),
        ("GET", "/api/v1/teacher/students"),
    }

    def execute_fn(stmt):
        sql = str(stmt)
        if "FROM users" in sql:
            return _FakeResult(value=teacher)
        if "FROM institutes" in sql:
            return _FakeResult(value=inst)
        return _FakeResult()

    fake_session = FakeSession(execute_fn)
    _override_db(fake_session)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            for route in app.routes:
                if not isinstance(route, APIRoute):
                    continue
                if not route.path.startswith("/api/v1"):
                    continue
                for method in sorted(route.methods - {"HEAD", "OPTIONS"}):
                    if (method, route.path) in teacher_allowed:
                        continue
                    # EDGE-061: API-079 webhook is authenticated via X-MSG91-Webhook-Secret, not JWT.
                    if (method, route.path) == ("POST", "/api/v1/webhooks/msg91/whatsapp"):
                        resp = await client.request(
                            method, route.path, headers=_auth_headers(teacher), json={}
                        )
                        assert resp.status_code in (401, 503), (
                            f"Webhook {method} {route.path} returned {resp.status_code} without secret"
                        )
                        continue
                    url = route.path
                    for param in route.param_convertors:
                        url = url.replace(f"{{{param}}}", str(uuid4()))
                    if route.path == "/api/v1/fees/ledger" and method == "GET":
                        url = f"{url}?fee_month=2026-04"
                    resp = await client.request(method, url, headers=_auth_headers(teacher))
                    assert resp.status_code == 403, (
                        f"Route {method} {route.path} returned {resp.status_code} for role='teacher' "
                        f"instead of 403: {resp.text}"
                    )
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_teacher_lockout_when_institute_suspended_or_trial_expired() -> None:
    """EDGE-023: role='teacher' is locked out with 403 when institute is Suspended or Trial expired."""
    suspended_inst = _make_institute(plan_status="Suspended")
    teacher = _make_user("teacher", suspended_inst.id)

    def execute_fn(stmt):
        sql = str(stmt)
        if "FROM users" in sql:
            return _FakeResult(value=teacher)
        if "FROM institutes" in sql:
            return _FakeResult(value=suspended_inst)
        return _FakeResult()

    fake_session = FakeSession(execute_fn)
    _override_db(fake_session)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            resp = await client.get("/api/v1/auth/me", headers=_auth_headers(teacher))
        assert resp.status_code == 403
        assert resp.json()["error_code"] == "INSTITUTE_SUSPENDED"
    finally:
        app.dependency_overrides.clear()

    expired_inst = _make_institute(
        plan_status="Trial",
        trial_ends_at=datetime(2020, 1, 1, tzinfo=timezone.utc),
    )
    teacher_trial = _make_user("teacher", expired_inst.id)
    def execute_fn_trial(stmt):
        sql = str(stmt)
        if "FROM users" in sql:
            return _FakeResult(value=teacher_trial)
        if "FROM institutes" in sql:
            return _FakeResult(value=expired_inst)
        return _FakeResult()

    _override_db(FakeSession(execute_fn_trial))
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            resp = await client.get("/api/v1/auth/me", headers=_auth_headers(teacher_trial))
        assert resp.status_code == 403
        assert resp.json()["error_code"] == "TRIAL_EXPIRED"
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_teacher_dashboard_and_students_omit_fee_fields_when_cannot_collect() -> None:
    """EDGE-026/027: TeacherDashboardResponse & TeacherStudentResponse omit fee keys when can_collect_fees=False."""
    inst = _make_institute()
    teacher = _make_user("teacher", inst.id, can_collect_fees=False)
    batch_id = uuid4()
    now = datetime.now(timezone.utc)
    batch = Batch(
        id=batch_id,
        institute_id=inst.id,
        batch_name="Class 5A",
        schedule_description="Morning",
        default_monthly_fee=Decimal("1500.00"),
        is_active=True,
        created_by=teacher.id,
        updated_by=teacher.id,
        created_at=now,
        updated_at=now,
    )
    student = Student(
        id=uuid4(),
        institute_id=inst.id,
        student_code="STU-0001",
        full_name="Aarav Sharma",
        parent_name="Ramesh Sharma",
        parent_whatsapp="9876543210",
        batch_id=batch_id,
        monthly_fee_amount=Decimal("1500.00"),
        enrollment_date=date(2026, 4, 1),
        status="Active",
        created_by=teacher.id,
        updated_by=teacher.id,
        created_at=now,
        updated_at=now,
    )

    tca = TeacherClassAssignment(
        id=uuid4(),
        institute_id=inst.id,
        user_id=teacher.id,
        batch_id=batch_id,
        is_primary=True,
        created_by=teacher.id,
        created_at=now,
    )

    def execute_fn(stmt):
        sql = str(stmt)
        if "FROM users" in sql:
            return _FakeResult(value=teacher)
        if "FROM institutes" in sql:
            return _FakeResult(value=inst)
        if "FROM teacher_class_assignments" in sql and "JOIN batches" in sql:
            return _FakeResult(rows=[(tca, batch.batch_name)])
        if "FROM teacher_class_assignments" in sql:
            return _FakeResult(rows=[batch_id])
        if "FROM students" in sql and "count(" in sql.lower():
            return _FakeResult(value=1)
        if "FROM students" in sql and "JOIN batches" in sql:
            return _FakeResult(rows=[(student, batch.batch_name)])
        if "FROM students" in sql:
            return _FakeResult(rows=[batch_id])
        if "FROM attendance" in sql:
            return _FakeResult(rows=[])
        return _FakeResult()

    fake_session = FakeSession(execute_fn)
    _override_db(fake_session)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            dash_resp = await client.get("/api/v1/teacher/dashboard", headers=_auth_headers(teacher))
            assert dash_resp.status_code == 200
            dash_json = dash_resp.json()
            assert dash_json["can_collect_fees"] is False
            assert "today_collected_by_me" not in dash_json
            assert "permitted_fee_heads" not in dash_json

            stu_resp = await client.get("/api/v1/teacher/students", headers=_auth_headers(teacher))
            assert stu_resp.status_code == 200
            stu_json = stu_resp.json()
            assert len(stu_json["items"]) == 1
            item = stu_json["items"][0]
            assert "monthly_fee_amount" not in item
            assert "current_month_balance" not in item
            assert "fee_status" not in item

            # Also verify fee endpoints return 403 when can_collect_fees=False
            fee_resp = await client.get("/api/v1/fees/handover-summary", headers=_auth_headers(teacher))
            assert fee_resp.status_code == 403
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_teacher_allow_multiple_classes_guard_on_user_update() -> None:
    """EDGE-024/025: Flipping allow_multiple_classes=False when >=2 classes assigned returns 409."""
    inst = _make_institute()
    admin = _make_user("admin", inst.id)
    teacher = _make_user("teacher", inst.id, allow_multiple_classes=True)

    def execute_fn(stmt):
        sql = str(stmt)
        if "FROM users" in sql:
            params = stmt.compile().params
            if teacher.id in params.values():
                return _FakeResult(value=teacher)
            return _FakeResult(value=admin)
        if "FROM institutes" in sql:
            return _FakeResult(value=inst)
        if "FROM teacher_class_assignments" in sql:
            return _FakeResult(value=2)
        return _FakeResult()

    fake_session = FakeSession(execute_fn)
    _override_db(fake_session)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            resp = await client.patch(
                f"/api/v1/users/{teacher.id}",
                headers=_auth_headers(admin),
                json={"allow_multiple_classes": False},
            )
        assert resp.status_code == 409
        assert resp.json()["error_code"] == "TEACHER_MULTIPLE_CLASSES_ASSIGNED"
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_fee_head_system_default_and_duplicate_guards() -> None:
    """EDGE-030/031: Cannot deactivate Tuition Fee or flip is_monthly; duplicate normalized name returns 409."""
    inst = _make_institute()
    admin = _make_user("admin", inst.id)
    tuition = FeeHead(
        id=uuid4(),
        institute_id=inst.id,
        head_name="Tuition Fee",
        default_amount=Decimal("1000.00"),
        is_monthly=True,
        is_system_default=True,
        is_active=True,
        created_by=admin.id,
        updated_by=admin.id,
    )

    def execute_fn(stmt):
        sql = str(stmt)
        if "FROM users" in sql:
            return _FakeResult(value=admin)
        if "FROM institutes" in sql:
            return _FakeResult(value=inst)
        if "FROM fee_heads" in sql:
            return _FakeResult(value=tuition, rows=[tuition])
        return _FakeResult()

    fake_session = FakeSession(execute_fn)
    _override_db(fake_session)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            r1 = await client.patch(
                f"/api/v1/fee-heads/{tuition.id}",
                headers=_auth_headers(admin),
                json={"is_active": False},
            )
            assert r1.status_code == 409
            r3 = await client.post(
                "/api/v1/fee-heads",
                headers=_auth_headers(admin),
                json={"head_name": "  tuition   fee ", "default_amount": 500, "is_monthly": True},
            )
            assert r3.status_code == 409
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_non_monthly_fee_head_idempotency_replay_and_conflict() -> None:
    """EDGE-032: Non-monthly head requires idempotency_key, replays exact match, returns 409 on payload mismatch."""
    inst = _make_institute()
    admin = _make_user("admin", inst.id)
    batch_id = uuid4()
    now = datetime.now(timezone.utc)
    batch = Batch(
        id=batch_id,
        institute_id=inst.id,
        batch_name="Class 6",
        schedule_description=None,
        default_monthly_fee=Decimal("1200.00"),
        is_active=True,
        created_by=admin.id,
        updated_by=admin.id,
        created_at=now,
        updated_at=now,
    )
    student = Student(
        id=uuid4(),
        institute_id=inst.id,
        student_code="STU-0010",
        full_name="Diya Verma",
        parent_name="Suresh Verma",
        parent_whatsapp="9876543210",
        batch_id=batch_id,
        monthly_fee_amount=Decimal("1200.00"),
        enrollment_date=date(2026, 4, 1),
        status="Active",
        created_by=admin.id,
        updated_by=admin.id,
        created_at=now,
        updated_at=now,
    )
    exam_head = FeeHead(
        id=uuid4(),
        institute_id=inst.id,
        head_name="Annual Exam Fee",
        default_amount=Decimal("500.00"),
        is_monthly=False,
        is_system_default=False,
        is_active=True,
        created_by=admin.id,
        updated_by=admin.id,
    )
    existing_rcpt = FeeReceipt(
        id=uuid4(),
        institute_id=inst.id,
        receipt_no="RCPT-202604-00099",
        student_id=student.id,
        batch_id=batch_id,
        fee_head_id=exam_head.id,
        fee_month="2026-04",
        idempotency_key="idem-key-12345678",
        amount_due=Decimal("500.00"),
        amount_paid=Decimal("500.00"),
        discount_amount=Decimal("0.00"),
        discount_reason=None,
        payment_mode="UPI",
        transaction_ref_no="UPI999",
        payment_date=date(2026, 4, 10),
        status="Paid",
        remarks=None,
        pdf_storage_key=None,
        created_by=admin.id,
        updated_by=admin.id,
        created_at=now,
        updated_at=now,
    )

    state = {"existing": None}

    def execute_fn(stmt):
        sql = str(stmt)
        if "FROM users" in sql:
            return _FakeResult(value=admin)
        if "FROM institutes" in sql:
            return _FakeResult(value=inst)
        if "FROM students" in sql:
            return _FakeResult(value=student)
        if "FROM batches" in sql:
            return _FakeResult(value=batch)
        if "FROM fee_heads" in sql:
            return _FakeResult(value=exam_head)
        if "FROM fee_receipts" in sql and "idempotency_key" in sql:
            return _FakeResult(value=state["existing"])
        if "nextval('receipt_no_seq')" in sql:
            return _FakeResult(value=99)
        return _FakeResult()

    fake_session = FakeSession(execute_fn)
    _override_db(fake_session)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # Missing idempotency_key for non-monthly head -> 422
            missing = await client.post(
                "/api/v1/fees/receipts",
                headers=_auth_headers(admin),
                json={
                    "student_id": str(student.id),
                    "fee_head_id": str(exam_head.id),
                    "fee_month": "2026-04",
                    "amount_paid": 500,
                    "payment_mode": "UPI",
                    "transaction_ref_no": "UPI999",
                    "payment_date": "2026-04-10",
                },
            )
            assert missing.status_code == 422

            # Replay same key & same payload -> returns existing receipt
            state["existing"] = existing_rcpt
            replay = await client.post(
                "/api/v1/fees/receipts",
                headers=_auth_headers(admin),
                json={
                    "student_id": str(student.id),
                    "fee_head_id": str(exam_head.id),
                    "fee_month": "2026-04",
                    "idempotency_key": "idem-key-12345678",
                    "amount_paid": 500,
                    "payment_mode": "UPI",
                    "transaction_ref_no": "UPI999",
                    "payment_date": "2026-04-10",
                },
            )
            assert replay.status_code == 200
            assert replay.json()["receipt_no"] == "RCPT-202604-00099"
            assert replay.json()["status"] == "Paid"

            # Same key & different payload -> 409 conflict
            conflict = await client.post(
                "/api/v1/fees/receipts",
                headers=_auth_headers(admin),
                json={
                    "student_id": str(student.id),
                    "fee_head_id": str(exam_head.id),
                    "fee_month": "2026-04",
                    "idempotency_key": "idem-key-12345678",
                    "amount_paid": 600,
                    "payment_mode": "UPI",
                    "transaction_ref_no": "UPI999",
                    "payment_date": "2026-04-10",
                },
            )
            assert conflict.status_code == 409
            assert conflict.json()["error_code"] == "IDEMPOTENCY_CONFLICT"
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_opt_in_monthly_non_tuition_requires_override() -> None:
    """EDGE-037 / EDGE-038 / EDGE-047: Opt-in monthly non-Tuition head without active override returns 422 NOT_ENROLLED_IN_FEE_HEAD."""
    inst = _make_institute()
    admin = _make_user("admin", inst.id)
    batch_id = uuid4()
    now = datetime.now(timezone.utc)
    batch = Batch(
        id=batch_id,
        institute_id=inst.id,
        batch_name="Class 6",
        schedule_description=None,
        default_monthly_fee=Decimal("1200.00"),
        is_active=True,
        created_by=admin.id,
        updated_by=admin.id,
        created_at=now,
        updated_at=now,
    )
    student = Student(
        id=uuid4(),
        institute_id=inst.id,
        student_code="STU-0011",
        full_name="Kabir Roy",
        parent_name="Amit Roy",
        parent_whatsapp="9876543210",
        batch_id=batch_id,
        monthly_fee_amount=Decimal("1200.00"),
        enrollment_date=date(2026, 4, 1),
        status="Active",
        created_by=admin.id,
        updated_by=admin.id,
        created_at=now,
        updated_at=now,
    )
    transport_head = FeeHead(
        id=uuid4(),
        institute_id=inst.id,
        head_name="Transport Fee",
        default_amount=Decimal("800.00"),
        is_monthly=True,
        is_system_default=False,
        is_active=True,
        created_by=admin.id,
        updated_by=admin.id,
    )

    def execute_fn(stmt):
        sql = str(stmt)
        if "FROM users" in sql:
            return _FakeResult(value=admin)
        if "FROM institutes" in sql:
            return _FakeResult(value=inst)
        if "FROM students" in sql:
            return _FakeResult(value=student)
        if "FROM batches" in sql:
            return _FakeResult(value=batch)
        if "FROM fee_heads" in sql:
            return _FakeResult(value=transport_head)
        if "FROM student_fee_overrides" in sql:
            return _FakeResult(value=None)
        if "FROM fee_receipts" in sql:
            return _FakeResult(rows=[])
        return _FakeResult()

    fake_session = FakeSession(execute_fn)
    _override_db(fake_session)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            resp = await client.post(
                "/api/v1/fees/receipts",
                headers=_auth_headers(admin),
                json={
                    "student_id": str(student.id),
                    "fee_head_id": str(transport_head.id),
                    "fee_month": "2026-04",
                    "amount_paid": 800,
                    "payment_mode": "Cash",
                    "payment_date": "2026-04-10",
                },
            )
        assert resp.status_code == 422
        assert resp.json()["error_code"] == "NOT_ENROLLED_IN_FEE_HEAD"
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_handover_summary_splits_payment_modes() -> None:
    """EDGE-034: End-of-Day Handover Summary splits Cash, UPI, Bank Transfer accurately."""
    inst = _make_institute()
    teacher = _make_user("teacher", inst.id, can_collect_fees=True)

    def execute_fn(stmt):
        sql = str(stmt)
        if "FROM users" in sql:
            return _FakeResult(value=teacher)
        if "FROM institutes" in sql:
            return _FakeResult(value=inst)
        if "FROM fee_receipts" in sql:
            return _FakeResult(
                rows=[
                    ("Cash", Decimal("1500.00")),
                    ("UPI", Decimal("2200.00")),
                    ("Bank Transfer", Decimal("800.00")),
                ]
            )
        return _FakeResult()

    fake_session = FakeSession(execute_fn)
    _override_db(fake_session)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            resp = await client.get(
                "/api/v1/fees/handover-summary?target_date=2026-04-10",
                headers=_auth_headers(teacher),
            )
        assert resp.status_code == 200
        body = resp.json()
        assert body["by_payment_mode"]["cash"] == 1500.0
        assert body["by_payment_mode"]["upi"] == 2200.0
        assert body["by_payment_mode"]["bank_transfer"] == 800.0
        assert body["total_collected"] == 4500.0
        assert body["receipt_count"] == 3
    finally:
        app.dependency_overrides.clear()


def test_migration_0007_downgrade_guard_exists() -> None:
    """EDGE-035: Migration 0007 downgrade() enforces RuntimeError guard if teacher users exist."""
    from pathlib import Path

    mig_path = (
        Path(__file__).resolve().parents[1]
        / "migrations"
        / "versions"
        / "0007_v3_0_0_teacher_fee_heads.py"
    )
    if not mig_path.exists():
        mig_path = (
            Path(__file__).resolve().parents[1]
            / "alembic"
            / "versions"
            / "0007_v3_0_0_teacher_fee_heads.py"
        )
    text = mig_path.read_text(encoding="utf-8")
    assert "role = 'teacher'" in text
    assert "RuntimeError" in text


@pytest.mark.asyncio
async def test_monthly_non_tuition_override_in_ledger_and_dashboard_summary() -> None:
    """Enrolled monthly non-Tuition fee_head (Bus Fee) appears in API-019 ledger & API-028 dashboard summary."""
    inst = _make_institute()
    admin = _make_user("admin", inst.id)
    now = datetime.now(timezone.utc)
    batch = Batch(
        id=uuid4(),
        institute_id=inst.id,
        batch_name="Class 7A",
        schedule_description=None,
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
        student_code="STU-0021",
        full_name="Meera Nair",
        parent_name="Ravi Nair",
        parent_whatsapp="9876543210",
        batch_id=batch.id,
        monthly_fee_amount=Decimal("1000.00"),
        billing_cycle_day=1,
        enrollment_date=date(2026, 12, 1),
        status="Active",
        created_by=admin.id,
        updated_by=admin.id,
        created_at=now,
        updated_at=now,
    )
    tuition_head = FeeHead(
        id=uuid4(),
        institute_id=inst.id,
        head_name="Tuition Fee",
        default_amount=Decimal("1000.00"),
        is_monthly=True,
        is_system_default=True,
        is_active=True,
        created_by=admin.id,
        updated_by=admin.id,
    )
    bus_head = FeeHead(
        id=uuid4(),
        institute_id=inst.id,
        head_name="Bus Fee",
        default_amount=Decimal("600.00"),
        is_monthly=True,
        is_system_default=False,
        is_active=True,
        created_by=admin.id,
        updated_by=admin.id,
    )
    bus_override = StudentFeeOverride(
        id=uuid4(),
        institute_id=inst.id,
        student_id=student.id,
        fee_head_id=bus_head.id,
        is_enrolled=True,
        amount=Decimal("600.00"),
        effective_from=date(2026, 12, 1),
        created_by=admin.id,
        updated_by=admin.id,
        created_at=now,
        updated_at=now,
    )
    bus_paid_receipt = FeeReceipt(
        id=uuid4(),
        institute_id=inst.id,
        receipt_no="RCPT-202612-00001",
        student_id=student.id,
        batch_id=batch.id,
        fee_head_id=bus_head.id,
        fee_month="2026-12",
        idempotency_key="bus-pay-202612-0001",
        amount_due=Decimal("600.00"),
        amount_paid=Decimal("600.00"),
        discount_amount=Decimal("0.00"),
        discount_reason=None,
        payment_mode="Cash",
        transaction_ref_no=None,
        payment_date=date(2026, 12, 5),
        status="Paid",
        remarks=None,
        pdf_storage_key=None,
        created_by=admin.id,
        updated_by=admin.id,
        created_at=now,
        updated_at=now,
    )
    state: dict[str, list[FeeReceipt]] = {"receipts": []}

    def execute_fn(stmt):
        sql = str(stmt)
        if "FROM users" in sql:
            return _FakeResult(value=admin)
        if "FROM institutes" in sql:
            return _FakeResult(value=inst)
        if "FROM fee_heads" in sql:
            if "WHERE fee_heads.id =" in sql:
                return _FakeResult(value=bus_head)
            return _FakeResult(rows=[tuition_head, bus_head])
        if "FROM batches" in sql and "students" not in sql:
            return _FakeResult(rows=[batch])
        if "FROM students" in sql:
            return _FakeResult(rows=[(student, batch.batch_name)])
        if "FROM student_fee_overrides" in sql:
            return _FakeResult(rows=[bus_override])
        if "FROM attendance" in sql:
            return _FakeResult(rows=[])
        if "FROM student_fee_history" in sql:
            return _FakeResult(rows=[])
        if "FROM non_billing_months" in sql:
            return _FakeResult(rows=[])
        if "FROM fee_receipts" in sql:
            return _FakeResult(rows=state["receipts"])
        return _FakeResult()

    fake_session = FakeSession(execute_fn)
    _override_db(fake_session)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            ledger_resp = await client.get(
                f"/api/v1/fees/ledger?fee_month=2026-12&fee_head_id={bus_head.id}",
                headers=_auth_headers(admin),
            )
            assert ledger_resp.status_code == 200
            ledger_body = ledger_resp.json()
            assert ledger_body["total"] == 1
            assert ledger_body["items"][0]["student_id"] == str(student.id)
            assert ledger_body["items"][0]["fee_head_id"] == str(bus_head.id)
            assert ledger_body["items"][0]["head_name"] == "Bus Fee"
            assert ledger_body["items"][0]["amount_due"] == 600.0
            assert ledger_body["items"][0]["balance_remaining"] == 600.0
            assert ledger_body["items"][0]["ledger_status"] == "Pending"

            dash_resp = await client.get(
                "/api/v1/dashboard/summary?fee_month=2026-12",
                headers=_auth_headers(admin),
            )
            assert dash_resp.status_code == 200
            dash_body = dash_resp.json()
            # 1000.0 (Tuition) + 600.0 (Bus) = 1600.0
            assert dash_body["current_month_fees"]["total_pending"] == 1600.0
            assert dash_body["overdue_amount"] == 1600.0
            assert dash_body["all_time_pending_amount"] == 1600.0
            overdue_heads = {item["head_name"]: item for item in dash_body["overdue_students"]}
            assert "Tuition Fee" in overdue_heads
            assert "Bus Fee" in overdue_heads
            assert overdue_heads["Bus Fee"]["fee_head_id"] == str(bus_head.id)
            assert overdue_heads["Bus Fee"]["is_monthly"] is True
            assert overdue_heads["Bus Fee"]["amount_due"] == 600.0
            assert overdue_heads["Bus Fee"]["balance_remaining"] == 600.0

            # Now record a paid receipt for Bus Fee in 2026-12 and verify collected_by_head
            state["receipts"] = [bus_paid_receipt]
            dash_paid_resp = await client.get(
                "/api/v1/dashboard/summary?fee_month=2026-12",
                headers=_auth_headers(admin),
            )
            assert dash_paid_resp.status_code == 200
            dash_paid = dash_paid_resp.json()
            assert dash_paid["current_month_fees"]["total_collected"] == 600.0
            assert dash_paid["current_month_fees"]["total_pending"] == 1000.0
            by_head = {
                item["fee_head_id"]: item
                for item in dash_paid["current_month_fees"]["collected_by_head"]
            }
            assert str(bus_head.id) in by_head
            assert by_head[str(bus_head.id)] == {
                "fee_head_id": str(bus_head.id),
                "head_name": "Bus Fee",
                "is_monthly": True,
                "total_collected": 600.0,
            }
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_receipt_pdf_generation_for_monthly_and_non_monthly_fee_heads() -> None:
    """Receipt PDF endpoint returns 200 application/pdf for both monthly (Bus-Fee) and non-monthly (Annual Academic Fee) heads."""
    inst = _make_institute()  # institute_type="school"
    admin = _make_user("admin", inst.id)
    now = datetime.now(timezone.utc)
    batch = Batch(
        id=uuid4(),
        institute_id=inst.id,
        batch_name="Class 8A",
        schedule_description=None,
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
        student_code="STU-0030",
        full_name="Rohan Das",
        parent_name="Suman Das",
        parent_whatsapp="9876543210",
        batch_id=batch.id,
        monthly_fee_amount=Decimal("1000.00"),
        enrollment_date=date(2026, 4, 1),
        status="Active",
        created_by=admin.id,
        updated_by=admin.id,
        created_at=now,
        updated_at=now,
    )
    bus_head = FeeHead(
        id=uuid4(),
        institute_id=inst.id,
        head_name="Bus-Fee",
        default_amount=Decimal("700.00"),
        is_monthly=True,
        is_system_default=False,
        is_active=True,
        created_by=admin.id,
        updated_by=admin.id,
    )
    annual_head = FeeHead(
        id=uuid4(),
        institute_id=inst.id,
        head_name="Annual Academic Fee",
        default_amount=Decimal("5000.00"),
        is_monthly=False,
        is_system_default=False,
        is_active=True,
        created_by=admin.id,
        updated_by=admin.id,
    )
    bus_receipt = FeeReceipt(
        id=uuid4(),
        institute_id=inst.id,
        receipt_no="RCPT-202612-00010",
        student_id=student.id,
        batch_id=batch.id,
        fee_head_id=bus_head.id,
        fee_month="2026-12",
        idempotency_key=None,
        amount_due=Decimal("700.00"),
        amount_paid=Decimal("350.00"),
        discount_amount=Decimal("0.00"),
        discount_reason=None,
        payment_mode="Cash",
        transaction_ref_no=None,
        payment_date=date(2026, 12, 10),
        status="Partial",
        remarks=None,
        pdf_storage_key=None,
        created_by=admin.id,
        updated_by=admin.id,
        created_at=now,
        updated_at=now,
    )
    annual_receipt = FeeReceipt(
        id=uuid4(),
        institute_id=inst.id,
        receipt_no="RCPT-202612-00011",
        student_id=student.id,
        batch_id=batch.id,
        fee_head_id=annual_head.id,
        fee_month="2026-12",
        idempotency_key="annual-2026-001",
        amount_due=Decimal("5000.00"),
        amount_paid=Decimal("5000.00"),
        discount_amount=Decimal("0.00"),
        discount_reason=None,
        payment_mode="UPI",
        transaction_ref_no="UPI-ANNUAL-01",
        payment_date=date(2026, 12, 10),
        status="Paid",
        remarks="Term-1 Full",
        pdf_storage_key=None,
        created_by=admin.id,
        updated_by=admin.id,
        created_at=now,
        updated_at=now,
    )

    state = {"receipt": bus_receipt, "head": bus_head}

    def execute_fn(stmt):
        sql = str(stmt)
        if "FROM users" in sql:
            return _FakeResult(value=admin)
        if "FROM institutes" in sql:
            return _FakeResult(value=inst)
        if "FROM fee_receipts" in sql and "JOIN students" in sql:
            return _FakeResult(value=(state["receipt"], student, batch))
        if "FROM fee_receipts" in sql:
            return _FakeResult(rows=[state["receipt"]])
        if "FROM fee_heads" in sql:
            return _FakeResult(value=state["head"])
        return _FakeResult()

    fake_session = FakeSession(execute_fn)
    _override_db(fake_session)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            resp_bus = await client.get(
                f"/api/v1/fees/receipts/{bus_receipt.id}/pdf",
                headers=_auth_headers(admin),
            )
            assert resp_bus.status_code == 200
            assert resp_bus.headers["content-type"] == "application/pdf"
            assert resp_bus.content.startswith(b"%PDF-")

            state["receipt"] = annual_receipt
            state["head"] = annual_head
            resp_annual = await client.get(
                f"/api/v1/fees/receipts/{annual_receipt.id}/pdf",
                headers=_auth_headers(admin),
            )
            assert resp_annual.status_code == 200
            assert resp_annual.headers["content-type"] == "application/pdf"
            assert resp_annual.content.startswith(b"%PDF-")
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_mode_aware_zero_monthly_fee_guard_for_batches_and_students() -> None:
    """School mode allows 0.00 monthly fee (201), while tuition mode rejects 0.00 with 422."""
    inst = _make_institute()  # starts as "school"
    admin = _make_user("admin", inst.id)
    now = datetime.now(timezone.utc)
    batch = Batch(
        id=uuid4(),
        institute_id=inst.id,
        batch_name="Class 1A",
        schedule_description="Morning",
        default_monthly_fee=Decimal("0.00"),
        is_active=True,
        created_by=admin.id,
        updated_by=admin.id,
        created_at=now,
        updated_at=now,
    )

    def execute_fn(stmt):
        sql = str(stmt)
        if "FROM users" in sql:
            return _FakeResult(value=admin)
        if "SELECT institutes.institute_type" in sql:
            return _FakeResult(value=inst.institute_type)
        if "FROM institutes" in sql:
            return _FakeResult(value=inst)
        if "FROM batches" in sql and "WHERE batches.id =" in sql:
            return _FakeResult(value=batch)
        if "FROM batches" in sql:
            return _FakeResult(value=None)
        if "FROM students" in sql:
            return _FakeResult(value=None)
        if "nextval('student_code_seq')" in sql:
            return _FakeResult(value=42)
        return _FakeResult()

    fake_session = FakeSession(execute_fn)
    _override_db(fake_session)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # 1. School mode accepts 0.00 for batch & student (201)
            school_batch_resp = await client.post(
                "/api/v1/batches",
                headers=_auth_headers(admin),
                json={
                    "batch_name": "Class 1A",
                    "schedule_description": "Morning",
                    "default_monthly_fee": 0,
                    "academic_year": "2026-27",
                },
            )
            assert school_batch_resp.status_code == 201
            assert school_batch_resp.json()["default_monthly_fee"] == 0.0

            school_stu_resp = await client.post(
                "/api/v1/students",
                headers=_auth_headers(admin),
                json={
                    "full_name": "Ananya Iyer",
                    "parent_name": "Karthik Iyer",
                    "parent_whatsapp": "9876543210",
                    "batch_id": str(batch.id),
                    "monthly_fee_amount": 0,
                    "billing_cycle_day": 1,
                    "enrollment_date": "2026-04-01",
                    "status": "Active",
                },
            )
            assert school_stu_resp.status_code == 201
            assert school_stu_resp.json()["monthly_fee_amount"] == 0.0
            from app.models.student_fee_history import StudentFeeHistory

            hist_rows = [o for o in fake_session.added if isinstance(o, StudentFeeHistory)]
            assert len(hist_rows) == 1
            assert hist_rows[0].monthly_fee_amount == Decimal("0.00")
            assert hist_rows[0].effective_to is None

            # 2. Tuition mode rejects 0.00 with 422 for batch & student
            inst.institute_type = "tuition"
            tuition_batch_resp = await client.post(
                "/api/v1/batches",
                headers=_auth_headers(admin),
                json={
                    "batch_name": "Physics Batch",
                    "schedule_description": "Evening",
                    "default_monthly_fee": 0,
                },
            )
            assert tuition_batch_resp.status_code == 422
            assert "Monthly fee must be greater than 0 in tuition mode" in tuition_batch_resp.text

            tuition_stu_resp = await client.post(
                "/api/v1/students",
                headers=_auth_headers(admin),
                json={
                    "full_name": "Vikram Singh",
                    "parent_name": "Rajesh Singh",
                    "parent_whatsapp": "9876543210",
                    "batch_id": str(batch.id),
                    "monthly_fee_amount": 0,
                    "billing_cycle_day": 1,
                    "enrollment_date": "2026-04-01",
                    "status": "Active",
                },
            )
            assert tuition_stu_resp.status_code == 422
            assert "Monthly fee must be greater than 0 in tuition mode" in tuition_stu_resp.text
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_student_integrity_error_does_not_mask_check_or_code_conflicts() -> None:
    """Non-duplicate IntegrityError / CHECK failures do not masquerade as 409 DUPLICATE_STUDENT."""
    from sqlalchemy.exc import IntegrityError

    inst = _make_institute()
    admin = _make_user("admin", inst.id)
    now = datetime.now(timezone.utc)
    batch = Batch(
        id=uuid4(),
        institute_id=inst.id,
        batch_name="Class 2A",
        schedule_description="Morning",
        default_monthly_fee=Decimal("500.00"),
        is_active=True,
        created_by=admin.id,
        updated_by=admin.id,
        created_at=now,
        updated_at=now,
    )

    class _FakePgError(Exception):
        def __init__(self, msg: str, constraint_name: str):
            super().__init__(msg)
            self.constraint_name = constraint_name

    state = {"constraint": "ck_students_monthly_fee_amount", "msg": "new row violates check constraint"}

    class _FlushFailingSession(FakeSession):
        async def flush(self) -> None:
            raise IntegrityError(
                "INSERT",
                {},
                _FakePgError(state["msg"], state["constraint"]),
            )

    def execute_fn(stmt):
        sql = str(stmt)
        if "FROM users" in sql:
            return _FakeResult(value=admin)
        if "FROM institutes" in sql:
            return _FakeResult(value=inst)
        if "FROM batches" in sql:
            return _FakeResult(value=batch)
        if "FROM students" in sql:
            return _FakeResult(value=None)
        if "nextval('student_code_seq')" in sql:
            return _FakeResult(value=101)
        return _FakeResult()

    _override_db(_FlushFailingSession(execute_fn))
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            payload = {
                "full_name": "Kiran Rao",
                "parent_name": "Mohan Rao",
                "parent_whatsapp": "9876543210",
                "batch_id": str(batch.id),
                "monthly_fee_amount": 500,
                "billing_cycle_day": 1,
                "enrollment_date": "2026-04-01",
                "status": "Active",
            }
            # 1. CHECK constraint failure -> 422 CONSTRAINT_VIOLATION (never 409 DUPLICATE_STUDENT)
            r_check = await client.post("/api/v1/students", headers=_auth_headers(admin), json=payload)
            assert r_check.status_code == 422
            assert r_check.json()["error_code"] == "CONSTRAINT_VIOLATION"

            # 2. student_code conflict -> 409 DUPLICATE_STUDENT_CODE
            state["constraint"] = "uq_students_student_code"
            state["msg"] = "duplicate key value violates unique constraint uq_students_student_code"
            r_code = await client.post("/api/v1/students", headers=_auth_headers(admin), json=payload)
            assert r_code.status_code == 409
            assert r_code.json()["error_code"] == "DUPLICATE_STUDENT_CODE"

            # 3. name+whatsapp conflict -> 409 DUPLICATE_STUDENT
            state["constraint"] = "uq_students_institute_name_whatsapp"
            state["msg"] = "duplicate key value violates unique constraint uq_students_institute_name_whatsapp"
            r_dup = await client.post("/api/v1/students", headers=_auth_headers(admin), json=payload)
            assert r_dup.status_code == 409
            assert r_dup.json()["error_code"] == "DUPLICATE_STUDENT"
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_bulk_fee_receipts_tuition_multi_month_and_mixed_school_mode() -> None:
    """Bulk fee payment succeeds atomically in both tuition multi-month and school mixed-head modes."""
    inst = _make_institute()
    inst.institute_type = "tuition"
    admin = _make_user("admin", inst.id)
    now = datetime.now(timezone.utc)
    batch = Batch(
        id=uuid4(),
        institute_id=inst.id,
        batch_name="JEE Batch",
        schedule_description="Morning",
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
        student_code="CP-2026-0050",
        full_name="Arjun Mehta",
        parent_name="Suresh Mehta",
        parent_whatsapp="9876543210",
        batch_id=batch.id,
        monthly_fee_amount=Decimal("1000.00"),
        enrollment_date=date(2026, 4, 1),
        status="Active",
        created_by=admin.id,
        updated_by=admin.id,
        created_at=now,
        updated_at=now,
    )
    tuition_head = FeeHead(
        id=uuid4(),
        institute_id=inst.id,
        head_name="Tuition Fee",
        default_amount=Decimal("1000.00"),
        is_monthly=True,
        is_system_default=True,
        is_active=True,
        created_by=admin.id,
        updated_by=admin.id,
    )
    bus_head = FeeHead(
        id=uuid4(),
        institute_id=inst.id,
        head_name="Bus-Fee",
        default_amount=Decimal("600.00"),
        is_monthly=True,
        is_system_default=False,
        is_active=True,
        created_by=admin.id,
        updated_by=admin.id,
    )
    annual_head = FeeHead(
        id=uuid4(),
        institute_id=inst.id,
        head_name="Annual Academic Fee",
        default_amount=Decimal("5000.00"),
        is_monthly=False,
        is_system_default=False,
        is_active=True,
        created_by=admin.id,
        updated_by=admin.id,
    )
    bus_override = StudentFeeOverride(
        id=uuid4(),
        institute_id=inst.id,
        student_id=student.id,
        fee_head_id=bus_head.id,
        is_enrolled=True,
        amount=Decimal("600.00"),
        effective_from=date(2026, 4, 1),
        created_by=admin.id,
        updated_by=admin.id,
        created_at=now,
        updated_at=now,
    )

    head_lookup = {
        tuition_head.id: tuition_head,
        bus_head.id: bus_head,
        annual_head.id: annual_head,
    }
    seq_counter = {"n": 200}

    def execute_fn(stmt):
        sql = str(stmt)
        if "FROM users" in sql:
            return _FakeResult(value=admin)
        if "FROM institutes" in sql:
            return _FakeResult(value=inst)
        if "FROM students" in sql:
            return _FakeResult(value=student)
        if "FROM batches" in sql:
            return _FakeResult(value=batch)
        if "FROM fee_heads" in sql:
            params = stmt.compile().params
            for val in params.values():
                if val in head_lookup:
                    return _FakeResult(value=head_lookup[val])
            return _FakeResult(value=tuition_head)
        if "FROM student_fee_overrides" in sql:
            return _FakeResult(value=bus_override)
        if "FROM student_fee_history" in sql:
            return _FakeResult(rows=[])
        if "FROM fee_receipts" in sql and "idempotency_key" in sql:
            return _FakeResult(value=None)
        if "FROM fee_receipts" in sql:
            return _FakeResult(rows=[])
        if "nextval('receipt_no_seq')" in sql:
            seq_counter["n"] += 1
            return _FakeResult(value=seq_counter["n"])
        return _FakeResult()

    fake_session = FakeSession(execute_fn)
    _override_db(fake_session)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # 1. Tuition mode multi-month bulk payment (including future month)
            r_tuition = await client.post(
                "/api/v1/fees/receipts/bulk",
                headers=_auth_headers(admin),
                json={
                    "student_id": str(student.id),
                    "payment_mode": "UPI",
                    "transaction_ref_no": "UPI-BULK-01",
                    "payment_date": "2026-12-10",
                    "idempotency_key": "bulk-tuition-001",
                    "items": [
                        {
                            "fee_head_id": str(tuition_head.id),
                            "fee_month": "2026-12",
                            "amount_paid": 1000,
                        },
                        {
                            "fee_head_id": str(tuition_head.id),
                            "fee_month": "2027-01",
                            "amount_paid": 1000,
                        },
                    ],
                },
            )
            assert r_tuition.status_code == 201
            b1 = r_tuition.json()
            assert b1["receipt_count"] == 2
            assert b1["total_paid"] == 2000.0
            assert [r["fee_month"] for r in b1["receipts"]] == ["2026-12", "2027-01"]
            assert b1["receipts"][0]["idempotency_key"] == "bulk-tuition-001:0"
            assert b1["receipts"][1]["idempotency_key"] == "bulk-tuition-001:1"

            # 2. School mode mixed bulk payment (Bus-Fee monthly + Annual Academic Fee non-monthly)
            inst.institute_type = "school"
            student.monthly_fee_amount = Decimal("0.00")
            r_school = await client.post(
                "/api/v1/fees/receipts/bulk",
                headers=_auth_headers(admin),
                json={
                    "student_id": str(student.id),
                    "payment_mode": "Cash",
                    "payment_date": "2026-12-10",
                    "idempotency_key": "bulk-school-002",
                    "items": [
                        {
                            "fee_head_id": str(bus_head.id),
                            "fee_month": "2026-12",
                            "amount_paid": 600,
                        },
                        {
                            "fee_head_id": str(annual_head.id),
                            "fee_month": "2026-12",
                            "amount_paid": 5000,
                        },
                    ],
                },
            )
            assert r_school.status_code == 201
            b2 = r_school.json()
            assert b2["receipt_count"] == 2
            assert b2["total_paid"] == 5600.0
            assert [r["head_name"] for r in b2["receipts"]] == [
                "Bus-Fee",
                "Annual Academic Fee",
            ]
            assert all(r["status"] == "Paid" for r in b2["receipts"])
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_bulk_fee_receipts_atomicity_rollback_and_teacher_rbac() -> None:
    """Bulk payment rolls back all items on failure (400/422) and enforces teacher RBAC (403)."""
    inst = _make_institute()
    admin = _make_user("admin", inst.id)
    teacher_no_fee = _make_user("teacher", inst.id, can_collect_fees=False)
    teacher_with_fee = _make_user("teacher", inst.id, can_collect_fees=True)
    now = datetime.now(timezone.utc)
    batch = Batch(
        id=uuid4(),
        institute_id=inst.id,
        batch_name="Class 9A",
        schedule_description=None,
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
        student_code="CP-2026-0060",
        full_name="Neha Joshi",
        parent_name="Prakash Joshi",
        parent_whatsapp="9876543210",
        batch_id=batch.id,
        monthly_fee_amount=Decimal("1000.00"),
        enrollment_date=date(2026, 4, 1),
        status="Active",
        created_by=admin.id,
        updated_by=admin.id,
        created_at=now,
        updated_at=now,
    )
    tuition_head = FeeHead(
        id=uuid4(),
        institute_id=inst.id,
        head_name="Tuition Fee",
        default_amount=Decimal("1000.00"),
        is_monthly=True,
        is_system_default=True,
        is_active=True,
        created_by=admin.id,
        updated_by=admin.id,
    )
    bus_head = FeeHead(
        id=uuid4(),
        institute_id=inst.id,
        head_name="Bus-Fee",
        default_amount=Decimal("600.00"),
        is_monthly=True,
        is_system_default=False,
        is_active=True,
        created_by=admin.id,
        updated_by=admin.id,
    )
    head_lookup = {tuition_head.id: tuition_head, bus_head.id: bus_head}
    state: dict[str, object] = {"actor": admin, "perm_allowed": True}

    def execute_fn(stmt):
        sql = str(stmt)
        if "FROM users" in sql:
            return _FakeResult(value=state["actor"])
        if "FROM institutes" in sql:
            return _FakeResult(value=inst)
        if "FROM students" in sql:
            return _FakeResult(value=student)
        if "FROM batches" in sql:
            return _FakeResult(value=batch)
        if "FROM fee_heads" in sql:
            params = stmt.compile().params
            for val in params.values():
                if val in head_lookup:
                    return _FakeResult(value=head_lookup[val])
            return _FakeResult(value=tuition_head)
        if "FROM teacher_class_assignments" in sql:
            return _FakeResult(value=uuid4())
        if "FROM teacher_fee_head_permissions" in sql:
            return _FakeResult(value=uuid4() if state["perm_allowed"] else None)
        if "FROM student_fee_history" in sql:
            return _FakeResult(rows=[])
        if "FROM fee_receipts" in sql and "idempotency_key" in sql:
            return _FakeResult(value=None)
        if "FROM fee_receipts" in sql:
            return _FakeResult(rows=[])
        if "nextval('receipt_no_seq')" in sql:
            return _FakeResult(value=301)
        return _FakeResult()

    fake_session = FakeSession(execute_fn)
    _override_db(fake_session)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # 1. Item 2 overpays -> entire transaction rolls back
            r_fail = await client.post(
                "/api/v1/fees/receipts/bulk",
                headers=_auth_headers(admin),
                json={
                    "student_id": str(student.id),
                    "payment_mode": "Cash",
                    "payment_date": "2026-12-10",
                    "idempotency_key": "bulk-rollback-001",
                    "items": [
                        {
                            "fee_head_id": str(tuition_head.id),
                            "fee_month": "2026-11",
                            "amount_paid": 1000,
                        },
                        {
                            "fee_head_id": str(tuition_head.id),
                            "fee_month": "2026-12",
                            "amount_paid": 1500,  # exceeds 1000.00 due
                        },
                    ],
                },
            )
            assert r_fail.status_code == 400
            assert fake_session.rolled_back is True

            # 2. Teacher without can_collect_fees -> 403
            state["actor"] = teacher_no_fee
            r_no_fee = await client.post(
                "/api/v1/fees/receipts/bulk",
                headers=_auth_headers(teacher_no_fee),
                json={
                    "student_id": str(student.id),
                    "payment_mode": "Cash",
                    "payment_date": "2026-12-10",
                    "idempotency_key": "bulk-teacher-001",
                    "items": [
                        {
                            "fee_head_id": str(tuition_head.id),
                            "fee_month": "2026-12",
                            "amount_paid": 1000,
                        },
                    ],
                },
            )
            assert r_no_fee.status_code == 403

            # 3. Teacher with can_collect_fees=True but missing permission for Bus-Fee -> 403
            state["actor"] = teacher_with_fee
            state["perm_allowed"] = False
            r_no_perm = await client.post(
                "/api/v1/fees/receipts/bulk",
                headers=_auth_headers(teacher_with_fee),
                json={
                    "student_id": str(student.id),
                    "payment_mode": "Cash",
                    "payment_date": "2026-12-10",
                    "idempotency_key": "bulk-teacher-002",
                    "items": [
                        {
                            "fee_head_id": str(bus_head.id),
                            "fee_month": "2026-12",
                            "amount_paid": 600,
                        },
                    ],
                },
            )
            assert r_no_perm.status_code == 403
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_consolidated_bulk_receipt_pdf_success_and_guards() -> None:
    """POST /api/v1/fees/receipts/bulk-pdf returns 200 PDF and enforces 400/404/403 guards."""
    inst = _make_institute()
    admin = _make_user("admin", inst.id)
    teacher_no_fee = _make_user("teacher", inst.id, can_collect_fees=False)
    teacher_with_fee = _make_user("teacher", inst.id, can_collect_fees=True)
    now = datetime.now(timezone.utc)
    batch = Batch(
        id=uuid4(),
        institute_id=inst.id,
        batch_name="Class 10A",
        schedule_description=None,
        default_monthly_fee=Decimal("1000.00"),
        is_active=True,
        created_by=admin.id,
        updated_by=admin.id,
        created_at=now,
        updated_at=now,
    )
    stu1 = Student(
        id=uuid4(),
        institute_id=inst.id,
        student_code="CP-2026-0070",
        full_name="Riya Sen",
        parent_name="Alok Sen",
        parent_whatsapp="9876543210",
        batch_id=batch.id,
        monthly_fee_amount=Decimal("1000.00"),
        enrollment_date=date(2026, 4, 1),
        status="Active",
        created_by=admin.id,
        updated_by=admin.id,
        created_at=now,
        updated_at=now,
    )
    stu2_id = uuid4()
    bus_head = FeeHead(
        id=uuid4(),
        institute_id=inst.id,
        head_name="Bus-Fee",
        default_amount=Decimal("600.00"),
        is_monthly=True,
        is_system_default=False,
        is_active=True,
        created_by=admin.id,
        updated_by=admin.id,
    )
    annual_head = FeeHead(
        id=uuid4(),
        institute_id=inst.id,
        head_name="Annual Academic Fee",
        default_amount=Decimal("5000.00"),
        is_monthly=False,
        is_system_default=False,
        is_active=True,
        created_by=admin.id,
        updated_by=admin.id,
    )
    r1 = FeeReceipt(
        id=uuid4(),
        institute_id=inst.id,
        receipt_no="RCPT-202612-00501",
        student_id=stu1.id,
        batch_id=batch.id,
        fee_head_id=bus_head.id,
        fee_month="2026-12",
        idempotency_key="cons-01:0",
        amount_due=Decimal("600.00"),
        amount_paid=Decimal("600.00"),
        discount_amount=Decimal("0.00"),
        discount_reason=None,
        payment_mode="UPI",
        transaction_ref_no="UPI-CONS-1",
        payment_date=date(2026, 12, 12),
        status="Paid",
        remarks=None,
        pdf_storage_key=None,
        created_by=admin.id,
        updated_by=admin.id,
        created_at=now,
        updated_at=now,
    )
    r2 = FeeReceipt(
        id=uuid4(),
        institute_id=inst.id,
        receipt_no="RCPT-202612-00502",
        student_id=stu1.id,
        batch_id=batch.id,
        fee_head_id=annual_head.id,
        fee_month="2026-12",
        idempotency_key="cons-01:1",
        amount_due=Decimal("5000.00"),
        amount_paid=Decimal("5000.00"),
        discount_amount=Decimal("0.00"),
        discount_reason=None,
        payment_mode="UPI",
        transaction_ref_no="UPI-CONS-1",
        payment_date=date(2026, 12, 12),
        status="Paid",
        remarks=None,
        pdf_storage_key=None,
        created_by=admin.id,
        updated_by=admin.id,
        created_at=now,
        updated_at=now,
    )
    r_other_stu = FeeReceipt(
        id=uuid4(),
        institute_id=inst.id,
        receipt_no="RCPT-202612-00503",
        student_id=stu2_id,
        batch_id=batch.id,
        fee_head_id=bus_head.id,
        fee_month="2026-12",
        idempotency_key="cons-02:0",
        amount_due=Decimal("600.00"),
        amount_paid=Decimal("600.00"),
        discount_amount=Decimal("0.00"),
        discount_reason=None,
        payment_mode="Cash",
        transaction_ref_no=None,
        payment_date=date(2026, 12, 12),
        status="Paid",
        remarks=None,
        pdf_storage_key=None,
        created_by=admin.id,
        updated_by=admin.id,
        created_at=now,
        updated_at=now,
    )

    state: dict[str, object] = {"actor": admin, "receipts": [r1, r2]}

    def execute_fn(stmt):
        sql = str(stmt)
        if "FROM users" in sql:
            if "users.id IN" in sql:
                return _FakeResult(rows=[admin])
            return _FakeResult(value=state["actor"])
        if "FROM institutes" in sql:
            return _FakeResult(value=inst)
        if "FROM fee_receipts" in sql:
            return _FakeResult(rows=state["receipts"])
        if "FROM students" in sql:
            return _FakeResult(value=stu1)
        if "FROM batches" in sql:
            return _FakeResult(value=batch)
        if "FROM fee_heads" in sql:
            return _FakeResult(rows=[bus_head, annual_head])
        return _FakeResult()

    _override_db(FakeSession(execute_fn))
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # 1. Success (200 application/pdf + %PDF-)
            ok = await client.post(
                "/api/v1/fees/receipts/bulk-pdf",
                headers=_auth_headers(admin),
                json={"receipt_ids": [str(r1.id), str(r2.id)]},
            )
            assert ok.status_code == 200
            assert ok.headers["content-type"] == "application/pdf"
            assert "consolidated_receipt_CP-2026-0070.pdf" in ok.headers.get(
                "content-disposition", ""
            )
            assert ok.content.startswith(b"%PDF-")

            # 2. Cross-student -> 400
            state["receipts"] = [r1, r_other_stu]
            bad_stu = await client.post(
                "/api/v1/fees/receipts/bulk-pdf",
                headers=_auth_headers(admin),
                json={"receipt_ids": [str(r1.id), str(r_other_stu.id)]},
            )
            assert bad_stu.status_code == 400

            # 3. Missing / cross-tenant -> 404 (only 1 returned for 2 requested)
            state["receipts"] = [r1]
            missing = await client.post(
                "/api/v1/fees/receipts/bulk-pdf",
                headers=_auth_headers(admin),
                json={"receipt_ids": [str(r1.id), str(uuid4())]},
            )
            assert missing.status_code == 404

            # 4. Teacher without can_collect_fees -> 403
            state["actor"] = teacher_no_fee
            state["receipts"] = [r1, r2]
            t_no_fee = await client.post(
                "/api/v1/fees/receipts/bulk-pdf",
                headers=_auth_headers(teacher_no_fee),
                json={"receipt_ids": [str(r1.id), str(r2.id)]},
            )
            assert t_no_fee.status_code == 403

            # 5. Teacher with can_collect_fees=True but created_by != teacher.id -> 403
            state["actor"] = teacher_with_fee
            t_not_owner = await client.post(
                "/api/v1/fees/receipts/bulk-pdf",
                headers=_auth_headers(teacher_with_fee),
                json={"receipt_ids": [str(r1.id), str(r2.id)]},
            )
            assert t_not_owner.status_code == 403
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_annual_fee_june_may_session_installments_overpay_void_and_reset() -> None:
    """Annual non-monthly fee tracks June-May session installments, overpay 422, void restore, and June reset."""
    inst = _make_institute()
    admin = _make_user("admin", inst.id)
    now = datetime.now(timezone.utc)
    batch = Batch(
        id=uuid4(),
        institute_id=inst.id,
        batch_name="Class 11A",
        schedule_description=None,
        default_monthly_fee=Decimal("0.00"),
        is_active=True,
        created_by=admin.id,
        updated_by=admin.id,
        created_at=now,
        updated_at=now,
    )
    student = Student(
        id=uuid4(),
        institute_id=inst.id,
        student_code="CP-2026-0080",
        full_name="Siddharth Nair",
        parent_name="Vikram Nair",
        parent_whatsapp="9876543210",
        batch_id=batch.id,
        monthly_fee_amount=Decimal("0.00"),
        billing_cycle_day=1,
        enrollment_date=date(2026, 6, 1),
        status="Active",
        created_by=admin.id,
        updated_by=admin.id,
        created_at=now,
        updated_at=now,
    )
    annual_head = FeeHead(
        id=uuid4(),
        institute_id=inst.id,
        head_name="Annual Academic Fee",
        default_amount=Decimal("100000.00"),
        is_monthly=False,
        is_system_default=False,
        is_active=True,
        created_by=admin.id,
        updated_by=admin.id,
    )

    state: dict[str, object] = {"receipts": [], "seq": 700}

    def execute_fn(stmt):
        sql = str(stmt)
        if "FROM users" in sql:
            return _FakeResult(value=admin)
        if "FROM institutes" in sql:
            return _FakeResult(value=inst)
        if "FROM fee_heads" in sql:
            return _FakeResult(value=annual_head, rows=[annual_head])
        if "FROM batches" in sql:
            return _FakeResult(value=batch)
        if "FROM students" in sql:
            return _FakeResult(value=student, rows=[(student, batch.batch_name)])
        if "FROM student_fee_overrides" in sql:
            return _FakeResult(rows=[])
        if "FROM non_billing_months" in sql:
            return _FakeResult(rows=[])
        if "FROM fee_receipts" in sql:
            if "fee_receipts.idempotency_key =" in sql:
                return _FakeResult(value=None)
            if "WHERE fee_receipts.id =" in sql and "SELECT fee_receipts.student_id" in sql:
                rcpts = cast(list[FeeReceipt], state["receipts"])
                return _FakeResult(value=rcpts[0].student_id if rcpts else None)
            if "WHERE fee_receipts.id =" in sql:
                rcpts = cast(list[FeeReceipt], state["receipts"])
                return _FakeResult(value=rcpts[0] if rcpts else None)
            # Filter session receipts by fee_month bounds when queried
            rcpts = [r for r in cast(list[FeeReceipt], state["receipts"]) if r.status != "Voided"]
            params = stmt.compile().params
            bound_months = [
                v for v in params.values() if isinstance(v, str) and len(v) == 7 and "-" in v
            ]
            if len(bound_months) >= 2:
                lo, hi = min(bound_months), max(bound_months)
                rcpts = [r for r in rcpts if lo <= r.fee_month <= hi]
            return _FakeResult(rows=rcpts)
        if "nextval('receipt_no_seq')" in sql:
            state["seq"] = cast(int, state["seq"]) + 1
            return _FakeResult(value=state["seq"])
        return _FakeResult()

    fake_session = FakeSession(execute_fn)
    _override_db(fake_session)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # 1. Pay 50,000 in 2026-12 -> Partial with 50,000 remaining
            r_pay1 = await client.post(
                "/api/v1/fees/receipts/bulk",
                headers=_auth_headers(admin),
                json={
                    "student_id": str(student.id),
                    "payment_mode": "UPI",
                    "transaction_ref_no": "UPI-ANN-1",
                    "payment_date": "2026-12-10",
                    "idempotency_key": "ann-bulk-01",
                    "items": [
                        {
                            "fee_head_id": str(annual_head.id),
                            "fee_month": "2026-12",
                            "amount_paid": 50000,
                        }
                    ],
                },
            )
            assert r_pay1.status_code == 201
            rcpt1_data = r_pay1.json()["receipts"][0]
            assert rcpt1_data["amount_due"] == 100000.0
            assert rcpt1_data["amount_paid"] == 50000.0
            assert rcpt1_data["balance_remaining"] == 50000.0
            assert rcpt1_data["status"] == "Partial"

            r1_obj = FeeReceipt(
                id=uuid4(),
                institute_id=inst.id,
                receipt_no=rcpt1_data["receipt_no"],
                student_id=student.id,
                batch_id=batch.id,
                fee_head_id=annual_head.id,
                fee_month="2026-12",
                idempotency_key="ann-bulk-01:0",
                amount_due=Decimal("100000.00"),
                amount_paid=Decimal("50000.00"),
                discount_amount=Decimal("0.00"),
                discount_reason=None,
                payment_mode="UPI",
                transaction_ref_no="UPI-ANN-1",
                payment_date=date(2026, 12, 10),
                status="Partial",
                remarks=None,
                pdf_storage_key=None,
                created_by=admin.id,
                updated_by=admin.id,
                created_at=now,
                updated_at=now,
            )
            state["receipts"] = [r1_obj]

            # 2. Ledger in 2027-02 and 2027-05 still shows 50,000 remaining
            for m in ("2027-02", "2027-05"):
                led = await client.get(
                    f"/api/v1/fees/ledger?fee_month={m}&fee_head_id={annual_head.id}",
                    headers=_auth_headers(admin),
                )
                assert led.status_code == 200
                item = led.json()["items"][0]
                assert item["amount_due"] == 100000.0
                assert item["total_paid"] == 50000.0
                assert item["balance_remaining"] == 50000.0
                assert item["ledger_status"] == "Partial"

            # 3. Next session 2027-06 with no override and 0 receipts -> excluded from ledger (0.00)
            led_next = await client.get(
                f"/api/v1/fees/ledger?fee_month=2027-06&fee_head_id={annual_head.id}",
                headers=_auth_headers(admin),
            )
            assert led_next.status_code == 200
            assert led_next.json()["items"] == []

            # 4. Overpaying 60,000 when 50,000 remains -> 400 OVERPAYMENT_EXCEEDS_BALANCE
            r_over = await client.post(
                "/api/v1/fees/receipts",
                headers=_auth_headers(admin),
                json={
                    "student_id": str(student.id),
                    "fee_head_id": str(annual_head.id),
                    "fee_month": "2026-12",
                    "idempotency_key": "ann-over-01",
                    "amount_paid": 60000,
                    "payment_mode": "Cash",
                    "payment_date": "2026-12-15",
                },
            )
            assert r_over.status_code == 400
            assert "50,000.00" in r_over.text

            # 5. Paying remaining 50,000 -> Paid (0.00 remaining)
            r_pay2 = await client.post(
                "/api/v1/fees/receipts",
                headers=_auth_headers(admin),
                json={
                    "student_id": str(student.id),
                    "fee_head_id": str(annual_head.id),
                    "fee_month": "2026-12",
                    "idempotency_key": "ann-pay2-01",
                    "amount_paid": 50000,
                    "payment_mode": "Cash",
                    "payment_date": "2026-12-15",
                },
            )
            assert r_pay2.status_code == 201
            assert r_pay2.json()["status"] == "Paid"
            assert r_pay2.json()["balance_remaining"] == 0.0

            # 6. Voiding r1_obj leaves all-voided session -> 0.00 on ledger (excluded)
            r_void = await client.post(
                f"/api/v1/fees/receipts/{r1_obj.id}/void",
                headers=_auth_headers(admin),
                json={"void_reason": "Bounced UPI"},
            )
            assert r_void.status_code == 200
            assert r_void.json()["status"] == "Voided"
            led_after_void = await client.get(
                f"/api/v1/fees/ledger?fee_month=2027-02&fee_head_id={annual_head.id}",
                headers=_auth_headers(admin),
            )
            assert led_after_void.status_code == 200
            assert led_after_void.json()["items"] == []
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_non_monthly_student_fee_overrides_custom_and_exempt() -> None:
    """Custom override (80,000) and exempt (is_enrolled=False) work for non-monthly heads; Tuition rejects 400."""
    inst = _make_institute()
    admin = _make_user("admin", inst.id)
    now = datetime.now(timezone.utc)
    batch = Batch(
        id=uuid4(),
        institute_id=inst.id,
        batch_name="Class 12A",
        schedule_description=None,
        default_monthly_fee=Decimal("0.00"),
        is_active=True,
        created_by=admin.id,
        updated_by=admin.id,
        created_at=now,
        updated_at=now,
    )
    stu_custom = Student(
        id=uuid4(),
        institute_id=inst.id,
        student_code="CP-2026-0090",
        full_name="Tara Verma",
        parent_name="Anil Verma",
        parent_whatsapp="9876543210",
        batch_id=batch.id,
        monthly_fee_amount=Decimal("0.00"),
        billing_cycle_day=1,
        enrollment_date=date(2026, 6, 1),
        status="Active",
        created_by=admin.id,
        updated_by=admin.id,
        created_at=now,
        updated_at=now,
    )
    stu_exempt = Student(
        id=uuid4(),
        institute_id=inst.id,
        student_code="CP-2026-0091",
        full_name="Rohan Verma",
        parent_name="Anil Verma",
        parent_whatsapp="9876543211",
        batch_id=batch.id,
        monthly_fee_amount=Decimal("0.00"),
        billing_cycle_day=1,
        enrollment_date=date(2026, 6, 1),
        status="Active",
        created_by=admin.id,
        updated_by=admin.id,
        created_at=now,
        updated_at=now,
    )
    tuition_head = FeeHead(
        id=uuid4(),
        institute_id=inst.id,
        head_name="Tuition Fee",
        default_amount=Decimal("1000.00"),
        is_monthly=True,
        is_system_default=True,
        is_active=True,
        created_by=admin.id,
        updated_by=admin.id,
    )
    annual_head = FeeHead(
        id=uuid4(),
        institute_id=inst.id,
        head_name="Annual Academic Fee",
        default_amount=Decimal("100000.00"),
        is_monthly=False,
        is_system_default=False,
        is_active=True,
        created_by=admin.id,
        updated_by=admin.id,
    )
    ov_custom = StudentFeeOverride(
        id=uuid4(),
        institute_id=inst.id,
        student_id=stu_custom.id,
        fee_head_id=annual_head.id,
        is_enrolled=True,
        amount=Decimal("80000.00"),
        effective_from=date(2026, 6, 1),
        created_by=admin.id,
        updated_by=admin.id,
        created_at=now,
        updated_at=now,
    )
    ov_exempt = StudentFeeOverride(
        id=uuid4(),
        institute_id=inst.id,
        student_id=stu_exempt.id,
        fee_head_id=annual_head.id,
        is_enrolled=False,
        amount=Decimal("100000.00"),
        effective_from=date(2026, 6, 1),
        created_by=admin.id,
        updated_by=admin.id,
        created_at=now,
        updated_at=now,
    )
    state: dict[str, object] = {"fh": annual_head, "stu": stu_custom, "existing_ov": None}

    def execute_fn(stmt):
        sql = str(stmt)
        if "FROM users" in sql:
            return _FakeResult(value=admin)
        if "FROM institutes" in sql:
            return _FakeResult(value=inst)
        if "FROM fee_heads" in sql:
            return _FakeResult(value=state["fh"])
        if "FROM batches" in sql:
            return _FakeResult(value=batch)
        if "FROM students" in sql:
            return _FakeResult(
                value=state["stu"],
                rows=[(stu_custom, batch.batch_name), (stu_exempt, batch.batch_name)],
            )
        if "FROM student_fee_overrides" in sql:
            if "student_fee_overrides.effective_from =" in sql:
                return _FakeResult(value=state["existing_ov"])
            return _FakeResult(rows=[ov_custom, ov_exempt])
        if "FROM fee_receipts" in sql:
            return _FakeResult(rows=[])
        return _FakeResult()

    _override_db(FakeSession(execute_fn))
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # 1. Create custom 80,000 override for non-monthly Annual Fee -> 201
            r_ov1 = await client.post(
                "/api/v1/student-fee-overrides",
                headers=_auth_headers(admin),
                json={
                    "student_id": str(stu_custom.id),
                    "fee_head_id": str(annual_head.id),
                    "is_enrolled": True,
                    "amount": 80000,
                    "effective_from": "2026-12-01",
                },
            )
            assert r_ov1.status_code == 201
            assert r_ov1.json()["amount"] == 80000.0

            # 2. Create exempt (is_enrolled=False) override -> 201
            state["stu"] = stu_exempt
            r_ov2 = await client.post(
                "/api/v1/student-fee-overrides",
                headers=_auth_headers(admin),
                json={
                    "student_id": str(stu_exempt.id),
                    "fee_head_id": str(annual_head.id),
                    "is_enrolled": False,
                    "effective_from": "2026-12-01",
                },
            )
            assert r_ov2.status_code == 201
            assert r_ov2.json()["is_enrolled"] is False

            # 3. System Tuition Fee head still rejects override with 422
            state["fh"] = tuition_head
            r_tuition = await client.post(
                "/api/v1/student-fee-overrides",
                headers=_auth_headers(admin),
                json={
                    "student_id": str(stu_custom.id),
                    "fee_head_id": str(tuition_head.id),
                    "is_enrolled": True,
                    "amount": 1500,
                    "effective_from": "2026-12-01",
                },
            )
            assert r_tuition.status_code == 422

            # 4. Ledger shows custom 80,000 for stu_custom and excludes exempt stu_exempt
            state["fh"] = annual_head
            led = await client.get(
                f"/api/v1/fees/ledger?fee_month=2026-12&fee_head_id={annual_head.id}",
                headers=_auth_headers(admin),
            )
            assert led.status_code == 200
            items = led.json()["items"]
            assert len(items) == 1
            assert items[0]["student_id"] == str(stu_custom.id)
            assert items[0]["amount_due"] == 80000.0
    finally:
        app.dependency_overrides.clear()

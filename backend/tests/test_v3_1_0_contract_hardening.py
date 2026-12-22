"""ClassPulse v3.1.0 mandatory contract hardening & regression tests."""

from collections.abc import AsyncGenerator
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import jwt
import pytest
from httpx import ASGITransport, AsyncClient

from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import create_access_token, hash_password
from app.core.utils import today_ist
from app.main import app
from app.models.audit_log import AuditLog
from app.models.batch import Batch
from app.models.fee_head import FeeHead
from app.models.fee_receipt import FeeReceipt
from app.models.institute import Institute
from app.models.student import Student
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
        self.executed: list[object] = []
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
        self.executed.append(stmt)
        if self._execute_fn is None:
            return _FakeResult()
        return self._execute_fn(stmt)


def _override_db(session: FakeSession) -> None:
    async def _gen() -> AsyncGenerator[FakeSession, None]:
        yield session

    app.dependency_overrides[get_db] = _gen


def _make_institute(*, plan_status: str = "Active", trial_ends_at=None, institute_type: str = "school") -> Institute:
    now = datetime.now(timezone.utc)
    return Institute(
        id=uuid4(),
        institute_name="Hardening Academy",
        address="Bengaluru",
        phone="9876543210",
        upi_id="harden@upi",
        plan_status=plan_status,
        trial_ends_at=trial_ends_at,
        is_active=True,
        institute_type=institute_type,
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
    return User(
        id=uid,
        institute_id=None if role == "super_admin" else (institute_id or uuid4()),
        full_name=f"User {role}",
        email=f"{role}.{uid.hex[:6]}@classpulse.local",
        password_hash=hash_password("StrongPass@123"),
        role=role,
        allow_multiple_classes=allow_multiple_classes,
        can_collect_fees=can_collect_fees,
        is_active=True,
        token_version=1,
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
async def test_teacher_batches_omits_fee_and_ledger_hides_other_collectors() -> None:
    """API-008 omits default_monthly_fee for teacher; API-019 hides other collectors' receipts & 404s unassigned batch."""
    inst = _make_institute()
    teacher = _make_user("teacher", inst.id, can_collect_fees=True)
    other_admin = _make_user("admin", inst.id)
    now = datetime.now(timezone.utc)
    batch = Batch(
        id=uuid4(),
        institute_id=inst.id,
        batch_name="Class 8A",
        schedule_description="Morning",
        academic_year="2026-27",
        default_monthly_fee=Decimal("1500.00"),
        is_active=True,
        created_by=other_admin.id,
        updated_by=other_admin.id,
        created_at=now,
        updated_at=now,
    )
    stu = Student(
        id=uuid4(),
        institute_id=inst.id,
        student_code="CP-2026-0100",
        full_name="Asha Rao",
        parent_name="Mohan Rao",
        parent_whatsapp="9876543210",
        batch_id=batch.id,
        monthly_fee_amount=Decimal("1500.00"),
        billing_cycle_day=1,
        enrollment_date=date(2026, 6, 1),
        status="Active",
        created_by=other_admin.id,
        updated_by=other_admin.id,
        created_at=now,
        updated_at=now,
    )
    tuition_head = FeeHead(
        id=uuid4(),
        institute_id=inst.id,
        head_name="Tuition Fee",
        default_amount=Decimal("1500.00"),
        is_monthly=True,
        is_system_default=True,
        is_active=True,
        created_by=other_admin.id,
        updated_by=other_admin.id,
    )
    r_mine = FeeReceipt(
        id=uuid4(),
        institute_id=inst.id,
        receipt_no="RCPT-202612-00001",
        student_id=stu.id,
        batch_id=batch.id,
        fee_head_id=tuition_head.id,
        fee_month="2026-12",
        amount_due=Decimal("1500.00"),
        amount_paid=Decimal("500.00"),
        discount_amount=Decimal("0.00"),
        payment_mode="Cash",
        payment_date=date(2026, 12, 1),
        status="Partial",
        created_by=teacher.id,
        updated_by=teacher.id,
        created_at=now,
        updated_at=now,
    )
    r_other = FeeReceipt(
        id=uuid4(),
        institute_id=inst.id,
        receipt_no="RCPT-202612-00002",
        student_id=stu.id,
        batch_id=batch.id,
        fee_head_id=tuition_head.id,
        fee_month="2026-12",
        amount_due=Decimal("1500.00"),
        amount_paid=Decimal("500.00"),
        discount_amount=Decimal("0.00"),
        payment_mode="UPI",
        payment_date=date(2026, 12, 2),
        status="Partial",
        created_by=other_admin.id,
        updated_by=other_admin.id,
        created_at=now,
        updated_at=now,
    )

    def execute_fn(stmt):
        sql = str(stmt)
        if "FROM users" in sql:
            return _FakeResult(value=teacher)
        if "FROM institutes" in sql:
            return _FakeResult(value=inst)
        if "FROM batches" in sql:
            return _FakeResult(rows=[(batch, 1)])
        if "FROM fee_heads" in sql:
            return _FakeResult(value=tuition_head)
        if "FROM teacher_fee_head_permissions" in sql:
            return _FakeResult(rows=[tuition_head.id])
        if "FROM teacher_class_assignments" in sql:
            return _FakeResult(rows=[batch.id])
        if "FROM students" in sql:
            return _FakeResult(rows=[(stu, batch.batch_name, "2026-27")])
        if "FROM fee_receipts" in sql:
            return _FakeResult(rows=[r_mine, r_other])
        return _FakeResult()

    _override_db(FakeSession(execute_fn))
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            r_batches = await client.get("/api/v1/batches", headers=_auth_headers(teacher))
            assert r_batches.status_code == 200
            b_item = r_batches.json()["items"][0]
            assert "default_monthly_fee" not in b_item
            assert b_item["academic_year"] == "2026-27"

            r_ledger = await client.get(
                "/api/v1/fees/ledger?fee_month=2026-12",
                headers=_auth_headers(teacher),
            )
            assert r_ledger.status_code == 200
            l_item = r_ledger.json()["items"][0]
            assert [rc["receipt_no"] for rc in l_item["receipts"]] == ["RCPT-202612-00001"]

            r_unassigned = await client.get(
                f"/api/v1/fees/ledger?fee_month=2026-12&batch_id={uuid4()}",
                headers=_auth_headers(teacher),
            )
            assert r_unassigned.status_code == 404
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_tenant_lockout_all_four_roles_trial_expired_and_suspended() -> None:
    """All 4 tenant roles (admin, operator, viewer, teacher) get 403 on TRIAL_EXPIRED and INSTITUTE_SUSPENDED."""
    for err_code, plan_status, trial_end in (
        ("INSTITUTE_SUSPENDED", "Suspended", None),
        ("TRIAL_EXPIRED", "Trial", datetime(2020, 1, 1, tzinfo=timezone.utc)),
    ):
        inst = _make_institute(plan_status=plan_status, trial_ends_at=trial_end)
        for role in ("admin", "operator", "viewer", "teacher"):
            user = _make_user(role, inst.id)

            def exec_fn(stmt, _u=user, _i=inst):
                sql = str(stmt)
                if "FROM users" in sql:
                    return _FakeResult(value=_u)
                if "FROM institutes" in sql:
                    return _FakeResult(value=_i)
                return _FakeResult()

            _override_db(FakeSession(exec_fn))
            try:
                async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                    resp = await client.get("/api/v1/auth/me", headers=_auth_headers(user))
                assert resp.status_code == 403
                assert resp.json()["error_code"] == err_code
            finally:
                app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_annual_head_paid_in_full_stays_zero_when_default_raised_and_all_voided_fallback() -> None:
    """3-tier annual resolution: paid session stays 0.00 after default_amount raise; all-voided falls back to 0.00 on ledger."""
    inst = _make_institute()
    admin = _make_user("admin", inst.id)
    now = datetime.now(timezone.utc)
    batch = Batch(
        id=uuid4(),
        institute_id=inst.id,
        batch_name="Class 9",
        default_monthly_fee=Decimal("0.00"),
        is_active=True,
        created_by=admin.id,
        updated_by=admin.id,
        created_at=now,
        updated_at=now,
    )
    stu = Student(
        id=uuid4(),
        institute_id=inst.id,
        student_code="CP-2026-0110",
        full_name="Dev Patel",
        parent_name="Kiran Patel",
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
    # Raised default_amount to 1,20,000 AFTER student already paid 1,00,000 in full
    annual_head = FeeHead(
        id=uuid4(),
        institute_id=inst.id,
        head_name="Annual Fee",
        default_amount=Decimal("120000.00"),
        is_monthly=False,
        is_system_default=False,
        is_active=True,
        created_by=admin.id,
        updated_by=admin.id,
    )
    paid_rcpt = FeeReceipt(
        id=uuid4(),
        institute_id=inst.id,
        receipt_no="RCPT-202607-00010",
        student_id=stu.id,
        batch_id=batch.id,
        fee_head_id=annual_head.id,
        fee_month="2026-07",
        amount_due=Decimal("100000.00"),
        amount_paid=Decimal("100000.00"),
        discount_amount=Decimal("0.00"),
        payment_mode="UPI",
        payment_date=date(2026, 7, 10),
        status="Paid",
        created_by=admin.id,
        updated_by=admin.id,
        created_at=now,
        updated_at=now,
    )
    state: dict[str, list[FeeReceipt]] = {"receipts": [paid_rcpt]}

    def execute_fn(stmt):
        sql = str(stmt)
        if "FROM users" in sql:
            return _FakeResult(value=admin)
        if "FROM institutes" in sql:
            return _FakeResult(value=inst)
        if "FROM fee_heads" in sql:
            return _FakeResult(value=annual_head, rows=[annual_head])
        if "FROM batches" in sql:
            return _FakeResult(value=batch, rows=[batch])
        if "FROM students" in sql:
            return _FakeResult(value=stu, rows=[(stu, batch.batch_name)])
        if "FROM fee_receipts" in sql:
            if "fee_receipts.idempotency_key =" in sql:
                return _FakeResult(value=None)
            return _FakeResult(rows=[r for r in state["receipts"] if r.status != "Voided"])
        if "nextval('receipt_no_seq')" in sql:
            return _FakeResult(value=888)
        return _FakeResult()

    _override_db(FakeSession(execute_fn))
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # 1. Ledger stays Paid with 0.00 remaining (snapshotted 1,00,000, not 1,20,000)
            led = await client.get(
                f"/api/v1/fees/ledger?fee_month=2026-12&fee_head_id={annual_head.id}",
                headers=_auth_headers(admin),
            )
            assert led.status_code == 200
            assert led.json()["items"][0]["amount_due"] == 100000.0
            assert led.json()["items"][0]["balance_remaining"] == 0.0

            # 2. Reminder link rejects with 400 NO_BALANCE_DUE
            rem = await client.get(
                f"/api/v1/fees/reminder-link?student_id={stu.id}&fee_month=2026-12&fee_head_id={annual_head.id}",
                headers=_auth_headers(admin),
            )
            assert rem.status_code == 400

            # 3. Dashboard all_time_pending_amount stays 0.0
            dash = await client.get(
                "/api/v1/dashboard/summary?fee_month=2026-12",
                headers=_auth_headers(admin),
            )
            assert dash.status_code == 200
            assert dash.json()["all_time_pending_amount"] == 0.0

            # 4. All-voided session -> ledger excludes (0.00), but new receipt creation uses live 1,20,000
            state["receipts"] = []
            led_void = await client.get(
                f"/api/v1/fees/ledger?fee_month=2026-12&fee_head_id={annual_head.id}",
                headers=_auth_headers(admin),
            )
            assert led_void.status_code == 200
            assert led_void.json()["items"] == []

            new_rcpt = await client.post(
                "/api/v1/fees/receipts",
                headers=_auth_headers(admin),
                json={
                    "student_id": str(stu.id),
                    "fee_head_id": str(annual_head.id),
                    "fee_month": "2026-12",
                    "idempotency_key": "live-default-fallback-01",
                    "amount_paid": 120000,
                    "payment_mode": "Cash",
                    "payment_date": "2026-12-10",
                },
            )
            assert new_rcpt.status_code == 201
            assert new_rcpt.json()["amount_due"] == 120000.0
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_edge_046_override_anti_backdating_and_already_billed_session() -> None:
    """EDGE-046: Reject backdated effective_from (409), reject current-month override on billed annual session (409), allow clean opt-in (201)."""
    inst = _make_institute()
    admin = _make_user("admin", inst.id)
    now = datetime.now(timezone.utc)
    today = today_ist()
    curr_month_first = date(today.year, today.month, 1)
    past_month_first = (curr_month_first - timedelta(days=1)).replace(day=1)

    stu = Student(
        id=uuid4(),
        institute_id=inst.id,
        student_code="CP-2026-0120",
        full_name="Isha Roy",
        parent_name="Amit Roy",
        parent_whatsapp="9876543210",
        batch_id=uuid4(),
        monthly_fee_amount=Decimal("0.00"),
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
        head_name="Annual Fee",
        default_amount=Decimal("50000.00"),
        is_monthly=False,
        is_system_default=False,
        is_active=True,
        created_by=admin.id,
        updated_by=admin.id,
    )
    state: dict[str, object] = {"billed_id": None}

    def execute_fn(stmt):
        sql = str(stmt)
        if "FROM users" in sql:
            return _FakeResult(value=admin)
        if "FROM institutes" in sql:
            return _FakeResult(value=inst)
        if "FROM students" in sql:
            return _FakeResult(value=stu)
        if "FROM fee_heads" in sql:
            return _FakeResult(value=annual_head)
        if "FROM fee_receipts" in sql:
            return _FakeResult(value=state["billed_id"])
        if "FROM student_fee_overrides" in sql:
            return _FakeResult(value=None)
        return _FakeResult()

    _override_db(FakeSession(execute_fn))
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # 1. Backdated effective_from -> 409 BACKDATED_OVERRIDE_FORBIDDEN
            r_back = await client.post(
                "/api/v1/student-fee-overrides",
                headers=_auth_headers(admin),
                json={
                    "student_id": str(stu.id),
                    "fee_head_id": str(annual_head.id),
                    "is_enrolled": True,
                    "amount": 40000,
                    "effective_from": past_month_first.isoformat(),
                },
            )
            assert r_back.status_code == 409
            assert r_back.json()["error_code"] == "BACKDATED_OVERRIDE_FORBIDDEN"

            # 2. Current-month POST when annual session already has a non-voided receipt -> 409 OVERRIDE_ALREADY_BILLED
            state["billed_id"] = uuid4()
            r_billed = await client.post(
                "/api/v1/student-fee-overrides",
                headers=_auth_headers(admin),
                json={
                    "student_id": str(stu.id),
                    "fee_head_id": str(annual_head.id),
                    "is_enrolled": True,
                    "amount": 40000,
                    "effective_from": curr_month_first.isoformat(),
                },
            )
            assert r_billed.status_code == 409
            assert r_billed.json()["error_code"] == "OVERRIDE_ALREADY_BILLED"

            # 3. Current-month opt-in with zero receipts -> 201
            state["billed_id"] = None
            r_ok = await client.post(
                "/api/v1/student-fee-overrides",
                headers=_auth_headers(admin),
                json={
                    "student_id": str(stu.id),
                    "fee_head_id": str(annual_head.id),
                    "is_enrolled": True,
                    "amount": 40000,
                    "effective_from": curr_month_first.isoformat(),
                },
            )
            assert r_ok.status_code == 201
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_v31_bulk_idempotency_201_200_409_user_demotion_downgrade_and_missing_tv() -> None:
    """Verify bulk 201->200->409 & duplicate 409, teacher->operator cleanup, zero-fee downgrade 409, and missing token_version 401."""
    inst = _make_institute()
    admin = _make_user("admin", inst.id)
    teacher = _make_user("teacher", inst.id, allow_multiple_classes=True, can_collect_fees=True)
    super_admin = _make_user("super_admin")
    now = datetime.now(timezone.utc)
    batch = Batch(
        id=uuid4(),
        institute_id=inst.id,
        batch_name="Class 10",
        default_monthly_fee=Decimal("1000.00"),
        is_active=True,
        created_by=admin.id,
        updated_by=admin.id,
        created_at=now,
        updated_at=now,
    )
    stu = Student(
        id=uuid4(),
        institute_id=inst.id,
        student_code="CP-2026-0130",
        full_name="Nikhil Sen",
        parent_name="Alok Sen",
        parent_whatsapp="9876543210",
        batch_id=batch.id,
        monthly_fee_amount=Decimal("1000.00"),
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
    existing_rcpt = FeeReceipt(
        id=uuid4(),
        institute_id=inst.id,
        receipt_no="RCPT-202612-00999",
        student_id=stu.id,
        batch_id=batch.id,
        fee_head_id=tuition_head.id,
        fee_month="2026-12",
        idempotency_key="bulk-v31-key:0",
        amount_due=Decimal("1000.00"),
        amount_paid=Decimal("1000.00"),
        discount_amount=Decimal("0.00"),
        payment_mode="Cash",
        payment_date=date(2026, 12, 10),
        status="Paid",
        created_by=admin.id,
        updated_by=admin.id,
        created_at=now,
        updated_at=now,
    )

    state: dict[str, object] = {"actor": admin, "idem": None, "zero_count": 0}
    c_id = uuid4()
    p_id = uuid4()

    def execute_fn(stmt):
        sql = str(stmt)
        if "FROM users" in sql:
            params = stmt.compile().params
            if teacher.id in params.values():
                return _FakeResult(value=teacher)
            return _FakeResult(value=state["actor"])
        if "FROM institutes" in sql:
            return _FakeResult(value=inst)
        if "count(" in sql.lower() and "fee_heads" not in sql and "fee_receipts" not in sql:
            return _FakeResult(value=state["zero_count"])
        if "count(" in sql.lower():
            return _FakeResult(value=0)
        if "FROM students" in sql:
            return _FakeResult(value=stu)
        if "FROM batches" in sql:
            return _FakeResult(value=batch)
        if "FROM fee_heads" in sql:
            return _FakeResult(value=tuition_head)
        if "FROM fee_receipts" in sql:
            if "fee_receipts.idempotency_key =" in sql:
                return _FakeResult(value=state["idem"])
            if "LIKE" in sql and state["idem"] is not None:
                return _FakeResult(rows=[state["idem"]])
            return _FakeResult(rows=[])
        if "FROM teacher_class_assignments" in sql:
            return _FakeResult(rows=[c_id])
        if "FROM teacher_fee_head_permissions" in sql:
            return _FakeResult(rows=[p_id])
        if "nextval('receipt_no_seq')" in sql:
            return _FakeResult(value=999)
        return _FakeResult()

    fake_session = FakeSession(execute_fn)
    _override_db(fake_session)
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # 1. Missing token_version -> 401
            settings = get_settings()
            no_tv_token = jwt.encode(
                {
                    "sub": str(admin.id),
                    "email": admin.email,
                    "full_name": admin.full_name,
                    "role": admin.role,
                    "institute_id": str(admin.institute_id),
                    "exp": datetime.now(timezone.utc) + timedelta(minutes=15),
                },
                settings.JWT_SECRET_KEY,
                algorithm=settings.JWT_ALGORITHM,
            )
            r_no_tv = await client.get(
                "/api/v1/auth/me",
                headers={"Authorization": f"Bearer {no_tv_token}"},
            )
            assert r_no_tv.status_code == 401

            # 2. Bulk 101-char idempotency_key -> 422
            r_long = await client.post(
                "/api/v1/fees/receipts/bulk",
                headers=_auth_headers(admin),
                json={
                    "student_id": str(stu.id),
                    "payment_mode": "Cash",
                    "payment_date": "2026-12-10",
                    "idempotency_key": "x" * 101,
                    "items": [
                        {
                            "fee_head_id": str(tuition_head.id),
                            "fee_month": "2026-12",
                            "amount_paid": 1000,
                        }
                    ],
                },
            )
            assert r_long.status_code == 422

            # 3. Duplicate monthly pair in bulk -> 409
            r_dup = await client.post(
                "/api/v1/fees/receipts/bulk",
                headers=_auth_headers(admin),
                json={
                    "student_id": str(stu.id),
                    "payment_mode": "Cash",
                    "payment_date": "2026-12-10",
                    "idempotency_key": "bulk-dup-01",
                    "items": [
                        {
                            "fee_head_id": str(tuition_head.id),
                            "fee_month": "2026-12",
                            "amount_paid": 500,
                        },
                        {
                            "fee_head_id": str(tuition_head.id),
                            "fee_month": "2026-12",
                            "amount_paid": 500,
                        },
                    ],
                },
            )
            assert r_dup.status_code == 409

            # 4. Bulk 201 -> 200 replay -> 409 conflict
            bulk_payload = {
                "student_id": str(stu.id),
                "payment_mode": "Cash",
                "payment_date": "2026-12-10",
                "idempotency_key": "bulk-v31-key",
                "items": [
                    {
                        "fee_head_id": str(tuition_head.id),
                        "fee_month": "2026-12",
                        "amount_paid": 1000,
                    }
                ],
            }
            r_201 = await client.post(
                "/api/v1/fees/receipts/bulk", headers=_auth_headers(admin), json=bulk_payload
            )
            assert r_201.status_code == 201
            assert r_201.json()["receipts"][0]["idempotency_key"] == "bulk-v31-key:0"

            state["idem"] = existing_rcpt
            r_200 = await client.post(
                "/api/v1/fees/receipts/bulk", headers=_auth_headers(admin), json=bulk_payload
            )
            assert r_200.status_code == 200

            bulk_conflict = {
                **bulk_payload,
                "items": [
                    {
                        "fee_head_id": str(tuition_head.id),
                        "fee_month": "2026-12",
                        "amount_paid": 500,
                    }
                ],
            }
            r_409 = await client.post(
                "/api/v1/fees/receipts/bulk", headers=_auth_headers(admin), json=bulk_conflict
            )
            assert r_409.status_code == 409

            # 5. Teacher -> Operator demotion cleans assignments/permissions and writes AuditLog
            r_demote = await client.patch(
                f"/api/v1/users/{teacher.id}",
                headers=_auth_headers(admin),
                json={"role": "operator"},
            )
            assert r_demote.status_code == 200
            d_body = r_demote.json()
            assert d_body["role"] == "operator"
            assert d_body["allow_multiple_classes"] is False
            assert d_body["can_collect_fees"] is False
            audit_entries = [o for o in fake_session.added if isinstance(o, AuditLog)]
            assert any(
                a.action == "TEACHER_FLAGS_UPDATED"
                and a.metadata_json.get("removed_class_assignment_ids") == [str(c_id)]
                and a.metadata_json.get("removed_fee_head_permission_ids") == [str(p_id)]
                for a in audit_entries
            )

            # 6. school -> tuition blocked with 409 when 0.00 fees exist
            state["actor"] = super_admin
            state["zero_count"] = 1
            r_downgrade = await client.patch(
                f"/api/v1/super-admin/institutes/{inst.id}/type",
                headers=_auth_headers(super_admin),
                json={"institute_type": "tuition"},
            )
            assert r_downgrade.status_code == 409
    finally:
        app.dependency_overrides.clear()

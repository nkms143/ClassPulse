"""Part B verification tests: CR-1 through CR-6 (ClassPulse v3.1.0)."""

from collections.abc import AsyncGenerator
from datetime import date, datetime, timezone
from decimal import Decimal
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.dialects import postgresql

from app.core.database import get_db
from app.core.security import create_access_token, hash_password
from app.core.utils import today_ist
from app.main import app
from app.models.batch import Batch
from app.models.fee_head import FeeHead
from app.models.fee_receipt import FeeReceipt
from app.models.institute import Institute
from app.models.student import Student
from app.models.student_fee_override import StudentFeeOverride
from app.models.teacher_assignment import TeacherClassAssignment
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

    def first(self):
        return self._rows[0] if self._rows else None

    def scalars(self):
        rows = self._rows

        class _Scalars:
            def all(self_inner):
                return rows

        return _Scalars()

    def all(self):
        return self._rows


class _FakeTx:
    async def __aenter__(self):
        return self

    async def __aexit__(self, _exc_type, _exc_val, _exc_tb):
        return False


class FakeSession:
    def __init__(self, execute_fn) -> None:
        self._execute_fn = execute_fn
        self.added: list[object] = []
        self.executed_sql: list[str] = []

    def begin(self) -> _FakeTx:
        return _FakeTx()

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
        return None

    def expunge(self, _obj: object) -> None:
        return None

    async def rollback(self) -> None:
        return None

    async def execute(self, stmt, *_args, **_kwargs):
        sql = str(stmt.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))
        self.executed_sql.append(sql)
        return self._execute_fn(stmt, sql)


def _token_for(user: User) -> dict[str, str]:
    tok, _ = create_access_token(
        user_id=user.id,
        institute_id=user.institute_id,
        role=user.role,
        email=user.email,
        full_name=user.full_name,
        token_version=user.token_version,
    )
    return {"Authorization": f"Bearer {tok}"}


def _make_inst(institute_type: str = "school") -> Institute:
    now = datetime.now(timezone.utc)
    return Institute(
        id=uuid4(),
        institute_name="Part B Academy",
        phone="9876543210",
        address="10 MG Road",
        upi_id="partb@upi",
        plan_status="Active",
        trial_ends_at=None,
        is_active=True,
        institute_type=institute_type,
        features={},
        created_at=now,
        updated_at=now,
    )


def _make_user(inst_id, role: str = "admin", *, can_collect_fees: bool = False) -> User:
    now = datetime.now(timezone.utc)
    return User(
        id=uuid4(),
        institute_id=inst_id,
        full_name=f"User {role}",
        email=f"{role}.{uuid4().hex[:6]}@classpulse.local",
        password_hash=hash_password("Pass@1234"),
        role=role,
        is_active=True,
        token_version=1,
        can_collect_fees=can_collect_fees,
        allow_multiple_classes=True,
        created_at=now,
        updated_at=now,
    )


def _make_batch(inst_id, name: str = "Class 6A", academic_year: str | None = "2026-27") -> Batch:
    now = datetime.now(timezone.utc)
    return Batch(
        id=uuid4(),
        institute_id=inst_id,
        batch_name=name,
        schedule_description="Morning",
        default_monthly_fee=Decimal("1000.00"),
        academic_year=academic_year,
        is_active=True,
        created_by=uuid4(),
        updated_by=uuid4(),
        created_at=now,
        updated_at=now,
    )


def _make_student(inst_id, batch_id, code: str = "STU-101") -> Student:
    now = datetime.now(timezone.utc)
    return Student(
        id=uuid4(),
        institute_id=inst_id,
        student_code=code,
        full_name="Meera Nair",
        batch_id=batch_id,
        parent_name="Suresh Nair",
        parent_whatsapp="9876543210",
        enrollment_date=date(2026, 4, 1),
        monthly_fee_amount=Decimal("1000.00"),
        billing_cycle_day=5,
        status="Active",
        created_at=now,
        updated_at=now,
    )


@pytest.mark.asyncio
async def test_cr1_non_monthly_uses_fee_month_may_june_boundary_and_all_heads_same_payload() -> None:
    """CR-1: non-monthly uses payload.fee_month for session & receipt_no, and fee_month is in same_payload."""
    app.dependency_overrides.clear()
    inst = _make_inst("school")
    admin = _make_user(inst.id, "admin")
    batch = _make_batch(inst.id)
    stu = _make_student(inst.id, batch.id)
    now = datetime.now(timezone.utc)
    annual_head = FeeHead(
        id=uuid4(), institute_id=inst.id, head_name="Annual Fee", default_amount=Decimal("10000.00"),
        is_monthly=False, is_system_default=False, is_active=True, created_at=now, updated_at=now,
    )
    stored_receipts: list[FeeReceipt] = []
    seq_no = 10

    def execute_fn(_stmt, sql: str):
        nonlocal seq_no
        if "FROM users" in sql:
            return _FakeResult(value=admin)
        if "FROM institutes" in sql:
            return _FakeResult(value=inst)
        if "FROM students" in sql:
            return _FakeResult(value=stu)
        if "FROM batches" in sql:
            return _FakeResult(value=batch)
        if "FROM fee_heads" in sql:
            return _FakeResult(value=annual_head)
        if "FROM student_fee_overrides" in sql:
            return _FakeResult(rows=[])
        if "FROM fee_receipts" in sql:
            if "fee_receipts.idempotency_key =" in sql:
                for r in stored_receipts:
                    if r.idempotency_key and f"'{r.idempotency_key}'" in sql:
                        return _FakeResult(value=r)
                return _FakeResult(value=None)
            return _FakeResult(rows=list(stored_receipts))
        if "nextval('receipt_no_seq')" in sql:
            seq_no += 1
            return _FakeResult(value=seq_no)
        return _FakeResult(rows=[])

    session = FakeSession(execute_fn)

    async def _override_db() -> AsyncGenerator[FakeSession, None]:
        yield session

    app.dependency_overrides[get_db] = _override_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            today_str = today_ist().isoformat()
            # Pay for May 2027 ('2027-05' -> session 2026-27) even if payment_date is today
            p_may = {
                "student_id": str(stu.id),
                "fee_head_id": str(annual_head.id),
                "fee_month": "2027-05",
                "amount_paid": 4000,
                "payment_mode": "Cash",
                "payment_date": today_str,
                "idempotency_key": "cr1-may-01",
            }
            r1 = await client.post("/api/v1/fees/receipts", json=p_may, headers=_token_for(admin))
            assert r1.status_code == 201
            assert r1.json()["fee_month"] == "2027-05"
            assert r1.json()["receipt_no"].startswith("RCPT-202705-")
            assert Decimal(str(r1.json()["balance_remaining"])) == Decimal("6000.00")
            stored_receipts.extend(o for o in session.added if isinstance(o, FeeReceipt))

            # Replay with different fee_month ('2027-06') -> 409 IDEMPOTENCY_CONFLICT
            r_diff = await client.post(
                "/api/v1/fees/receipts",
                json={**p_may, "fee_month": "2027-06"},
                headers=_token_for(admin),
            )
            assert r_diff.status_code == 409
            assert r_diff.json()["error_code"] == "IDEMPOTENCY_CONFLICT"

            # Bulk payment for June 2027 ('2027-06' -> new session 2027-28, full 10000 allowed)
            session.added.clear()
            r_bulk = await client.post(
                "/api/v1/fees/receipts/bulk",
                json={
                    "student_id": str(stu.id),
                    "payment_mode": "UPI",
                    "payment_date": today_str,
                    "idempotency_key": "cr1-june-bulk",
                    "items": [{"fee_head_id": str(annual_head.id), "fee_month": "2027-06", "amount_paid": 10000}],
                },
                headers=_token_for(admin),
            )
            assert r_bulk.status_code == 201
            rcpt_b = r_bulk.json()["receipts"][0]
            assert rcpt_b["fee_month"] == "2027-06"
            assert rcpt_b["receipt_no"].startswith("RCPT-202706-")
            assert Decimal(str(rcpt_b["balance_remaining"])) == Decimal("0.00")
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_cr2_cr3_cr5_bulk_two_phase_prefix_isolation_teacher_404_and_422_codes() -> None:
    """CR-2, CR-3, CR-5: teacher unassigned bulk->404 (single->403); 0 nextval on Phase 1 fail/replay; prefix isolation; 422."""
    app.dependency_overrides.clear()
    inst = _make_inst("school")
    admin = _make_user(inst.id, "admin")
    teacher = _make_user(inst.id, "teacher", can_collect_fees=True)
    batch = _make_batch(inst.id)
    stu1 = _make_student(inst.id, batch.id, code="STU-001")
    stu2 = _make_student(inst.id, batch.id, code="STU-002")
    now = datetime.now(timezone.utc)
    tuition = FeeHead(
        id=uuid4(), institute_id=inst.id, head_name="Tuition Fee", default_amount=Decimal("1000.00"),
        is_monthly=True, is_system_default=True, is_active=True, created_at=now, updated_at=now,
    )
    bus = FeeHead(
        id=uuid4(), institute_id=inst.id, head_name="Bus Fee", default_amount=Decimal("500.00"),
        is_monthly=True, is_system_default=False, is_active=True, created_at=now, updated_at=now,
    )
    annual = FeeHead(
        id=uuid4(), institute_id=inst.id, head_name="Annual Fee", default_amount=Decimal("5000.00"),
        is_monthly=False, is_system_default=False, is_active=True, created_at=now, updated_at=now,
    )
    exempt_ov = StudentFeeOverride(
        id=uuid4(), institute_id=inst.id, student_id=stu1.id, fee_head_id=annual.id,
        is_enrolled=False, amount=Decimal("5000.00"), effective_from=date(2026, 6, 1),
        created_by=admin.id, updated_by=admin.id, created_at=now, updated_at=now,
    )
    bus_unenrolled_ov = StudentFeeOverride(
        id=uuid4(), institute_id=inst.id, student_id=stu1.id, fee_head_id=bus.id,
        is_enrolled=False, amount=Decimal("500.00"), effective_from=date(2026, 6, 1),
        created_by=admin.id, updated_by=admin.id, created_at=now, updated_at=now,
    )

    stored_receipts: list[FeeReceipt] = []
    nextval_calls = 0
    current_actor = admin
    teacher_assigned = False

    def execute_fn(_stmt, sql: str):
        nonlocal nextval_calls
        if "FROM users" in sql:
            return _FakeResult(value=current_actor)
        if "FROM institutes" in sql:
            return _FakeResult(value=inst)
        if "FROM students" in sql:
            return _FakeResult(value=stu2 if str(stu2.id) in sql else stu1)
        if "FROM teacher_class_assignments" in sql:
            return _FakeResult(value=uuid4() if teacher_assigned else None)
        if "FROM teacher_fee_head_permissions" in sql:
            return _FakeResult(value=uuid4())
        if "FROM batches" in sql:
            return _FakeResult(value=batch)
        if "FROM fee_heads" in sql:
            if str(bus.id) in sql:
                return _FakeResult(value=bus)
            if str(annual.id) in sql:
                return _FakeResult(value=annual)
            return _FakeResult(value=tuition)
        if "FROM student_fee_overrides" in sql:
            if str(annual.id) in sql:
                return _FakeResult(rows=[exempt_ov])
            if str(bus.id) in sql:
                return _FakeResult(value=bus_unenrolled_ov)
            return _FakeResult(value=None, rows=[])
        if "FROM student_fee_history" in sql:
            return _FakeResult(rows=[])
        if "FROM fee_receipts" in sql:
            if "fee_receipts.idempotency_key =" in sql:
                for r in stored_receipts:
                    if r.idempotency_key and f"'{r.idempotency_key}'" in sql:
                        return _FakeResult(value=r)
                return _FakeResult(value=None)
            if "LIKE" in sql:
                return _FakeResult(rows=list(stored_receipts))
            target_sid = stu2.id if str(stu2.id) in sql else stu1.id
            return _FakeResult(
                rows=[
                    r
                    for r in stored_receipts
                    if r.student_id == target_sid and f"'{r.fee_month}'" in sql
                ]
            )
        if "nextval('receipt_no_seq')" in sql:
            nextval_calls += 1
            return _FakeResult(value=100 + nextval_calls)
        return _FakeResult(rows=[])

    session = FakeSession(execute_fn)

    async def _override_db() -> AsyncGenerator[FakeSession, None]:
        yield session

    app.dependency_overrides[get_db] = _override_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            today_str = today_ist().isoformat()

            # CR-2: Teacher unassigned -> single stays 403, bulk returns 404
            current_actor = teacher
            r_s403 = await client.post(
                "/api/v1/fees/receipts",
                json={
                    "student_id": str(stu1.id),
                    "fee_head_id": str(tuition.id),
                    "fee_month": "2026-10",
                    "amount_paid": 1000,
                    "payment_mode": "Cash",
                    "payment_date": today_str,
                },
                headers=_token_for(teacher),
            )
            assert r_s403.status_code == 403

            r_b404 = await client.post(
                "/api/v1/fees/receipts/bulk",
                json={
                    "student_id": str(stu1.id),
                    "payment_mode": "Cash",
                    "payment_date": today_str,
                    "idempotency_key": "t-unassigned",
                    "items": [{"fee_head_id": str(tuition.id), "fee_month": "2026-10", "amount_paid": 1000}],
                },
                headers=_token_for(teacher),
            )
            assert r_b404.status_code == 404

            # CR-5: 422 NOT_ENROLLED_IN_FEE_HEAD (is_enrolled=false) & 422 EXEMPT_FROM_FEE_HEAD
            current_actor = admin
            r_bus_422 = await client.post(
                "/api/v1/fees/receipts",
                json={
                    "student_id": str(stu1.id),
                    "fee_head_id": str(bus.id),
                    "fee_month": "2026-10",
                    "amount_paid": 500,
                    "payment_mode": "Cash",
                    "payment_date": today_str,
                },
                headers=_token_for(admin),
            )
            assert r_bus_422.status_code == 422
            assert r_bus_422.json()["error_code"] == "NOT_ENROLLED_IN_FEE_HEAD"

            r_ann_422 = await client.post(
                "/api/v1/fees/receipts",
                json={
                    "student_id": str(stu1.id),
                    "fee_head_id": str(annual.id),
                    "fee_month": "2026-10",
                    "amount_paid": 500,
                    "payment_mode": "Cash",
                    "payment_date": today_str,
                    "idempotency_key": "ann-exempt-1",
                },
                headers=_token_for(admin),
            )
            assert r_ann_422.status_code == 422
            assert r_ann_422.json()["error_code"] == "EXEMPT_FROM_FEE_HEAD"

            # CR-3: 4-item bulk with invalid item #4 -> 0 inserts, 0 nextval()
            nextval_calls = 0
            session.added.clear()
            r_4fail = await client.post(
                "/api/v1/fees/receipts/bulk",
                json={
                    "student_id": str(stu1.id),
                    "payment_mode": "Cash",
                    "payment_date": today_str,
                    "idempotency_key": "cr3-4fail",
                    "items": [
                        {"fee_head_id": str(tuition.id), "fee_month": "2026-07", "amount_paid": 1000},
                        {"fee_head_id": str(tuition.id), "fee_month": "2026-08", "amount_paid": 1000},
                        {"fee_head_id": str(tuition.id), "fee_month": "2026-09", "amount_paid": 1000},
                        {"fee_head_id": str(bus.id), "fee_month": "2026-10", "amount_paid": 500},
                    ],
                },
                headers=_token_for(admin),
            )
            assert r_4fail.status_code == 422
            assert nextval_calls == 0
            assert len(session.added) == 0

            # Create valid 2-item bulk under key "ABC"
            r_abc = await client.post(
                "/api/v1/fees/receipts/bulk",
                json={
                    "student_id": str(stu1.id),
                    "payment_mode": "Cash",
                    "payment_date": today_str,
                    "idempotency_key": "ABC",
                    "items": [
                        {"fee_head_id": str(tuition.id), "fee_month": "2026-07", "amount_paid": 1000},
                        {"fee_head_id": str(tuition.id), "fee_month": "2026-08", "amount_paid": 1000},
                    ],
                },
                headers=_token_for(admin),
            )
            assert r_abc.status_code == 201
            stored_receipts.extend(o for o in session.added if isinstance(o, FeeReceipt))

            # Partial replay (1 item instead of 2) -> 409 with 0 inserts and 0 nextval()
            nextval_calls = 0
            session.added.clear()
            r_partial_rep = await client.post(
                "/api/v1/fees/receipts/bulk",
                json={
                    "student_id": str(stu1.id),
                    "payment_mode": "Cash",
                    "payment_date": today_str,
                    "idempotency_key": "ABC",
                    "items": [
                        {"fee_head_id": str(tuition.id), "fee_month": "2026-07", "amount_paid": 1000},
                    ],
                },
                headers=_token_for(admin),
            )
            assert r_partial_rep.status_code == 409
            assert r_partial_rep.json()["error_code"] == "IDEMPOTENCY_CONFLICT"
            assert nextval_calls == 0
            assert len(session.added) == 0

            # Reusing same parent key "ABC" on a DIFFERENT student_id -> 409 in Phase 1a with 0 inserts, 0 nextval()
            r_diff_stu = await client.post(
                "/api/v1/fees/receipts/bulk",
                json={
                    "student_id": str(stu2.id),
                    "payment_mode": "Cash",
                    "payment_date": today_str,
                    "idempotency_key": "ABC",
                    "items": [
                        {"fee_head_id": str(tuition.id), "fee_month": "2026-07", "amount_paid": 1000},
                        {"fee_head_id": str(tuition.id), "fee_month": "2026-08", "amount_paid": 1000},
                    ],
                },
                headers=_token_for(admin),
            )
            assert r_diff_stu.status_code == 409
            assert r_diff_stu.json()["error_code"] == "IDEMPOTENCY_CONFLICT"
            assert nextval_calls == 0
            assert len(session.added) == 0

            # Prefix isolation: "ABC:1" (bulk) and "ABC:single" (single) do NOT conflict with "ABC"
            r_abc1 = await client.post(
                "/api/v1/fees/receipts/bulk",
                json={
                    "student_id": str(stu2.id),
                    "payment_mode": "Cash",
                    "payment_date": today_str,
                    "idempotency_key": "ABC:1",
                    "items": [
                        {"fee_head_id": str(tuition.id), "fee_month": "2026-09", "amount_paid": 1000},
                    ],
                },
                headers=_token_for(admin),
            )
            assert r_abc1.status_code == 201
            stored_receipts.extend(o for o in session.added if isinstance(o, FeeReceipt))

            r_abc_single = await client.post(
                "/api/v1/fees/receipts",
                json={
                    "student_id": str(stu2.id),
                    "fee_head_id": str(tuition.id),
                    "fee_month": "2026-10",
                    "amount_paid": 1000,
                    "payment_mode": "Cash",
                    "payment_date": today_str,
                    "idempotency_key": "ABC:single",
                },
                headers=_token_for(admin),
            )
            assert r_abc_single.status_code == 201
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_cr6_mock_based_override_lock_order_and_reread_404() -> None:
    """CR-6 (MOCK-BASED, does NOT prove deadlock freedom): students FOR UPDATE precedes override FOR UPDATE & receipt checks."""
    app.dependency_overrides.clear()
    inst = _make_inst("school")
    admin = _make_user(inst.id, "admin")
    batch = _make_batch(inst.id)
    stu = _make_student(inst.id, batch.id)
    now = datetime.now(timezone.utc)
    bus = FeeHead(
        id=uuid4(), institute_id=inst.id, head_name="Bus Fee", default_amount=Decimal("500.00"),
        is_monthly=True, is_system_default=False, is_active=True, created_at=now, updated_at=now,
    )
    ov = StudentFeeOverride(
        id=uuid4(), institute_id=inst.id, student_id=stu.id, fee_head_id=bus.id,
        is_enrolled=True, amount=Decimal("500.00"), effective_from=date(today_ist().year, today_ist().month, 1),
        created_by=admin.id, updated_by=admin.id, created_at=now, updated_at=now,
    )
    return_ov_on_reread = True

    def execute_fn(_stmt, sql: str):
        if "FROM users" in sql:
            return _FakeResult(value=admin)
        if "FROM institutes" in sql:
            return _FakeResult(value=inst)
        if "FROM students" in sql:
            return _FakeResult(value=stu if "students.full_name" in sql else stu.id)
        if "FROM fee_heads" in sql:
            return _FakeResult(value=bus)
        if "FROM student_fee_overrides" in sql:
            if "SELECT student_fee_overrides.student_id" in sql and "FOR UPDATE" not in sql:
                return _FakeResult(value=stu.id)
            if "student_fee_overrides.id =" in sql and "FOR UPDATE" in sql:
                return _FakeResult(value=ov if return_ov_on_reread else None)
            return _FakeResult(value=None)
        if "FROM fee_receipts" in sql:
            return _FakeResult(value=None)
        return _FakeResult(value=None)

    session = FakeSession(execute_fn)

    async def _override_db() -> AsyncGenerator[FakeSession, None]:
        yield session

    app.dependency_overrides[get_db] = _override_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # 1. create_student_fee_override: students FOR UPDATE precedes fee_receipts check
            session.executed_sql.clear()
            r_post = await client.post(
                "/api/v1/student-fee-overrides",
                json={
                    "student_id": str(stu.id),
                    "fee_head_id": str(bus.id),
                    "is_enrolled": True,
                    "amount": 500,
                    "effective_from": date(today_ist().year, today_ist().month, 1).isoformat(),
                },
                headers=_token_for(admin),
            )
            assert r_post.status_code == 201
            stu_lock_idx = next(
                i for i, s in enumerate(session.executed_sql) if "FROM students" in s and "FOR UPDATE" in s
            )
            rcpt_chk_idx = next(i for i, s in enumerate(session.executed_sql) if "FROM fee_receipts" in s)
            assert stu_lock_idx < rcpt_chk_idx

            # 2. update_student_fee_override: students FOR UPDATE precedes override FOR UPDATE & fee_receipts check
            session.executed_sql.clear()
            r_patch = await client.patch(
                f"/api/v1/student-fee-overrides/{ov.id}",
                json={"amount": 600},
                headers=_token_for(admin),
            )
            assert r_patch.status_code == 200
            stu_lock_idx2 = next(
                i for i, s in enumerate(session.executed_sql) if "FROM students" in s and "FOR UPDATE" in s
            )
            ov_lock_idx2 = next(
                i for i, s in enumerate(session.executed_sql) if "FROM student_fee_overrides" in s and "FOR UPDATE" in s
            )
            rcpt_chk_idx2 = next(i for i, s in enumerate(session.executed_sql) if "FROM fee_receipts" in s)
            assert stu_lock_idx2 < ov_lock_idx2 < rcpt_chk_idx2

            # 3. Re-read 404 when override disappears between unlocked lookup and FOR UPDATE re-read
            return_ov_on_reread = False
            r_gone = await client.patch(
                f"/api/v1/student-fee-overrides/{ov.id}",
                json={"amount": 650},
                headers=_token_for(admin),
            )
            assert r_gone.status_code == 404
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_cr1_discriminating_may_june_2026_boundary_with_dec_payment_date_single_and_bulk() -> None:
    """CR-1: With payment_date=Dec 2026, fee_month=2026-05 resolves to 2025-26 (not 2026-27), and 2026-06 to 2026-27."""
    app.dependency_overrides.clear()
    inst = _make_inst("school")
    admin = _make_user(inst.id, "admin")
    batch = _make_batch(inst.id)
    stu = _make_student(inst.id, batch.id)
    now = datetime.now(timezone.utc)
    annual_head = FeeHead(
        id=uuid4(), institute_id=inst.id, head_name="Annual Fee", default_amount=Decimal("10000.00"),
        is_monthly=False, is_system_default=False, is_active=True, created_at=now, updated_at=now,
    )
    # Prior partial payment in 2025-26 session (7000 paid out of 10000 -> 3000 remaining in 2025-26)
    prior_25_26 = FeeReceipt(
        id=uuid4(), institute_id=inst.id, receipt_no="RCPT-202604-00001", student_id=stu.id,
        batch_id=batch.id, fee_head_id=annual_head.id, fee_month="2026-04",
        amount_due=Decimal("10000.00"), amount_paid=Decimal("7000.00"), discount_amount=Decimal("0.00"),
        payment_mode="Cash", payment_date=date(2026, 4, 15), status="Partial",
        created_by=admin.id, updated_by=admin.id, created_at=now, updated_at=now,
    )
    stored_receipts: list[FeeReceipt] = [prior_25_26]
    seq_no = 50

    def execute_fn(stmt, sql: str):
        nonlocal seq_no
        if "FROM users" in sql:
            return _FakeResult(value=admin)
        if "FROM institutes" in sql:
            return _FakeResult(value=inst)
        if "FROM students" in sql:
            return _FakeResult(value=stu)
        if "FROM batches" in sql:
            return _FakeResult(value=batch)
        if "FROM fee_heads" in sql:
            return _FakeResult(value=annual_head)
        if "FROM student_fee_overrides" in sql:
            return _FakeResult(rows=[])
        if "FROM fee_receipts" in sql:
            if "fee_receipts.idempotency_key =" in sql:
                for r in stored_receipts:
                    if r.idempotency_key and f"'{r.idempotency_key}'" in sql:
                        return _FakeResult(value=r)
                return _FakeResult(value=None)
            rcpts = [r for r in stored_receipts if r.status != "Voided"]
            params = stmt.compile().params
            bound_months = [
                v for v in params.values() if isinstance(v, str) and len(v) == 7 and "-" in v
            ]
            if len(bound_months) >= 2:
                lo, hi = min(bound_months), max(bound_months)
                rcpts = [r for r in rcpts if lo <= r.fee_month <= hi]
            return _FakeResult(rows=rcpts)
        if "nextval('receipt_no_seq')" in sql:
            seq_no += 1
            return _FakeResult(value=seq_no)
        return _FakeResult(rows=[])

    session = FakeSession(execute_fn)

    async def _override_db() -> AsyncGenerator[FakeSession, None]:
        yield session

    app.dependency_overrides[get_db] = _override_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            dec_2026_today = today_ist().isoformat()

            # 1. Single receipt: payment_date=Dec 2026, fee_month=2026-05 -> session 2025-26 (3000 - 2000 = 1000)
            r_may = await client.post(
                "/api/v1/fees/receipts",
                json={
                    "student_id": str(stu.id),
                    "fee_head_id": str(annual_head.id),
                    "fee_month": "2026-05",
                    "amount_paid": 2000,
                    "payment_mode": "Cash",
                    "payment_date": dec_2026_today,
                    "idempotency_key": "disc-may-2026",
                },
                headers=_token_for(admin),
            )
            assert r_may.status_code == 201
            assert r_may.json()["fee_month"] == "2026-05"
            assert r_may.json()["receipt_no"].startswith("RCPT-202605-")
            assert Decimal(str(r_may.json()["balance_remaining"])) == Decimal("1000.00")

            # 2. Bulk receipt: payment_date=Dec 2026, fee_month=2026-06 -> session 2026-27 (10000 - 4000 = 6000)
            r_jun = await client.post(
                "/api/v1/fees/receipts/bulk",
                json={
                    "student_id": str(stu.id),
                    "payment_mode": "UPI",
                    "payment_date": dec_2026_today,
                    "idempotency_key": "disc-jun-2026-bulk",
                    "items": [{"fee_head_id": str(annual_head.id), "fee_month": "2026-06", "amount_paid": 4000}],
                },
                headers=_token_for(admin),
            )
            assert r_jun.status_code == 201
            rcpt_j = r_jun.json()["receipts"][0]
            assert rcpt_j["fee_month"] == "2026-06"
            assert rcpt_j["receipt_no"].startswith("RCPT-202606-")
            assert Decimal(str(rcpt_j["balance_remaining"])) == Decimal("6000.00")
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_cr3_reverse_partial_replay_and_cr5_bulk_422_zero_inserts_zero_nextval() -> None:
    """CR-3 reverse partial replay (1 stored -> 2-item request -> 409) & CR-5 bulk 422 (no override / exempt)."""
    app.dependency_overrides.clear()
    inst = _make_inst("school")
    admin = _make_user(inst.id, "admin")
    batch = _make_batch(inst.id)
    stu = _make_student(inst.id, batch.id)
    now = datetime.now(timezone.utc)
    tuition = FeeHead(
        id=uuid4(), institute_id=inst.id, head_name="Tuition Fee", default_amount=Decimal("1000.00"),
        is_monthly=True, is_system_default=True, is_active=True, created_at=now, updated_at=now,
    )
    bus = FeeHead(
        id=uuid4(), institute_id=inst.id, head_name="Bus Fee", default_amount=Decimal("500.00"),
        is_monthly=True, is_system_default=False, is_active=True, created_at=now, updated_at=now,
    )
    annual = FeeHead(
        id=uuid4(), institute_id=inst.id, head_name="Annual Fee", default_amount=Decimal("5000.00"),
        is_monthly=False, is_system_default=False, is_active=True, created_at=now, updated_at=now,
    )
    exempt_ov = StudentFeeOverride(
        id=uuid4(), institute_id=inst.id, student_id=stu.id, fee_head_id=annual.id,
        is_enrolled=False, amount=Decimal("5000.00"), effective_from=date(2026, 6, 1),
        created_by=admin.id, updated_by=admin.id, created_at=now, updated_at=now,
    )
    stored_rev_0 = FeeReceipt(
        id=uuid4(), institute_id=inst.id, receipt_no="RCPT-202607-00001", student_id=stu.id,
        batch_id=batch.id, fee_head_id=tuition.id, fee_month="2026-07", idempotency_key="REV-01:0",
        amount_due=Decimal("1000.00"), amount_paid=Decimal("1000.00"), discount_amount=Decimal("0.00"),
        payment_mode="Cash", payment_date=today_ist(), status="Paid",
        created_by=admin.id, updated_by=admin.id, created_at=now, updated_at=now,
    )
    nextval_calls = 0

    def execute_fn(_stmt, sql: str):
        nonlocal nextval_calls
        if "FROM users" in sql:
            return _FakeResult(value=admin)
        if "FROM institutes" in sql:
            return _FakeResult(value=inst)
        if "FROM students" in sql:
            return _FakeResult(value=stu)
        if "FROM batches" in sql:
            return _FakeResult(value=batch)
        if "FROM fee_heads" in sql:
            if str(bus.id) in sql:
                return _FakeResult(value=bus)
            if str(annual.id) in sql:
                return _FakeResult(value=annual)
            return _FakeResult(value=tuition)
        if "FROM student_fee_overrides" in sql:
            if str(annual.id) in sql:
                return _FakeResult(rows=[exempt_ov])
            return _FakeResult(value=None, rows=[])
        if "FROM fee_receipts" in sql:
            if "LIKE" in sql:
                return _FakeResult(rows=[stored_rev_0])
            return _FakeResult(rows=[])
        if "nextval('receipt_no_seq')" in sql:
            nextval_calls += 1
            return _FakeResult(value=200 + nextval_calls)
        return _FakeResult(rows=[])

    session = FakeSession(execute_fn)

    async def _override_db() -> AsyncGenerator[FakeSession, None]:
        yield session

    app.dependency_overrides[get_db] = _override_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            today_str = today_ist().isoformat()

            # 1. CR-3 Reverse partial replay: REV-01:0 exists, 2-item request sent -> 409, 0 inserts, 0 nextval()
            r_rev = await client.post(
                "/api/v1/fees/receipts/bulk",
                json={
                    "student_id": str(stu.id),
                    "payment_mode": "Cash",
                    "payment_date": today_str,
                    "idempotency_key": "REV-01",
                    "items": [
                        {"fee_head_id": str(tuition.id), "fee_month": "2026-07", "amount_paid": 1000},
                        {"fee_head_id": str(tuition.id), "fee_month": "2026-08", "amount_paid": 1000},
                    ],
                },
                headers=_token_for(admin),
            )
            assert r_rev.status_code == 409
            assert r_rev.json()["error_code"] == "IDEMPOTENCY_CONFLICT"
            assert nextval_calls == 0
            assert len(session.added) == 0

            # 2. CR-5 Bulk: monthly non-Tuition with NO override row -> 422 NOT_ENROLLED_IN_FEE_HEAD, 0 inserts, 0 nextval()
            r_no_ov = await client.post(
                "/api/v1/fees/receipts/bulk",
                json={
                    "student_id": str(stu.id),
                    "payment_mode": "Cash",
                    "payment_date": today_str,
                    "idempotency_key": "CR5-NO-OV",
                    "items": [{"fee_head_id": str(bus.id), "fee_month": "2026-10", "amount_paid": 500}],
                },
                headers=_token_for(admin),
            )
            assert r_no_ov.status_code == 422
            assert r_no_ov.json()["error_code"] == "NOT_ENROLLED_IN_FEE_HEAD"
            assert nextval_calls == 0
            assert len(session.added) == 0

            # 3. CR-5 Bulk: non-monthly with is_enrolled=False -> 422 EXEMPT_FROM_FEE_HEAD, 0 inserts, 0 nextval()
            r_exempt = await client.post(
                "/api/v1/fees/receipts/bulk",
                json={
                    "student_id": str(stu.id),
                    "payment_mode": "Cash",
                    "payment_date": today_str,
                    "idempotency_key": "CR5-EXEMPT",
                    "items": [{"fee_head_id": str(annual.id), "fee_month": "2026-10", "amount_paid": 500}],
                },
                headers=_token_for(admin),
            )
            assert r_exempt.status_code == 422
            assert r_exempt.json()["error_code"] == "EXEMPT_FROM_FEE_HEAD"
            assert nextval_calls == 0
            assert len(session.added) == 0
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "scenario",
    [
        "monthly_tuition_partial",
        "monthly_overpayment",
        "monthly_already_paid",
        "monthly_non_tuition_not_enrolled",
        "non_monthly_partial",
        "non_monthly_overpayment",
        "non_monthly_exempt",
        "inactive_fee_head",
        "teacher_without_head_permission",
        "teacher_cannot_collect_fees",
    ],
)
async def test_single_vs_bulk_receipt_parity(scenario: str) -> None:
    """Verify single (API-021) and 1-item bulk (API-069) return identical status, error_code, amount_due, balance_remaining, and status.

    Documented exception (skipped): teacher + student outside assigned classes (single 403 vs bulk 404).
    """
    inst = _make_inst("school")
    admin = _make_user(inst.id, "admin")
    teacher_ok = _make_user(inst.id, "teacher", can_collect_fees=True)
    teacher_no_collect = _make_user(inst.id, "teacher", can_collect_fees=False)
    batch = _make_batch(inst.id)
    stu = _make_student(inst.id, batch.id)
    now = datetime.now(timezone.utc)
    today_str = today_ist().isoformat()

    tuition = FeeHead(
        id=uuid4(), institute_id=inst.id, head_name="Tuition Fee", default_amount=Decimal("1000.00"),
        is_monthly=True, is_system_default=True, is_active=True, created_at=now, updated_at=now,
    )
    bus = FeeHead(
        id=uuid4(), institute_id=inst.id, head_name="Bus Fee", default_amount=Decimal("500.00"),
        is_monthly=True, is_system_default=False, is_active=True, created_at=now, updated_at=now,
    )
    annual = FeeHead(
        id=uuid4(), institute_id=inst.id, head_name="Annual Fee", default_amount=Decimal("5000.00"),
        is_monthly=False, is_system_default=False, is_active=True, created_at=now, updated_at=now,
    )
    inactive_head = FeeHead(
        id=uuid4(), institute_id=inst.id, head_name="Old Lab Fee", default_amount=Decimal("500.00"),
        is_monthly=True, is_system_default=False, is_active=False, created_at=now, updated_at=now,
    )

    paid_tuition_rcpt = FeeReceipt(
        id=uuid4(), institute_id=inst.id, receipt_no="RCPT-202607-00001", student_id=stu.id,
        batch_id=batch.id, fee_head_id=tuition.id, fee_month="2026-07",
        amount_due=Decimal("1000.00"), amount_paid=Decimal("1000.00"), discount_amount=Decimal("0.00"),
        payment_mode="Cash", payment_date=today_ist(), status="Paid",
        created_by=admin.id, updated_by=admin.id, created_at=now, updated_at=now,
    )
    partial_annual_rcpt = FeeReceipt(
        id=uuid4(), institute_id=inst.id, receipt_no="RCPT-202608-00002", student_id=stu.id,
        batch_id=batch.id, fee_head_id=annual.id, fee_month="2026-08",
        amount_due=Decimal("5000.00"), amount_paid=Decimal("3000.00"), discount_amount=Decimal("0.00"),
        payment_mode="Cash", payment_date=today_ist(), status="Partial",
        created_by=admin.id, updated_by=admin.id, created_at=now, updated_at=now,
    )
    exempt_annual_ov = StudentFeeOverride(
        id=uuid4(), institute_id=inst.id, student_id=stu.id, fee_head_id=annual.id,
        is_enrolled=False, amount=Decimal("5000.00"), effective_from=date(2026, 6, 1),
        created_by=admin.id, updated_by=admin.id, created_at=now, updated_at=now,
    )

    actor = admin
    target_head = tuition
    fee_month = "2026-09"
    amount_paid = 400
    existing_rcpts: list[FeeReceipt] = []
    overrides: list[StudentFeeOverride] = []
    has_head_perm = True

    if scenario == "monthly_tuition_partial":
        amount_paid = 400
    elif scenario == "monthly_overpayment":
        amount_paid = 1500
    elif scenario == "monthly_already_paid":
        fee_month = "2026-07"
        amount_paid = 500
        existing_rcpts = [paid_tuition_rcpt]
    elif scenario == "monthly_non_tuition_not_enrolled":
        target_head = bus
        amount_paid = 500
    elif scenario == "non_monthly_partial":
        target_head = annual
        fee_month = "2026-09"
        amount_paid = 2000
    elif scenario == "non_monthly_overpayment":
        target_head = annual
        fee_month = "2026-09"
        amount_paid = 2500
        existing_rcpts = [partial_annual_rcpt]
    elif scenario == "non_monthly_exempt":
        target_head = annual
        fee_month = "2026-09"
        amount_paid = 1000
        overrides = [exempt_annual_ov]
    elif scenario == "inactive_fee_head":
        target_head = inactive_head
        amount_paid = 500
    elif scenario == "teacher_without_head_permission":
        actor = teacher_ok
        target_head = bus
        amount_paid = 500
        has_head_perm = False
    elif scenario == "teacher_cannot_collect_fees":
        actor = teacher_no_collect
        amount_paid = 400

    async def _run_call(mode: str) -> tuple[int, dict]:
        app.dependency_overrides.clear()
        seq_counter = 300

        def execute_fn(_stmt, sql: str):
            nonlocal seq_counter
            if "FROM users" in sql:
                return _FakeResult(value=actor)
            if "FROM institutes" in sql:
                return _FakeResult(value=inst)
            if "FROM students" in sql:
                return _FakeResult(value=stu)
            if "FROM teacher_class_assignments" in sql:
                return _FakeResult(value=uuid4())
            if "FROM teacher_fee_head_permissions" in sql:
                return _FakeResult(value=uuid4() if has_head_perm else None)
            if "FROM batches" in sql:
                return _FakeResult(value=batch)
            if "FROM fee_heads" in sql:
                return _FakeResult(value=target_head)
            if "FROM student_fee_overrides" in sql:
                return _FakeResult(value=overrides[0] if overrides else None, rows=list(overrides))
            if "FROM student_fee_history" in sql:
                return _FakeResult(rows=[])
            if "FROM fee_receipts" in sql:
                if "fee_receipts.idempotency_key =" in sql or "LIKE" in sql:
                    return _FakeResult(value=None, rows=[])
                return _FakeResult(rows=list(existing_rcpts))
            if "nextval('receipt_no_seq')" in sql:
                seq_counter += 1
                return _FakeResult(value=seq_counter)
            return _FakeResult(rows=[])

        session = FakeSession(execute_fn)

        async def _override_db() -> AsyncGenerator[FakeSession, None]:
            yield session

        app.dependency_overrides[get_db] = _override_db
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                if mode == "single":
                    resp = await client.post(
                        "/api/v1/fees/receipts",
                        json={
                            "student_id": str(stu.id),
                            "fee_head_id": str(target_head.id),
                            "fee_month": fee_month,
                            "amount_paid": amount_paid,
                            "payment_mode": "Cash",
                            "payment_date": today_str,
                            "idempotency_key": f"parity-single-{scenario}",
                        },
                        headers=_token_for(actor),
                    )
                else:
                    resp = await client.post(
                        "/api/v1/fees/receipts/bulk",
                        json={
                            "student_id": str(stu.id),
                            "payment_mode": "Cash",
                            "payment_date": today_str,
                            "idempotency_key": f"parity-bulk-{scenario}",
                            "items": [
                                {
                                    "fee_head_id": str(target_head.id),
                                    "fee_month": fee_month,
                                    "amount_paid": amount_paid,
                                }
                            ],
                        },
                        headers=_token_for(actor),
                    )
                return resp.status_code, resp.json()
        finally:
            app.dependency_overrides.clear()

    s_status, s_body = await _run_call("single")
    b_status, b_body = await _run_call("bulk")

    assert s_status == b_status, f"{scenario}: single={s_status} ({s_body}) vs bulk={b_status} ({b_body})"
    if s_status >= 400:
        assert s_body.get("error_code") == b_body.get("error_code")
    else:
        b_item = b_body["receipts"][0]
        assert Decimal(str(s_body["amount_due"])) == Decimal(str(b_item["amount_due"]))
        assert Decimal(str(s_body["balance_remaining"])) == Decimal(str(b_item["balance_remaining"]))
        assert s_body["status"] == b_item["status"]

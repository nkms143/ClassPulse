"""Adversarial security verification suite for ClassPulse v3.1.0 hardening.

Covers the four v3.1.0 red-team audit pillars:
1. Teacher Isolation & Leakage (batches default_monthly_fee omission, ledger receipt hiding,
   students/exams 403, bulk-pdf cross-collector 403)
2. Override History Tampering (API-060, API-061, EDGE-046: backdated & billed overrides -> 409)
3. JWT & Role Integrity (missing token_version -> 401, non-teacher flags -> 422,
   teacher -> operator downgrade atomic purge + AuditLog)
4. Bulk Collection & Downgrade Abuse (>36 items -> 422, 101-char idempotency_key -> 422,
   altered replay -> 409, cumulative annual overpayment -> 400, bulk-pdf 400/404,
   zero-tuition school -> tuition downgrade -> 409)
"""

from collections.abc import AsyncGenerator
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import jwt as pyjwt
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import IntegrityError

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
from app.models.student_fee_override import StudentFeeOverride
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
        self.executed_sql: list[str] = []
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
        sql = str(stmt.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))
        self.executed_sql.append(sql)
        if self._execute_fn is None:
            return _FakeResult()
        return self._execute_fn(stmt, sql)


def _override_db(session: FakeSession) -> None:
    async def _gen() -> AsyncGenerator[FakeSession, None]:
        yield session

    app.dependency_overrides[get_db] = _gen


def _make_institute(*, institute_type: str = "school") -> Institute:
    now = datetime.now(timezone.utc)
    return Institute(
        id=uuid4(),
        institute_name="V31 Test School",
        address="10 MG Road, Bengaluru",
        phone="+91-9876543210",
        upi_id="v31@upi",
        plan_status="Active",
        trial_ends_at=None,
        is_active=True,
        institute_type=institute_type,
        features={},
        created_by=None,
        updated_by=None,
        created_at=now,
        updated_at=now,
    )


def _make_user(
    role: str,
    institute_id=None,
    *,
    can_collect_fees: bool = False,
    allow_multiple_classes: bool = False,
) -> User:
    now = datetime.now(timezone.utc)
    uid = uuid4()
    resolved_inst = None if role == "super_admin" else (institute_id or uuid4())
    return User(
        id=uid,
        institute_id=resolved_inst,
        full_name=f"V31 {role.title()}",
        email=f"v31.{role}.{uid.hex[:6]}@classpulse.local",
        password_hash=hash_password("StrongPass@123"),
        role=role,
        is_active=True,
        token_version=1,
        can_collect_fees=can_collect_fees,
        allow_multiple_classes=allow_multiple_classes,
        created_by=None,
        updated_by=None,
        created_at=now,
        updated_at=now,
    )


def _make_batch(*, institute_id, name: str = "Grade 5", fee: str = "2000.00") -> Batch:
    now = datetime.now(timezone.utc)
    return Batch(
        id=uuid4(),
        institute_id=institute_id,
        batch_name=name,
        schedule_description="Morning",
        default_monthly_fee=Decimal(fee),
        academic_year="2026-27",
        is_active=True,
        created_by=None,
        updated_by=None,
        created_at=now,
        updated_at=now,
    )


def _make_student(*, institute_id, batch_id, fee: str = "2000.00") -> Student:
    now = datetime.now(timezone.utc)
    sid = uuid4()
    return Student(
        id=sid,
        institute_id=institute_id,
        student_code=f"STU-{sid.hex[:6].upper()}",
        full_name="Riya Nair",
        batch_id=batch_id,
        parent_name="Mohan Nair",
        parent_whatsapp="9876543210",
        date_of_birth=date(2012, 6, 15),
        enrollment_date=date(2026, 4, 1),
        monthly_fee_amount=Decimal(fee),
        billing_cycle_day=5,
        status="Active",
        created_by=None,
        updated_by=None,
        created_at=now,
        updated_at=now,
    )


def _make_fee_head(
    *,
    institute_id,
    name: str = "Exam Fee",
    default_amount: str = "1000.00",
    is_monthly: bool = False,
    is_system_default: bool = False,
) -> FeeHead:
    now = datetime.now(timezone.utc)
    return FeeHead(
        id=uuid4(),
        institute_id=institute_id,
        head_name=name,
        default_amount=Decimal(default_amount),
        is_monthly=is_monthly,
        is_system_default=is_system_default,
        is_active=True,
        created_by=None,
        updated_by=None,
        created_at=now,
        updated_at=now,
    )


def _make_receipt(
    *,
    institute_id,
    student_id,
    batch_id,
    fee_head_id,
    created_by,
    fee_month: str = "2026-12",
    amount_due: str = "1000.00",
    amount_paid: str = "500.00",
    status: str = "Partial",
    idempotency_key: str | None = None,
) -> FeeReceipt:
    now = datetime.now(timezone.utc)
    rid = uuid4()
    return FeeReceipt(
        id=rid,
        institute_id=institute_id,
        receipt_no=f"RCPT-202612-{rid.hex[:5].upper()}",
        student_id=student_id,
        batch_id=batch_id,
        fee_head_id=fee_head_id,
        fee_month=fee_month,
        idempotency_key=idempotency_key,
        amount_due=Decimal(amount_due),
        amount_paid=Decimal(amount_paid),
        discount_amount=Decimal("0.00"),
        discount_reason=None,
        payment_mode="UPI",
        transaction_ref_no=None,
        payment_date=today_ist(),
        status=status,
        remarks=None,
        pdf_storage_key=None,
        void_reason=None,
        voided_by=None,
        voided_at=None,
        created_by=created_by,
        updated_by=created_by,
        created_at=now,
        updated_at=now,
    )


def _token_for(user: User) -> dict[str, str]:
    token, _ = create_access_token(
        user_id=user.id,
        email=user.email,
        full_name=user.full_name,
        role=user.role,
        institute_id=user.institute_id,
        token_version=user.token_version,
    )
    return {"Authorization": f"Bearer {token}"}


# ---------------------------------------------------------------------------
# 1. Teacher Isolation & Data Leakage Prevention
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_v31_teacher_isolation_fee_omission_and_bulk_pdf_403() -> None:
    """Teacher cannot extract default_monthly_fee, other collectors' receipts, students/exams, or unowned bulk PDFs."""
    app.dependency_overrides.clear()
    inst = _make_institute()
    teacher = _make_user("teacher", institute_id=inst.id, can_collect_fees=True)
    operator = _make_user("operator", institute_id=inst.id)
    batch = _make_batch(institute_id=inst.id, fee="3500.00")
    stu = _make_student(institute_id=inst.id, batch_id=batch.id, fee="3500.00")
    tuition_head = _make_fee_head(
        institute_id=inst.id,
        name="Tuition Fee",
        default_amount="3500.00",
        is_monthly=True,
        is_system_default=True,
    )

    own_receipt = _make_receipt(
        institute_id=inst.id,
        student_id=stu.id,
        batch_id=batch.id,
        fee_head_id=tuition_head.id,
        created_by=teacher.id,
        amount_due="3500.00",
        amount_paid="1000.00",
    )
    other_receipt = _make_receipt(
        institute_id=inst.id,
        student_id=stu.id,
        batch_id=batch.id,
        fee_head_id=tuition_head.id,
        created_by=operator.id,
        amount_due="3500.00",
        amount_paid="2000.00",
    )

    def exec_fn(_stmt, sql: str):
        if "FROM users" in sql:
            return _FakeResult(value=teacher)
        if "FROM institutes" in sql:
            return _FakeResult(value=inst)
        if "FROM batches" in sql:
            return _FakeResult(rows=[(batch, 1)])
        if "FROM teacher_class_assignments" in sql:
            return _FakeResult(rows=[batch.id])
        if "FROM teacher_fee_head_permissions" in sql:
            return _FakeResult(rows=[tuition_head.id])
        if "FROM fee_heads" in sql:
            return _FakeResult(value=tuition_head, rows=[tuition_head])
        if "FROM students" in sql:
            if "JOIN batches" in sql:
                return _FakeResult(rows=[(stu, batch.batch_name, batch.academic_year)])
            return _FakeResult(rows=[stu.id])
        if "FROM fee_receipts" in sql:
            if "fee_receipts.id IN" in sql:
                return _FakeResult(rows=[own_receipt, other_receipt])
            return _FakeResult(rows=[own_receipt, other_receipt])
        return _FakeResult(rows=[])

    _override_db(FakeSession(execute_fn=exec_fn))
    t_hdrs = _token_for(teacher)

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # 1a. GET /batches omits default_monthly_fee
            r_batches = await client.get("/api/v1/batches", headers=t_hdrs)
            assert r_batches.status_code == 200
            items = r_batches.json()["items"]
            assert len(items) == 1
            assert "default_monthly_fee" not in items[0]

            # 1b. GET /fees/ledger hides other staff (operator) receipts from teacher
            r_ledger = await client.get("/api/v1/fees/ledger?fee_month=2026-12", headers=t_hdrs)
            assert r_ledger.status_code == 200
            rcpt_ids = [r["id"] for r in r_ledger.json()["items"][0]["receipts"]]
            assert str(own_receipt.id) in rcpt_ids
            assert str(other_receipt.id) not in rcpt_ids

            # 1c. GET /students and GET /exams blocked with 403
            assert (await client.get("/api/v1/students", headers=t_hdrs)).status_code == 403
            assert (await client.get("/api/v1/exams", headers=t_hdrs)).status_code == 403

            # 1d. POST /fees/receipts/bulk-pdf including another collector's receipt -> 403
            r_bpdf = await client.post(
                "/api/v1/fees/receipts/bulk-pdf",
                json={"receipt_ids": [str(own_receipt.id), str(other_receipt.id)]},
                headers=t_hdrs,
            )
            assert r_bpdf.status_code == 403
            assert r_bpdf.json()["error_code"] == "FORBIDDEN"
    finally:
        app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# 2. Override History Tampering (API-060, API-061, EDGE-046)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_v31_override_backdating_and_billed_session_tampering_return_409() -> None:
    """Backdated POST, billed-session annual POST, and past/billed PATCH on student-fee-overrides return 409."""
    app.dependency_overrides.clear()
    inst = _make_institute()
    admin = _make_user("admin", institute_id=inst.id)
    batch = _make_batch(institute_id=inst.id)
    stu = _make_student(institute_id=inst.id, batch_id=batch.id)
    annual_head = _make_fee_head(institute_id=inst.id, name="Annual Exam Fee", is_monthly=False)

    today = today_ist()
    current_first = date(today.year, today.month, 1)
    prev_month_end = current_first - timedelta(days=1)
    past_first = date(prev_month_end.year, prev_month_end.month, 1)

    past_override = StudentFeeOverride(
        id=uuid4(),
        institute_id=inst.id,
        student_id=stu.id,
        fee_head_id=annual_head.id,
        is_enrolled=True,
        amount=Decimal("1000.00"),
        effective_from=past_first,
        created_by=admin.id,
        updated_by=admin.id,
    )
    current_override = StudentFeeOverride(
        id=uuid4(),
        institute_id=inst.id,
        student_id=stu.id,
        fee_head_id=annual_head.id,
        is_enrolled=True,
        amount=Decimal("1000.00"),
        effective_from=current_first,
        created_by=admin.id,
        updated_by=admin.id,
    )
    billed_receipt_id = uuid4()

    current_override_target = past_override
    has_billed_receipt = True

    def exec_fn(_stmt, sql: str):
        if "FROM users" in sql:
            return _FakeResult(value=admin)
        if "FROM institutes" in sql:
            return _FakeResult(value=inst)
        if "FROM students" in sql:
            return _FakeResult(value=stu)
        if "FROM fee_heads" in sql:
            return _FakeResult(value=annual_head)
        if "FROM fee_receipts" in sql:
            return _FakeResult(value=billed_receipt_id if has_billed_receipt else None)
        if "FROM student_fee_overrides" in sql:
            if "student_fee_overrides.id =" in sql:
                return _FakeResult(value=current_override_target)
            return _FakeResult(value=None)
        return _FakeResult(rows=[])

    _override_db(FakeSession(execute_fn=exec_fn))
    headers = _token_for(admin)

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # 2a. Backdated POST before current IST month -> 409 BACKDATED_OVERRIDE_FORBIDDEN
            r_backdate = await client.post(
                "/api/v1/student-fee-overrides",
                json={
                    "student_id": str(stu.id),
                    "fee_head_id": str(annual_head.id),
                    "is_enrolled": True,
                    "amount": 1200,
                    "effective_from": past_first.isoformat(),
                },
                headers=headers,
            )
            assert r_backdate.status_code == 409
            assert r_backdate.json()["error_code"] == "BACKDATED_OVERRIDE_FORBIDDEN"

            # 2b. Current-month POST on an already-receipted annual session -> 409 OVERRIDE_ALREADY_BILLED
            has_billed_receipt = True
            r_billed_post = await client.post(
                "/api/v1/student-fee-overrides",
                json={
                    "student_id": str(stu.id),
                    "fee_head_id": str(annual_head.id),
                    "is_enrolled": False,
                    "amount": 1200,
                    "effective_from": current_first.isoformat(),
                },
                headers=headers,
            )
            assert r_billed_post.status_code == 409
            assert r_billed_post.json()["error_code"] == "OVERRIDE_ALREADY_BILLED"

            # 2c. PATCH existing past-month override -> 409 BACKDATED_OVERRIDE_FORBIDDEN
            current_override_target = past_override
            r_patch_past = await client.patch(
                f"/api/v1/student-fee-overrides/{past_override.id}",
                json={"amount": 1500},
                headers=headers,
            )
            assert r_patch_past.status_code == 409
            assert r_patch_past.json()["error_code"] == "BACKDATED_OVERRIDE_FORBIDDEN"

            # 2d. PATCH existing current-month billed override -> 409 OVERRIDE_ALREADY_BILLED
            current_override_target = current_override
            has_billed_receipt = True
            r_patch_billed = await client.patch(
                f"/api/v1/student-fee-overrides/{current_override.id}",
                json={"is_enrolled": False},
                headers=headers,
            )
            assert r_patch_billed.status_code == 409
            assert r_patch_billed.json()["error_code"] == "OVERRIDE_ALREADY_BILLED"
    finally:
        app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# 3. JWT token_version Requirement & Teacher Downgrade Role Integrity
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_v31_jwt_missing_token_version_401_and_teacher_downgrade_purge() -> None:
    """Signed JWT missing token_version returns 401; non-teacher flags fail 422; teacher->operator purges perms."""
    app.dependency_overrides.clear()
    inst = _make_institute()
    admin = _make_user("admin", institute_id=inst.id)
    teacher = _make_user("teacher", institute_id=inst.id, can_collect_fees=True, allow_multiple_classes=True)
    operator = _make_user("operator", institute_id=inst.id)

    settings = get_settings()
    now_ts = int(datetime.now(timezone.utc).timestamp())
    missing_tv_jwt = pyjwt.encode(
        {
            "sub": str(admin.id),
            "user_id": str(admin.id),
            "email": admin.email,
            "full_name": admin.full_name,
            "role": admin.role,
            "institute_id": str(admin.institute_id),
            "iat": now_ts,
            "exp": now_ts + 300,
        },
        settings.JWT_SECRET_KEY,
        algorithm=settings.JWT_ALGORITHM,
    )

    class_assign_id = uuid4()
    perm_id = uuid4()
    target_user = operator

    def exec_fn(_stmt, sql: str):
        if "FROM users" in sql:
            if str(target_user.id) in sql and "users.institute_id =" in sql:
                return _FakeResult(value=target_user)
            return _FakeResult(value=admin)
        if "FROM institutes" in sql:
            return _FakeResult(value=inst)
        if "SELECT teacher_class_assignments.id" in sql:
            return _FakeResult(rows=[class_assign_id])
        if "SELECT teacher_fee_head_permissions.id" in sql:
            return _FakeResult(rows=[perm_id])
        return _FakeResult(rows=[])

    session = FakeSession(execute_fn=exec_fn)
    _override_db(session)
    adm_hdrs = _token_for(admin)

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # 3a. Signed JWT missing token_version -> 401
            r_no_tv = await client.get(
                "/api/v1/auth/me",
                headers={"Authorization": f"Bearer {missing_tv_jwt}"},
            )
            assert r_no_tv.status_code == 401

            # 3b. Setting teacher flags on a non-teacher (operator) -> 422 INVALID_TEACHER_FLAGS
            target_user = operator
            r_non_teacher_flags = await client.patch(
                f"/api/v1/users/{operator.id}",
                json={"can_collect_fees": True, "allow_multiple_classes": True},
                headers=adm_hdrs,
            )
            assert r_non_teacher_flags.status_code == 422
            assert r_non_teacher_flags.json()["error_code"] == "INVALID_TEACHER_FLAGS"

            # 3c. Downgrading teacher -> operator resets flags, purges assignments & perms, and logs AuditLog
            target_user = teacher
            session.added.clear()
            session.executed_sql.clear()
            r_demote = await client.patch(
                f"/api/v1/users/{teacher.id}",
                json={"role": "operator"},
                headers=adm_hdrs,
            )
            assert r_demote.status_code == 200
            body = r_demote.json()
            assert body["role"] == "operator"
            assert body["can_collect_fees"] is False
            assert body["allow_multiple_classes"] is False

            assert any("DELETE FROM teacher_class_assignments" in s for s in session.executed_sql)
            assert any("DELETE FROM teacher_fee_head_permissions" in s for s in session.executed_sql)

            audit_rows = [o for o in session.added if isinstance(o, AuditLog) and o.entity_type == "user"]
            assert len(audit_rows) == 1
            assert audit_rows[0].action == "TEACHER_FLAGS_UPDATED"
            assert audit_rows[0].metadata_json["reset_teacher_flags"] is True
            assert str(class_assign_id) in audit_rows[0].metadata_json["removed_class_assignment_ids"]
            assert str(perm_id) in audit_rows[0].metadata_json["removed_fee_head_permission_ids"]
    finally:
        app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# 4. Bulk Collection, Bulk PDF & Zero-Tuition Downgrade Abuse
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_v31_bulk_collection_abuse_bulk_pdf_ids_and_downgrade_409() -> None:
    """Enforce >36 item cap, 100-char idempotency cap, replay 409, annual overpay 400, bulk-pdf 400/404, downgrade 409."""
    app.dependency_overrides.clear()
    inst = _make_institute(institute_type="school")
    admin = _make_user("admin", institute_id=inst.id)
    super_admin = _make_user("super_admin")
    batch = _make_batch(institute_id=inst.id, fee="0.00")
    stu1 = _make_student(institute_id=inst.id, batch_id=batch.id, fee="0.00")
    stu2 = _make_student(institute_id=inst.id, batch_id=batch.id, fee="0.00")
    annual_head = _make_fee_head(
        institute_id=inst.id,
        name="Annual Dev Fee",
        default_amount="1000.00",
        is_monthly=False,
    )

    stored_receipts: list[FeeReceipt] = []
    foreign_or_missing_receipt_id = uuid4()
    rcpt_stu1 = _make_receipt(
        institute_id=inst.id,
        student_id=stu1.id,
        batch_id=batch.id,
        fee_head_id=annual_head.id,
        created_by=admin.id,
    )
    rcpt_stu2 = _make_receipt(
        institute_id=inst.id,
        student_id=stu2.id,
        batch_id=batch.id,
        fee_head_id=annual_head.id,
        created_by=admin.id,
    )
    seq_no = 700
    current_actor = admin
    downgrade_zero_count = 1

    def exec_fn(_stmt, sql: str):
        nonlocal seq_no
        if "FROM users" in sql:
            return _FakeResult(value=current_actor)
        if "FROM institutes" in sql:
            return _FakeResult(value=inst)
        if "count(" in sql and "FROM fee_heads" in sql and "is_system_default IS false" in sql:
            return _FakeResult(value=0)
        if "count(" in sql and "FROM fee_receipts" in sql:
            return _FakeResult(value=0)
        if "count(" in sql and "FROM batches" in sql:
            return _FakeResult(value=downgrade_zero_count)
        if "count(" in sql and "FROM students" in sql:
            return _FakeResult(value=downgrade_zero_count)
        if "count(" in sql and "FROM student_fee_history" in sql:
            return _FakeResult(value=0)
        if "count(" in sql and "FROM fee_heads" in sql:
            return _FakeResult(value=0)
        if "FROM batches" in sql:
            return _FakeResult(value=batch)
        if "FROM students" in sql:
            return _FakeResult(value=stu1, rows=[stu1])
        if "FROM fee_heads" in sql:
            return _FakeResult(value=annual_head, rows=[annual_head])
        if "FROM student_fee_overrides" in sql:
            return _FakeResult(rows=[])
        if "FROM fee_receipts" in sql:
            if "fee_receipts.id IN" in sql:
                if str(foreign_or_missing_receipt_id) in sql:
                    return _FakeResult(rows=[rcpt_stu1])
                return _FakeResult(rows=[rcpt_stu1, rcpt_stu2])
            if "fee_receipts.idempotency_key =" in sql:
                for r in stored_receipts:
                    if r.idempotency_key and f"'{r.idempotency_key}'" in sql:
                        return _FakeResult(value=r)
                return _FakeResult(value=None)
            return _FakeResult(rows=stored_receipts)
        if "nextval('receipt_no_seq')" in sql:
            seq_no += 1
            return _FakeResult(value=seq_no)
        return _FakeResult(value=0, rows=[])

    session = FakeSession(execute_fn=exec_fn)
    _override_db(session)
    adm_hdrs = _token_for(admin)
    today_str = today_ist().isoformat()

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # 4a. >36 items rejected (422)
            r_over36 = await client.post(
                "/api/v1/fees/receipts/bulk",
                json={
                    "student_id": str(stu1.id),
                    "payment_mode": "UPI",
                    "payment_date": today_str,
                    "idempotency_key": "bulk-cap-test-01",
                    "items": [
                        {"fee_head_id": str(annual_head.id), "fee_month": "2026-12", "amount_paid": 10}
                        for _ in range(37)
                    ],
                },
                headers=adm_hdrs,
            )
            assert r_over36.status_code == 422

            # 4b. 101-char idempotency_key rejected (422)
            r_101key = await client.post(
                "/api/v1/fees/receipts/bulk",
                json={
                    "student_id": str(stu1.id),
                    "payment_mode": "UPI",
                    "payment_date": today_str,
                    "idempotency_key": "k" * 101,
                    "items": [{"fee_head_id": str(annual_head.id), "fee_month": "2026-12", "amount_paid": 100}],
                },
                headers=adm_hdrs,
            )
            assert r_101key.status_code == 422

            # 4c. Same-head cumulative annual overpayment across two items (600 + 500 > 1000) -> 400 + rollback
            r_cum_over = await client.post(
                "/api/v1/fees/receipts/bulk",
                json={
                    "student_id": str(stu1.id),
                    "payment_mode": "Cash",
                    "payment_date": today_str,
                    "idempotency_key": "bulk-cum-overpay-01",
                    "items": [
                        {"fee_head_id": str(annual_head.id), "fee_month": "2026-12", "amount_paid": 600},
                        {"fee_head_id": str(annual_head.id), "fee_month": "2026-12", "amount_paid": 500},
                    ],
                },
                headers=adm_hdrs,
            )
            assert r_cum_over.status_code == 400
            assert r_cum_over.json()["error_code"] == "OVERPAYMENT_EXCEEDS_BALANCE"
            assert session.rolled_back is True
            assert len(stored_receipts) == 0

            # 4d. Valid bulk creation (201), replay exact (200), altered replay (409 IDEMPOTENCY_CONFLICT)
            session.added.clear()
            bulk_ok = {
                "student_id": str(stu1.id),
                "payment_mode": "UPI",
                "payment_date": today_str,
                "idempotency_key": "bulk-ok-key-01",
                "items": [{"fee_head_id": str(annual_head.id), "fee_month": "2026-12", "amount_paid": 400}],
            }
            r_ok = await client.post("/api/v1/fees/receipts/bulk", json=bulk_ok, headers=adm_hdrs)
            assert r_ok.status_code == 201
            stored_receipts.extend(o for o in session.added if isinstance(o, FeeReceipt))
            assert len(stored_receipts) == 1

            r_replay = await client.post("/api/v1/fees/receipts/bulk", json=bulk_ok, headers=adm_hdrs)
            assert r_replay.status_code == 200
            assert r_replay.json()["receipts"][0]["id"] == r_ok.json()["receipts"][0]["id"]

            r_altered = await client.post(
                "/api/v1/fees/receipts/bulk",
                json={
                    **bulk_ok,
                    "items": [{"fee_head_id": str(annual_head.id), "fee_month": "2026-12", "amount_paid": 450}],
                },
                headers=adm_hdrs,
            )
            assert r_altered.status_code == 409
            assert r_altered.json()["error_code"] == "IDEMPOTENCY_CONFLICT"

            # 4e. Cross-student bulk-pdf -> 400; cross-tenant/missing bulk-pdf -> 404
            r_cross_stu = await client.post(
                "/api/v1/fees/receipts/bulk-pdf",
                json={"receipt_ids": [str(rcpt_stu1.id), str(rcpt_stu2.id)]},
                headers=adm_hdrs,
            )
            assert r_cross_stu.status_code == 400
            assert r_cross_stu.json()["error_code"] == "DIFFERENT_STUDENTS"

            r_cross_tenant = await client.post(
                "/api/v1/fees/receipts/bulk-pdf",
                json={"receipt_ids": [str(rcpt_stu1.id), str(foreign_or_missing_receipt_id)]},
                headers=adm_hdrs,
            )
            assert r_cross_tenant.status_code == 404
            assert r_cross_tenant.json()["error_code"] == "RECEIPT_NOT_FOUND"

            # 4f. Super-admin school -> tuition downgrade blocked (409) while 0.00 fees exist
            current_actor = super_admin
            sa_hdrs = _token_for(super_admin)
            r_downgrade = await client.patch(
                f"/api/v1/super-admin/institutes/{inst.id}/type",
                json={"institute_type": "tuition"},
                headers=sa_hdrs,
            )
            assert r_downgrade.status_code == 409
            assert r_downgrade.json()["error_code"] == "INSTITUTE_TYPE_DOWNGRADE_BLOCKED"
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_v31_vuln017_single_receipt_idempotency_month_balance_and_integrity_error() -> None:
    """VULN-017: monthly fee_month mismatch -> 409, partial replay keeps balance_remaining, IntegrityError -> 409."""
    app.dependency_overrides.clear()
    inst = _make_institute(institute_type="tuition")
    admin = _make_user("admin", institute_id=inst.id)
    batch = _make_batch(institute_id=inst.id, fee="1000.00")
    stu = _make_student(institute_id=inst.id, batch_id=batch.id, fee="1000.00")
    tuition_head = _make_fee_head(
        institute_id=inst.id,
        name="Tuition Fee",
        default_amount="1000.00",
        is_monthly=True,
        is_system_default=True,
    )

    stored_receipts: list[FeeReceipt] = []
    raise_idem_integrity = False
    seq_counter = 200

    class _IdemFakeSession(FakeSession):
        async def flush(self) -> None:
            if raise_idem_integrity:
                raise IntegrityError(
                    "INSERT INTO fee_receipts ...",
                    {},
                    Exception('duplicate key value violates unique constraint "uq_fee_receipts_inst_idempotency"'),
                )

    def execute_fn(_stmt, sql: str):
        nonlocal seq_counter
        if "FROM users" in sql:
            return _FakeResult(value=admin)
        if "FROM institutes" in sql:
            return _FakeResult(value=inst)
        if "FROM students" in sql:
            return _FakeResult(value=stu)
        if "FROM batches" in sql:
            return _FakeResult(value=batch)
        if "FROM fee_heads" in sql:
            return _FakeResult(value=tuition_head)
        if "FROM student_fee_history" in sql:
            return _FakeResult(rows=[])
        if "FROM fee_receipts" in sql:
            if "fee_receipts.idempotency_key =" in sql:
                for r in stored_receipts:
                    if r.idempotency_key and f"'{r.idempotency_key}'" in sql:
                        return _FakeResult(value=r)
                return _FakeResult(value=None)
            return _FakeResult(rows=list(stored_receipts))
        if "nextval('receipt_no_seq')" in sql:
            seq_counter += 1
            return _FakeResult(value=seq_counter)
        return _FakeResult()

    session = _IdemFakeSession(execute_fn)

    async def _override_db() -> AsyncGenerator[FakeSession, None]:
        yield session

    app.dependency_overrides[get_db] = _override_db
    headers = _token_for(admin)
    today_str = today_ist().isoformat()

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # 1. Partial monthly payment (400 / 1000) -> 201 with balance_remaining = 600.00
            partial_payload = {
                "student_id": str(stu.id),
                "fee_head_id": str(tuition_head.id),
                "fee_month": "2026-11",
                "amount_paid": 400,
                "payment_mode": "Cash",
                "payment_date": today_str,
                "idempotency_key": "single-idem-month-01",
            }
            r_create = await client.post("/api/v1/fees/receipts", json=partial_payload, headers=headers)
            assert r_create.status_code == 201
            assert Decimal(str(r_create.json()["balance_remaining"])) == Decimal("600.00")
            stored_receipts.extend(o for o in session.added if isinstance(o, FeeReceipt))

            # 2. Identical replay -> 200 and preserves actual balance_remaining (600.00, not 0.00)
            r_replay = await client.post("/api/v1/fees/receipts", json=partial_payload, headers=headers)
            assert r_replay.status_code == 200
            assert r_replay.json()["id"] == r_create.json()["id"]
            assert r_replay.json()["status"] == "Partial"
            assert Decimal(str(r_replay.json()["balance_remaining"])) == Decimal("600.00")

            # 3. Reusing same idempotency_key on a different fee_month -> 409 IDEMPOTENCY_CONFLICT
            r_diff_month = await client.post(
                "/api/v1/fees/receipts",
                json={**partial_payload, "fee_month": "2026-12"},
                headers=headers,
            )
            assert r_diff_month.status_code == 409
            assert r_diff_month.json()["error_code"] == "IDEMPOTENCY_CONFLICT"

            # 4. Concurrent race hitting uq_fee_receipts_inst_idempotency IntegrityError -> 409 IDEMPOTENCY_CONFLICT
            raise_idem_integrity = True
            r_race = await client.post(
                "/api/v1/fees/receipts",
                json={**partial_payload, "fee_month": "2026-12", "idempotency_key": "single-idem-race-02"},
                headers=headers,
            )
            assert r_race.status_code == 409
            assert r_race.json()["error_code"] == "IDEMPOTENCY_CONFLICT"
    finally:
        app.dependency_overrides.clear()

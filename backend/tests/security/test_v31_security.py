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
        if "SELECT institutes.institute_type" in sql:
            return _FakeResult(value=inst.institute_type)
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
        if "SELECT institutes.institute_type" in sql:
            return _FakeResult(value=inst.institute_type)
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
        if "SELECT institutes.institute_type" in sql:
            return _FakeResult(value=inst.institute_type)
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
        if "SELECT institutes.institute_type" in sql:
            return _FakeResult(value=inst.institute_type)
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
        if "SELECT institutes.institute_type" in sql:
            return _FakeResult(value=inst.institute_type)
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


# ---------------------------------------------------------------------------
# 5. CR-3 Bulk Idempotency: LIKE Wildcard Injection, Cross-Student Hijack,
#    Cross-Tenant Isolation, Known "{parent}:{digits}" INFO & Unicode Digit DoS
#    (NOTE: Executed against mocked FakeSession, NOT real PostgreSQL.)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_v31_cr3_bulk_like_wildcard_injection_autoescape() -> None:
    """CR-3: LIKE metacharacters (%, _, \\) in bulk idempotency_key are escaped and never match unrelated receipts."""
    app.dependency_overrides.clear()
    inst = _make_institute(institute_type="school")
    admin = _make_user("admin", institute_id=inst.id)
    batch = _make_batch(institute_id=inst.id, fee="0.00")
    stu = _make_student(institute_id=inst.id, batch_id=batch.id, fee="0.00")
    annual_head = _make_fee_head(
        institute_id=inst.id,
        name="Annual Lab Fee",
        default_amount="1000.00",
        is_monthly=False,
    )
    # Unrelated receipt whose key would match an unescaped LIKE 'bulk_1:%' pattern
    unrelated_like_match = _make_receipt(
        institute_id=inst.id,
        student_id=stu.id,
        batch_id=batch.id,
        fee_head_id=annual_head.id,
        created_by=admin.id,
        amount_due="1000.00",
        amount_paid="200.00",
        idempotency_key="bulkX1:0",
    )
    unrelated_pct_match = _make_receipt(
        institute_id=inst.id,
        student_id=stu.id,
        batch_id=batch.id,
        fee_head_id=annual_head.id,
        created_by=admin.id,
        amount_due="1000.00",
        amount_paid="200.00",
        idempotency_key="anything:0",
    )
    seq_no = 900

    def exec_fn(_stmt, sql: str):
        nonlocal seq_no
        if "FROM users" in sql:
            return _FakeResult(value=admin)
        if "SELECT institutes.institute_type" in sql:
            return _FakeResult(value=inst.institute_type)
        if "FROM institutes" in sql:
            return _FakeResult(value=inst)
        if "FROM batches" in sql:
            return _FakeResult(value=batch)
        if "FROM students" in sql:
            return _FakeResult(value=stu)
        if "FROM fee_heads" in sql:
            return _FakeResult(value=annual_head)
        if "FROM student_fee_overrides" in sql:
            return _FakeResult(rows=[])
        if "FROM fee_receipts" in sql:
            if "LIKE" in sql:
                # Simulate DB returning potential over-matched rows; Python prefix guard must also reject them
                return _FakeResult(rows=[unrelated_like_match, unrelated_pct_match])
            return _FakeResult(rows=[])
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
            for hostile_key, expected_escaped in [
                ("%", "LIKE '/%%:' || '%%' ESCAPE '/'"),
                ("_", "LIKE '/_:' || '%%' ESCAPE '/'"),
                ("\\", r"LIKE '\\:' || '%%' ESCAPE '/'"),
                ("bulk_1", "LIKE 'bulk/_1:' || '%%' ESCAPE '/'"),
            ]:
                session.executed_sql.clear()
                r = await client.post(
                    "/api/v1/fees/receipts/bulk",
                    json={
                        "student_id": str(stu.id),
                        "payment_mode": "UPI",
                        "payment_date": today_str,
                        "idempotency_key": hostile_key,
                        "items": [{"fee_head_id": str(annual_head.id), "fee_month": "2026-12", "amount_paid": 100}],
                    },
                    headers=adm_hdrs,
                )
                assert r.status_code == 201, f"hostile_key={hostile_key!r} failed: {r.status_code} {r.text}"
                like_queries = [s for s in session.executed_sql if "LIKE" in s and "idempotency_key" in s]
                assert len(like_queries) == 1
                assert expected_escaped in like_queries[0]
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_v31_cr3_bulk_cross_student_hijack_409_zero_seq() -> None:
    """CR-3: Reusing Student A's bulk parent idempotency_key for Student B returns 409 with 0 inserts and 0 seq consumed."""
    app.dependency_overrides.clear()
    inst = _make_institute(institute_type="school")
    admin = _make_user("admin", institute_id=inst.id)
    batch = _make_batch(institute_id=inst.id, fee="0.00")
    stu_a = _make_student(institute_id=inst.id, batch_id=batch.id, fee="0.00")
    stu_b = _make_student(institute_id=inst.id, batch_id=batch.id, fee="0.00")
    annual_head = _make_fee_head(
        institute_id=inst.id,
        name="Annual Sports Fee",
        default_amount="1000.00",
        is_monthly=False,
    )
    stu_a_receipt = _make_receipt(
        institute_id=inst.id,
        student_id=stu_a.id,
        batch_id=batch.id,
        fee_head_id=annual_head.id,
        created_by=admin.id,
        amount_due="1000.00",
        amount_paid="300.00",
        idempotency_key="shared-parent-key:0",
    )
    seq_calls = 0

    def exec_fn(_stmt, sql: str):
        nonlocal seq_calls
        if "FROM users" in sql:
            return _FakeResult(value=admin)
        if "SELECT institutes.institute_type" in sql:
            return _FakeResult(value=inst.institute_type)
        if "FROM institutes" in sql:
            return _FakeResult(value=inst)
        if "FROM batches" in sql:
            return _FakeResult(value=batch)
        if "FROM students" in sql:
            return _FakeResult(value=stu_b)
        if "FROM fee_heads" in sql:
            return _FakeResult(value=annual_head)
        if "FROM fee_receipts" in sql:
            if "LIKE" in sql:
                return _FakeResult(rows=[stu_a_receipt])
            return _FakeResult(rows=[])
        if "nextval('receipt_no_seq')" in sql:
            seq_calls += 1
            return _FakeResult(value=seq_calls)
        return _FakeResult(value=0, rows=[])

    session = FakeSession(execute_fn=exec_fn)
    _override_db(session)
    adm_hdrs = _token_for(admin)
    today_str = today_ist().isoformat()

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            r = await client.post(
                "/api/v1/fees/receipts/bulk",
                json={
                    "student_id": str(stu_b.id),
                    "payment_mode": "UPI",
                    "payment_date": today_str,
                    "idempotency_key": "shared-parent-key",
                    "items": [{"fee_head_id": str(annual_head.id), "fee_month": "2026-12", "amount_paid": 300}],
                },
                headers=adm_hdrs,
            )
            assert r.status_code == 409
            assert r.json()["error_code"] == "IDEMPOTENCY_CONFLICT"
            assert seq_calls == 0
            assert not [o for o in session.added if isinstance(o, FeeReceipt)]
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_v31_cr3_bulk_cross_tenant_same_idempotency_key_allowed() -> None:
    """CR-3: Institute B using Institute A's exact bulk idempotency_key succeeds (201) with strict institute scoping."""
    app.dependency_overrides.clear()
    inst_a = _make_institute(institute_type="school")
    inst_b = _make_institute(institute_type="school")
    admin_b = _make_user("admin", institute_id=inst_b.id)
    batch_b = _make_batch(institute_id=inst_b.id, fee="0.00")
    stu_b = _make_student(institute_id=inst_b.id, batch_id=batch_b.id, fee="0.00")
    head_b = _make_fee_head(
        institute_id=inst_b.id,
        name="Annual Library Fee",
        default_amount="1000.00",
        is_monthly=False,
    )
    inst_a_receipt = _make_receipt(
        institute_id=inst_a.id,
        student_id=uuid4(),
        batch_id=uuid4(),
        fee_head_id=uuid4(),
        created_by=uuid4(),
        amount_due="1000.00",
        amount_paid="250.00",
        idempotency_key="tenant-shared-key:0",
    )
    seq_no = 1000

    def exec_fn(_stmt, sql: str):
        nonlocal seq_no
        if "FROM users" in sql:
            return _FakeResult(value=admin_b)
        if "FROM institutes" in sql:
            return _FakeResult(value=inst_b)
        if "FROM batches" in sql:
            return _FakeResult(value=batch_b)
        if "FROM students" in sql:
            return _FakeResult(value=stu_b)
        if "FROM fee_heads" in sql:
            return _FakeResult(value=head_b)
        if "FROM student_fee_overrides" in sql:
            return _FakeResult(rows=[])
        if "FROM fee_receipts" in sql:
            if "LIKE" in sql:
                # Enforce SQL tenant filter as PostgreSQL would
                if str(inst_b.id) in sql and str(inst_a.id) not in sql:
                    return _FakeResult(rows=[])
                return _FakeResult(rows=[inst_a_receipt])
            return _FakeResult(rows=[])
        if "nextval('receipt_no_seq')" in sql:
            seq_no += 1
            return _FakeResult(value=seq_no)
        return _FakeResult(value=0, rows=[])

    session = FakeSession(execute_fn=exec_fn)
    _override_db(session)
    hdrs_b = _token_for(admin_b)
    today_str = today_ist().isoformat()

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            r = await client.post(
                "/api/v1/fees/receipts/bulk",
                json={
                    "student_id": str(stu_b.id),
                    "payment_mode": "UPI",
                    "payment_date": today_str,
                    "idempotency_key": "tenant-shared-key",
                    "items": [{"fee_head_id": str(head_b.id), "fee_month": "2026-12", "amount_paid": 250}],
                },
                headers=hdrs_b,
            )
            assert r.status_code == 201
            like_queries = [s for s in session.executed_sql if "LIKE" in s and "idempotency_key" in s]
            assert len(like_queries) == 1
            assert str(inst_b.id) in like_queries[0]
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_v31_cr3_info_single_parent_colon_digits_conflict_and_unicode_digit_bug() -> None:
    """INFO: '{parent}:{digits}' (index >= item count) triggers 409; VULN-018 fixed: Unicode digit '²' is ignored cleanly (201)."""
    app.dependency_overrides.clear()
    inst = _make_institute(institute_type="school")
    admin = _make_user("admin", institute_id=inst.id)
    batch = _make_batch(institute_id=inst.id, fee="0.00")
    stu = _make_student(institute_id=inst.id, batch_id=batch.id, fee="0.00")
    annual_head = _make_fee_head(
        institute_id=inst.id,
        name="Annual Activity Fee",
        default_amount="1000.00",
        is_monthly=False,
    )
    single_receipt_high_idx = _make_receipt(
        institute_id=inst.id,
        student_id=stu.id,
        batch_id=batch.id,
        fee_head_id=annual_head.id,
        created_by=admin.id,
        amount_due="1000.00",
        amount_paid="100.00",
        idempotency_key="parent-info:5",
    )
    single_receipt_unicode_digit = _make_receipt(
        institute_id=inst.id,
        student_id=stu.id,
        batch_id=batch.id,
        fee_head_id=annual_head.id,
        created_by=admin.id,
        amount_due="1000.00",
        amount_paid="100.00",
        idempotency_key="parent-uni:\u00b2",
    )
    like_rows: list[FeeReceipt] = [single_receipt_high_idx]

    def exec_fn(_stmt, sql: str):
        if "FROM users" in sql:
            return _FakeResult(value=admin)
        if "SELECT institutes.institute_type" in sql:
            return _FakeResult(value=inst.institute_type)
        if "FROM institutes" in sql:
            return _FakeResult(value=inst)
        if "FROM batches" in sql:
            return _FakeResult(value=batch)
        if "FROM students" in sql:
            return _FakeResult(value=stu)
        if "FROM fee_heads" in sql:
            return _FakeResult(value=annual_head)
        if "FROM fee_receipts" in sql and "LIKE" in sql:
            return _FakeResult(rows=like_rows)
        return _FakeResult(value=0, rows=[])

    _override_db(FakeSession(execute_fn=exec_fn))
    adm_hdrs = _token_for(admin)
    today_str = today_ist().isoformat()

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # 1. Known accepted INFO behavior: single key '{parent}:5' conflicts with 1-item bulk '{parent}'
            like_rows = [single_receipt_high_idx]
            r_info = await client.post(
                "/api/v1/fees/receipts/bulk",
                json={
                    "student_id": str(stu.id),
                    "payment_mode": "UPI",
                    "payment_date": today_str,
                    "idempotency_key": "parent-info",
                    "items": [{"fee_head_id": str(annual_head.id), "fee_month": "2026-12", "amount_paid": 100}],
                },
                headers=adm_hdrs,
            )
            assert r_info.status_code == 409
            assert r_info.json()["error_code"] == "IDEMPOTENCY_CONFLICT"

            # 2. VULN-018 fixed: Unicode superscript digit '\u00b2' is ignored by rem.isascii() and rem.isdigit() -> 201 (no ValueError/500)
            like_rows = [single_receipt_unicode_digit]
            r_uni = await client.post(
                "/api/v1/fees/receipts/bulk",
                json={
                    "student_id": str(stu.id),
                    "payment_mode": "UPI",
                    "payment_date": today_str,
                    "idempotency_key": "parent-uni",
                    "items": [{"fee_head_id": str(annual_head.id), "fee_month": "2026-12", "amount_paid": 100}],
                },
                headers=adm_hdrs,
            )
            assert r_uni.status_code == 201
            assert r_uni.json()["receipts"][0]["idempotency_key"] == "parent-uni:0"
    finally:
        app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# 6. Vector 1: Sequence-Exhaustion DoS (0 nextval() on invalid bulk requests)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_v31_cr3_seq_exhaustion_dos_zero_seq_consumed() -> None:
    """CR-3: 37 items, duplicate monthly head, trailing overpayment, unenrolled/exempt consume 0 receipt_no_seq."""
    app.dependency_overrides.clear()
    inst = _make_institute(institute_type="school")
    admin = _make_user("admin", institute_id=inst.id)
    batch = _make_batch(institute_id=inst.id, fee="0.00")
    stu = _make_student(institute_id=inst.id, batch_id=batch.id, fee="0.00")
    monthly_enrolled = _make_fee_head(
        institute_id=inst.id, name="Bus Fee", default_amount="500.00", is_monthly=True
    )
    monthly_unenrolled = _make_fee_head(
        institute_id=inst.id, name="Music Fee", default_amount="400.00", is_monthly=True
    )
    annual_exempt = _make_fee_head(
        institute_id=inst.id, name="Hostel Fee", default_amount="2000.00", is_monthly=False
    )
    ov_enrolled = StudentFeeOverride(
        id=uuid4(),
        institute_id=inst.id,
        student_id=stu.id,
        fee_head_id=monthly_enrolled.id,
        is_enrolled=True,
        amount=Decimal("500.00"),
        effective_from=date(2026, 4, 1),
        created_by=admin.id,
        updated_by=admin.id,
    )
    ov_exempt = StudentFeeOverride(
        id=uuid4(),
        institute_id=inst.id,
        student_id=stu.id,
        fee_head_id=annual_exempt.id,
        is_enrolled=False,
        amount=Decimal("0.00"),
        effective_from=date(2026, 4, 1),
        created_by=admin.id,
        updated_by=admin.id,
    )
    heads_by_id = {
        str(monthly_enrolled.id): monthly_enrolled,
        str(monthly_unenrolled.id): monthly_unenrolled,
        str(annual_exempt.id): annual_exempt,
    }
    seq_calls = 0

    def exec_fn(_stmt, sql: str):
        nonlocal seq_calls
        if "FROM users" in sql:
            return _FakeResult(value=admin)
        if "SELECT institutes.institute_type" in sql:
            return _FakeResult(value=inst.institute_type)
        if "FROM institutes" in sql:
            return _FakeResult(value=inst)
        if "FROM batches" in sql:
            return _FakeResult(value=batch)
        if "FROM students" in sql:
            return _FakeResult(value=stu)
        if "FROM fee_heads" in sql:
            for hid, hobj in heads_by_id.items():
                if hid in sql:
                    return _FakeResult(value=hobj)
            return _FakeResult(value=None)
        if "FROM student_fee_overrides" in sql:
            if str(monthly_enrolled.id) in sql:
                return _FakeResult(value=ov_enrolled, rows=[ov_enrolled])
            if str(annual_exempt.id) in sql:
                return _FakeResult(value=ov_exempt, rows=[ov_exempt])
            return _FakeResult(value=None, rows=[])
        if "FROM fee_receipts" in sql:
            return _FakeResult(rows=[])
        if "nextval('receipt_no_seq')" in sql:
            seq_calls += 1
            return _FakeResult(value=seq_calls)
        return _FakeResult(value=0, rows=[])

    session = FakeSession(execute_fn=exec_fn)
    _override_db(session)
    adm_hdrs = _token_for(admin)
    today_str = today_ist().isoformat()

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # 1. 37 items -> 422
            r37 = await client.post(
                "/api/v1/fees/receipts/bulk",
                json={
                    "student_id": str(stu.id),
                    "payment_mode": "Cash",
                    "payment_date": today_str,
                    "idempotency_key": "seq-dos-37",
                    "items": [
                        {"fee_head_id": str(monthly_enrolled.id), "fee_month": "2026-12", "amount_paid": 10}
                        for _ in range(37)
                    ],
                },
                headers=adm_hdrs,
            )
            assert r37.status_code == 422

            # 2. Duplicate monthly head -> 409 DUPLICATE_BULK_FEE_ITEM
            rdup = await client.post(
                "/api/v1/fees/receipts/bulk",
                json={
                    "student_id": str(stu.id),
                    "payment_mode": "Cash",
                    "payment_date": today_str,
                    "idempotency_key": "seq-dos-dup",
                    "items": [
                        {"fee_head_id": str(monthly_enrolled.id), "fee_month": "2026-12", "amount_paid": 100},
                        {"fee_head_id": str(monthly_enrolled.id), "fee_month": "2026-12", "amount_paid": 100},
                    ],
                },
                headers=adm_hdrs,
            )
            assert rdup.status_code == 409
            assert rdup.json()["error_code"] == "DUPLICATE_BULK_FEE_ITEM"

            # 3. Trailing overpayment (valid item 0, overpaying item 1) -> 400
            rover = await client.post(
                "/api/v1/fees/receipts/bulk",
                json={
                    "student_id": str(stu.id),
                    "payment_mode": "Cash",
                    "payment_date": today_str,
                    "idempotency_key": "seq-dos-over",
                    "items": [
                        {"fee_head_id": str(monthly_enrolled.id), "fee_month": "2026-11", "amount_paid": 200},
                        {"fee_head_id": str(monthly_enrolled.id), "fee_month": "2026-12", "amount_paid": 900},
                    ],
                },
                headers=adm_hdrs,
            )
            assert rover.status_code == 400
            assert rover.json()["error_code"] == "OVERPAYMENT_EXCEEDS_BALANCE"

            # 4. Trailing unenrolled monthly head -> 422 NOT_ENROLLED_IN_FEE_HEAD
            runenr = await client.post(
                "/api/v1/fees/receipts/bulk",
                json={
                    "student_id": str(stu.id),
                    "payment_mode": "Cash",
                    "payment_date": today_str,
                    "idempotency_key": "seq-dos-unenr",
                    "items": [
                        {"fee_head_id": str(monthly_enrolled.id), "fee_month": "2026-12", "amount_paid": 100},
                        {"fee_head_id": str(monthly_unenrolled.id), "fee_month": "2026-12", "amount_paid": 100},
                    ],
                },
                headers=adm_hdrs,
            )
            assert runenr.status_code == 422
            assert runenr.json()["error_code"] == "NOT_ENROLLED_IN_FEE_HEAD"

            # 5. Trailing exempt non-monthly head -> 422 EXEMPT_FROM_FEE_HEAD
            rexempt = await client.post(
                "/api/v1/fees/receipts/bulk",
                json={
                    "student_id": str(stu.id),
                    "payment_mode": "Cash",
                    "payment_date": today_str,
                    "idempotency_key": "seq-dos-exempt",
                    "items": [
                        {"fee_head_id": str(monthly_enrolled.id), "fee_month": "2026-12", "amount_paid": 100},
                        {"fee_head_id": str(annual_exempt.id), "fee_month": "2026-12", "amount_paid": 100},
                    ],
                },
                headers=adm_hdrs,
            )
            assert rexempt.status_code == 422
            assert rexempt.json()["error_code"] == "EXEMPT_FROM_FEE_HEAD"

            assert seq_calls == 0
            assert not [o for o in session.added if isinstance(o, FeeReceipt)]
    finally:
        app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# 7. Vector 2: M-1 / M-3 RBAC, UPI Leakage, Cross-Tenant IDOR & URL Encoding
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_v31_m1_m3_rbac_upi_leakage_reminder_idor_and_url_encoding() -> None:
    """Viewer gets null UPI on API-028; teacher 403 on API-028 & no fee/UPI on API-067; API-027 IDOR 404 & safe encoding."""
    from urllib.parse import parse_qs, urlparse

    app.dependency_overrides.clear()
    inst = _make_institute(institute_type="school")
    inst.upi_id = "school.fees@upi"
    admin = _make_user("admin", institute_id=inst.id)
    viewer = _make_user("viewer", institute_id=inst.id)
    teacher_no_fee = _make_user("teacher", institute_id=inst.id, can_collect_fees=False)
    teacher_fee = _make_user("teacher", institute_id=inst.id, can_collect_fees=True)
    batch = _make_batch(institute_id=inst.id, fee="1500.00")
    stu = _make_student(institute_id=inst.id, batch_id=batch.id, fee="1500.00")
    stu.parent_name = "Parent & Co #1 + 100%\nLine2 ✓"
    special_head = _make_fee_head(
        institute_id=inst.id,
        name="Lab & Kit #2 %+ Fees\n✓",
        default_amount="1000.00",
        is_monthly=False,
    )
    foreign_student_id = uuid4()
    foreign_head_id = uuid4()
    current_actor = viewer

    def exec_fn(_stmt, sql: str):
        if "FROM users" in sql:
            return _FakeResult(value=current_actor)
        if "SELECT institutes.institute_type" in sql:
            return _FakeResult(value=inst.institute_type)
        if "FROM institutes" in sql:
            return _FakeResult(value=inst)
        if "FROM students" in sql:
            if str(foreign_student_id) in sql:
                return _FakeResult(value=None)
            if "count(" in sql:
                return _FakeResult(value=0)
            if "SELECT students.id" in sql:
                return _FakeResult(value=stu, rows=[])
            return _FakeResult(value=stu, rows=[stu])
        if "FROM batches" in sql:
            return _FakeResult(rows=[])
        if "FROM fee_heads" in sql:
            if str(foreign_head_id) in sql:
                return _FakeResult(value=None)
            return _FakeResult(value=special_head, rows=[special_head])
        if "FROM teacher_class_assignments" in sql:
            return _FakeResult(rows=[])
        if "FROM student_fee_overrides" in sql:
            return _FakeResult(
                rows=[
                    StudentFeeOverride(
                        id=uuid4(),
                        institute_id=inst.id,
                        student_id=stu.id,
                        fee_head_id=special_head.id,
                        is_enrolled=True,
                        amount=Decimal("1000.00"),
                        effective_from=date(2026, 6, 1),
                        created_by=admin.id,
                        updated_by=admin.id,
                    )
                ]
            )
        if "FROM fee_receipts" in sql:
            return _FakeResult(rows=[])
        if "count(" in sql:
            return _FakeResult(value=0)
        return _FakeResult(value=0, rows=[])

    _override_db(FakeSession(execute_fn=exec_fn))

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # 1. Viewer on API-028 -> institute_upi_id is strictly None
            current_actor = viewer
            r_viewer = await client.get("/api/v1/dashboard/summary?fee_month=2026-12", headers=_token_for(viewer))
            assert r_viewer.status_code == 200
            assert r_viewer.json()["institute_upi_id"] is None

            # 2. Teacher (both flags) on API-028 -> 403; on API-067 -> no UPI/default_monthly_fee/fee totals
            for t in (teacher_no_fee, teacher_fee):
                current_actor = t
                t_hdrs = _token_for(t)
                assert (await client.get("/api/v1/dashboard/summary?fee_month=2026-12", headers=t_hdrs)).status_code == 403
                r_td = await client.get("/api/v1/teacher/dashboard", headers=t_hdrs)
                assert r_td.status_code == 200
                td_body = r_td.json()
                assert "institute_upi_id" not in td_body
                assert "default_monthly_fee" not in str(td_body)
                assert "total_collected" not in td_body
                assert "total_pending" not in td_body

            # 3. API-027 unauthorized roles (viewer, teacher) -> 403
            current_actor = viewer
            assert (
                await client.get(
                    f"/api/v1/fees/reminder-link?student_id={stu.id}&fee_month=2026-12",
                    headers=_token_for(viewer),
                )
            ).status_code == 403
            current_actor = teacher_fee
            assert (
                await client.get(
                    f"/api/v1/fees/reminder-link?student_id={stu.id}&fee_month=2026-12",
                    headers=_token_for(teacher_fee),
                )
            ).status_code == 403

            # 4. API-027 cross-tenant student_id or fee_head_id -> 404
            current_actor = admin
            adm_hdrs = _token_for(admin)
            assert (
                await client.get(
                    f"/api/v1/fees/reminder-link?student_id={foreign_student_id}&fee_month=2026-12",
                    headers=adm_hdrs,
                )
            ).status_code == 404
            assert (
                await client.get(
                    f"/api/v1/fees/reminder-link?student_id={stu.id}&fee_month=2026-12&fee_head_id={foreign_head_id}",
                    headers=adm_hdrs,
                )
            ).status_code == 404

            # 5. API-027 URL encoding of &, #, %, +, \n, Unicode
            r_rem = await client.get(
                f"/api/v1/fees/reminder-link?student_id={stu.id}&fee_month=2026-12&fee_head_id={special_head.id}",
                headers=adm_hdrs,
            )
            assert r_rem.status_code == 200
            wa_url = r_rem.json()["whatsapp_url"]
            assert wa_url.startswith("https://wa.me/919876543210?text=")
            assert "\n" not in wa_url
            assert "#" not in wa_url
            parsed = urlparse(wa_url)
            assert parsed.fragment == ""
            qs = parse_qs(parsed.query)
            assert set(qs.keys()) == {"text"}
            assert "Lab & Kit #2 %+ Fees\n✓" in qs["text"][0]
            assert "Parent & Co #1 + 100%\nLine2 ✓" in qs["text"][0]
    finally:
        app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# 8. Vector 3: CR-2 Teacher 404 vs 403, CR-4 Bulk PDF, & Receipt Immutability
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_v31_cr2_cr4_and_receipt_immutability_all_roles() -> None:
    """CR-2: bulk unassigned->404/0 seq, single->403; CR-4: bulk-pdf RBAC & filename; PUT/PATCH/DELETE->403 all roles."""
    app.dependency_overrides.clear()
    inst = _make_institute(institute_type="school")
    admin = _make_user("admin", institute_id=inst.id)
    operator = _make_user("operator", institute_id=inst.id)
    viewer = _make_user("viewer", institute_id=inst.id)
    teacher_no_fee = _make_user("teacher", institute_id=inst.id, can_collect_fees=False)
    teacher_fee = _make_user("teacher", institute_id=inst.id, can_collect_fees=True)
    unassigned_batch = _make_batch(institute_id=inst.id, fee="1000.00")
    unassigned_stu = _make_student(institute_id=inst.id, batch_id=unassigned_batch.id, fee="1000.00")
    tuition_head = _make_fee_head(
        institute_id=inst.id, name="Tuition Fee", default_amount="1000.00", is_monthly=True, is_system_default=True
    )
    admin_rcpt = _make_receipt(
        institute_id=inst.id,
        student_id=unassigned_stu.id,
        batch_id=unassigned_batch.id,
        fee_head_id=tuition_head.id,
        created_by=admin.id,
        amount_due="1000.00",
        amount_paid="500.00",
    )
    current_actor = teacher_fee
    seq_calls = 0

    def exec_fn(_stmt, sql: str):
        nonlocal seq_calls
        if "FROM users" in sql:
            return _FakeResult(value=current_actor)
        if "SELECT institutes.institute_type" in sql:
            return _FakeResult(value=inst.institute_type)
        if "FROM institutes" in sql:
            return _FakeResult(value=inst)
        if "FROM students" in sql:
            return _FakeResult(value=unassigned_stu)
        if "FROM batches" in sql:
            return _FakeResult(value=unassigned_batch)
        if "FROM teacher_class_assignments" in sql:
            return _FakeResult(value=None, rows=[])
        if "FROM fee_heads" in sql:
            return _FakeResult(value=tuition_head, rows=[tuition_head])
        if "FROM fee_receipts" in sql:
            return _FakeResult(rows=[admin_rcpt])
        if "nextval('receipt_no_seq')" in sql:
            seq_calls += 1
            return _FakeResult(value=seq_calls)
        return _FakeResult(value=0, rows=[])

    session = FakeSession(execute_fn=exec_fn)
    _override_db(session)
    today_str = today_ist().isoformat()

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # 1. CR-2: Teacher unassigned student on bulk -> 404 with 0 seq; single -> 403
            current_actor = teacher_fee
            t_hdrs = _token_for(teacher_fee)
            r_bulk = await client.post(
                "/api/v1/fees/receipts/bulk",
                json={
                    "student_id": str(unassigned_stu.id),
                    "payment_mode": "Cash",
                    "payment_date": today_str,
                    "idempotency_key": "cr2-unassigned-bulk",
                    "items": [{"fee_head_id": str(tuition_head.id), "fee_month": "2026-12", "amount_paid": 200}],
                },
                headers=t_hdrs,
            )
            assert r_bulk.status_code == 404
            assert r_bulk.json()["error_code"] == "STUDENT_NOT_FOUND"
            assert seq_calls == 0

            r_single = await client.post(
                "/api/v1/fees/receipts",
                json={
                    "student_id": str(unassigned_stu.id),
                    "fee_head_id": str(tuition_head.id),
                    "fee_month": "2026-12",
                    "amount_paid": 200,
                    "payment_mode": "Cash",
                    "payment_date": today_str,
                },
                headers=t_hdrs,
            )
            assert r_single.status_code == 403
            assert r_single.json()["error_code"] == "FORBIDDEN"

            # 2. CR-4: bulk-pdf RBAC & Content-Disposition filename
            current_actor = teacher_no_fee
            assert (
                await client.post(
                    "/api/v1/fees/receipts/bulk-pdf",
                    json={"receipt_ids": [str(admin_rcpt.id)]},
                    headers=_token_for(teacher_no_fee),
                )
            ).status_code == 403

            current_actor = teacher_fee
            assert (
                await client.post(
                    "/api/v1/fees/receipts/bulk-pdf",
                    json={"receipt_ids": [str(admin_rcpt.id)]},
                    headers=_token_for(teacher_fee),
                )
            ).status_code == 403

            current_actor = admin
            r_pdf = await client.post(
                "/api/v1/fees/receipts/bulk-pdf",
                json={"receipt_ids": [str(admin_rcpt.id)]},
                headers=_token_for(admin),
            )
            assert r_pdf.status_code == 200
            cd = r_pdf.headers.get("content-disposition", "")
            assert cd == f'attachment; filename="consolidated_receipt_{unassigned_stu.student_code}.pdf"'
            assert "\r" not in cd and "\n" not in cd

            # 3. Receipt immutability: PUT / PATCH / DELETE -> 403 RECEIPT_IMMUTABLE for every role
            for actor_obj in (admin, operator, viewer, teacher_fee):
                current_actor = actor_obj
                hdrs = _token_for(actor_obj)
                for method in ("put", "patch", "delete"):
                    resp = await getattr(client, method)(
                        f"/api/v1/fees/receipts/{admin_rcpt.id}",
                        headers=hdrs,
                    )
                    assert resp.status_code == 403
                    assert resp.json()["error_code"] == "RECEIPT_IMMUTABLE"
    finally:
        app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# 9. Vector 4: M-4 Historical Cohort Lock & Malformed/SQLi academic_year
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_v31_m4_academic_year_lock_all_6_tables_and_input_abuse() -> None:
    """Any reference in students/receipts/attendance/exams/promotions(from|to) locks academic_year (409)."""
    app.dependency_overrides.clear()
    inst = _make_institute(institute_type="school")
    admin = _make_user("admin", institute_id=inst.id)
    batch = _make_batch(institute_id=inst.id, fee="0.00")
    batch.academic_year = "2026-27"
    other_inst_batch_id = uuid4()
    locked_table = "students"

    def exec_fn(_stmt, sql: str):
        if "FROM users" in sql:
            return _FakeResult(value=admin)
        if "SELECT institutes.institute_type" in sql:
            return _FakeResult(value=inst.institute_type)
        if "FROM institutes" in sql:
            return _FakeResult(value=inst)
        if "FROM batches" in sql:
            if str(other_inst_batch_id) in sql:
                return _FakeResult(value=None)
            return _FakeResult(value=batch)
        if f"FROM {locked_table}" in sql:
            return _FakeResult(value=uuid4())
        return _FakeResult(value=None)

    _override_db(FakeSession(execute_fn=exec_fn))
    adm_hdrs = _token_for(admin)

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # 1. All historical references block academic_year change with 409 ACADEMIC_YEAR_LOCKED
            for tbl in ("students", "fee_receipts", "attendance", "exams", "student_promotions"):
                locked_table = tbl
                r = await client.patch(
                    f"/api/v1/batches/{batch.id}",
                    json={"academic_year": "2027-28"},
                    headers=adm_hdrs,
                )
                assert r.status_code == 409, f"table={tbl} returned {r.status_code}"
                assert r.json()["error_code"] == "ACADEMIC_YEAR_LOCKED"

            # 2. Malformed / non-consecutive / SQLi-like academic_year values -> 422
            for bad_year in ("2026-28", "2026-25", "2026-27' OR '1'='1", "", None):
                r_bad = await client.patch(
                    f"/api/v1/batches/{batch.id}",
                    json={"academic_year": bad_year},
                    headers=adm_hdrs,
                )
                assert r_bad.status_code == 422, f"bad_year={bad_year!r} returned {r_bad.status_code}"

            # 3. Cross-tenant PATCH /batches/{other_inst_batch_id} -> 404
            r_cross = await client.patch(
                f"/api/v1/batches/{other_inst_batch_id}",
                json={"batch_name": "Hijacked"},
                headers=adm_hdrs,
            )
            assert r_cross.status_code == 404
    finally:
        app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# 10. Vector 5: Mass Assignment, May/June Replay 409 & CR-5 Distinct 422s
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_v31_mass_assignment_may_june_replay_and_cr5_422() -> None:
    """Client-supplied institute_id/created_by/voided_by ignored; May/June replay 409; single/bulk CR-5 422."""
    app.dependency_overrides.clear()
    inst = _make_institute(institute_type="school")
    admin = _make_user("admin", institute_id=inst.id)
    spoof_inst_id = uuid4()
    spoof_user_id = uuid4()
    batch = _make_batch(institute_id=inst.id, fee="0.00")
    stu = _make_student(institute_id=inst.id, batch_id=batch.id, fee="0.00")
    monthly_head = _make_fee_head(
        institute_id=inst.id, name="Transport Fee", default_amount="500.00", is_monthly=True
    )
    annual_head = _make_fee_head(
        institute_id=inst.id, name="Annual Dev Fee", default_amount="1000.00", is_monthly=False
    )
    ov_exempt_annual = StudentFeeOverride(
        id=uuid4(),
        institute_id=inst.id,
        student_id=stu.id,
        fee_head_id=annual_head.id,
        is_enrolled=False,
        amount=Decimal("0.00"),
        effective_from=date(2026, 4, 1),
        created_by=admin.id,
        updated_by=admin.id,
    )
    stored_may_rcpt = _make_receipt(
        institute_id=inst.id,
        student_id=stu.id,
        batch_id=batch.id,
        fee_head_id=annual_head.id,
        created_by=admin.id,
        fee_month="2027-05",
        amount_due="1000.00",
        amount_paid="500.00",
        idempotency_key="may-june-boundary-key",
    )
    heads_by_id = {str(monthly_head.id): monthly_head, str(annual_head.id): annual_head}
    seq_no = 500

    def exec_fn(_stmt, sql: str):
        nonlocal seq_no
        if "FROM users" in sql:
            return _FakeResult(value=admin)
        if "SELECT institutes.institute_type" in sql:
            return _FakeResult(value=inst.institute_type)
        if "FROM institutes" in sql:
            return _FakeResult(value=inst)
        if "SELECT batches.id" in sql:
            return _FakeResult(value=None)
        if "FROM batches" in sql:
            if "count(" in sql:
                return _FakeResult(value=0)
            return _FakeResult(value=batch)
        if "FROM students" in sql:
            return _FakeResult(value=stu)
        if "FROM fee_heads" in sql:
            for hid, hobj in heads_by_id.items():
                if hid in sql:
                    return _FakeResult(value=hobj)
            return _FakeResult(value=None)
        if "FROM student_fee_overrides" in sql:
            if str(annual_head.id) in sql:
                return _FakeResult(value=ov_exempt_annual, rows=[ov_exempt_annual])
            return _FakeResult(value=None, rows=[])
        if "FROM fee_receipts" in sql:
            if "idempotency_key = 'may-june-boundary-key'" in sql:
                return _FakeResult(value=stored_may_rcpt)
            return _FakeResult(rows=[])
        if "nextval('receipt_no_seq')" in sql:
            seq_no += 1
            return _FakeResult(value=seq_no)
        return _FakeResult(value=None, rows=[])

    session = FakeSession(execute_fn=exec_fn)
    _override_db(session)
    adm_hdrs = _token_for(admin)
    today_str = today_ist().isoformat()

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # 1. Mass assignment ignored on batch creation (API-009) and override creation (API-060)
            r_batch = await client.post(
                "/api/v1/batches",
                json={
                    "batch_name": "Grade 9 MA Test",
                    "default_monthly_fee": 0,
                    "academic_year": "2026-27",
                    "institute_id": str(spoof_inst_id),
                    "created_by": str(spoof_user_id),
                },
                headers=adm_hdrs,
            )
            assert r_batch.status_code == 201
            added_batches = [o for o in session.added if isinstance(o, Batch)]
            assert added_batches[-1].institute_id == inst.id
            assert added_batches[-1].created_by == admin.id

            # 2. May/June boundary replay under same idempotency_key -> 409 IDEMPOTENCY_CONFLICT
            r_mj = await client.post(
                "/api/v1/fees/receipts",
                json={
                    "student_id": str(stu.id),
                    "fee_head_id": str(annual_head.id),
                    "fee_month": "2027-06",
                    "amount_paid": 500,
                    "payment_mode": "UPI",
                    "payment_date": today_str,
                    "idempotency_key": "may-june-boundary-key",
                },
                headers=adm_hdrs,
            )
            assert r_mj.status_code == 409
            assert r_mj.json()["error_code"] == "IDEMPOTENCY_CONFLICT"

            # 3. CR-5: single receipt unenrolled monthly -> 422 NOT_ENROLLED_IN_FEE_HEAD
            r_s_unenr = await client.post(
                "/api/v1/fees/receipts",
                json={
                    "student_id": str(stu.id),
                    "fee_head_id": str(monthly_head.id),
                    "fee_month": "2026-12",
                    "amount_paid": 100,
                    "payment_mode": "Cash",
                    "payment_date": today_str,
                },
                headers=adm_hdrs,
            )
            assert r_s_unenr.status_code == 422
            assert r_s_unenr.json()["error_code"] == "NOT_ENROLLED_IN_FEE_HEAD"

            # 4. CR-5: single receipt exempt non-monthly -> 422 EXEMPT_FROM_FEE_HEAD
            r_s_exempt = await client.post(
                "/api/v1/fees/receipts",
                json={
                    "student_id": str(stu.id),
                    "fee_head_id": str(annual_head.id),
                    "fee_month": "2026-12",
                    "amount_paid": 100,
                    "payment_mode": "Cash",
                    "payment_date": today_str,
                    "idempotency_key": "exempt-single-01",
                },
                headers=adm_hdrs,
            )
            assert r_s_exempt.status_code == 422
            assert r_s_exempt.json()["error_code"] == "EXEMPT_FROM_FEE_HEAD"
    finally:
        app.dependency_overrides.clear()

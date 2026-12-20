"""Adversarial security verification suite for ClassPulse v3.0.0 additions.

Covers the four v3.0.0 red-team attack surfaces:
1. Cross-Tenant IDOR / BOLA (fee_heads, student_fee_overrides, ledger, receipts)
2. RBAC & Privilege Escalation (operator/viewer/teacher/super_admin, school vs tuition scoping)
3. Financial Integrity, Mass Assignment & Input Abuse (restricted fields, bounds, idempotency replay)
4. Concurrency / Race Serialization on monthly non-Tuition overrides (Bus-Fee) & collected_by_head
"""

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
        self.executed_stmts: list[object] = []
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
        self.executed_stmts.append(stmt)
        if self._execute_fn is None:
            return _FakeResult()
        return self._execute_fn(stmt)


def _override_db(session: FakeSession) -> None:
    async def _gen() -> AsyncGenerator[FakeSession, None]:
        yield session

    app.dependency_overrides[get_db] = _gen


def _compile_sql(stmt) -> str:
    return str(stmt.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))


def _make_institute(*, institute_type: str = "school", name: str = "School A") -> Institute:
    now = datetime.now(timezone.utc)
    return Institute(
        id=uuid4(),
        institute_name=name,
        address="10 MG Road, Bengaluru",
        phone="+91-9876543210",
        upi_id="schoola@upi",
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
        full_name=f"V30 {role.title()}",
        email=f"v30.{role}.{uid.hex[:6]}@classpulse.local",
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


def _make_batch(*, institute_id, name: str = "Class 10A") -> Batch:
    now = datetime.now(timezone.utc)
    return Batch(
        id=uuid4(),
        institute_id=institute_id,
        batch_name=name,
        schedule_description="Morning",
        default_monthly_fee=Decimal("2000.00"),
        academic_year="2026-27",
        is_active=True,
        created_by=None,
        updated_by=None,
        created_at=now,
        updated_at=now,
    )


def _make_student(*, institute_id, batch_id) -> Student:
    now = datetime.now(timezone.utc)
    sid = uuid4()
    return Student(
        id=sid,
        institute_id=institute_id,
        student_code=f"STU-{sid.hex[:6].upper()}",
        full_name="Ananya Rao",
        batch_id=batch_id,
        parent_name="Suresh Rao",
        parent_whatsapp="9876543210",
        date_of_birth=date(2010, 8, 12),
        enrollment_date=date(2026, 4, 1),
        monthly_fee_amount=Decimal("2000.00"),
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
    name: str = "Bus Fee",
    default_amount: str = "800.00",
    is_monthly: bool = True,
    is_system_default: bool = False,
    is_active: bool = True,
) -> FeeHead:
    now = datetime.now(timezone.utc)
    return FeeHead(
        id=uuid4(),
        institute_id=institute_id,
        head_name=name,
        default_amount=Decimal(default_amount),
        is_monthly=is_monthly,
        is_system_default=is_system_default,
        is_active=is_active,
        created_by=None,
        updated_by=None,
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
# 1. Cross-Tenant IDOR / BOLA (fee_heads & student_fee_overrides)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_v30_cross_tenant_idor_fee_heads_overrides_ledger_and_receipts() -> None:
    """Institute A cannot read, mutate, or attach Institute B's fee_head_id, student_id, or override_id."""
    app.dependency_overrides.clear()
    inst_a = _make_institute(institute_type="school", name="School A")
    admin_a = _make_user("admin", institute_id=inst_a.id)
    batch_a = _make_batch(institute_id=inst_a.id)
    stu_a = _make_student(institute_id=inst_a.id, batch_id=batch_a.id)
    head_a = _make_fee_head(institute_id=inst_a.id, name="Bus Fee")

    foreign_inst_id = uuid4()
    foreign_head_id = uuid4()
    foreign_student_id = uuid4()
    foreign_override_id = uuid4()

    compiled_queries: list[str] = []

    def exec_fn(stmt):
        sql_lit = _compile_sql(stmt)
        compiled_queries.append(sql_lit)

        if "FROM users" in sql_lit and "users.id =" in sql_lit:
            return _FakeResult(value=admin_a)
        if "FROM institutes" in sql_lit:
            return _FakeResult(value=inst_a)
        if "FROM students" in sql_lit and str(inst_a.id) in sql_lit:
            if str(stu_a.id) in sql_lit:
                return _FakeResult(value=stu_a, rows=[(stu_a, batch_a.batch_name)])
            return _FakeResult(value=None, rows=[])
        if "FROM fee_heads" in sql_lit and str(inst_a.id) in sql_lit:
            if str(head_a.id) in sql_lit:
                return _FakeResult(value=head_a, rows=[head_a])
            return _FakeResult(value=None, rows=[])
        if "FROM student_fee_overrides" in sql_lit and str(inst_a.id) in sql_lit:
            return _FakeResult(value=None, rows=[])
        return _FakeResult(value=None, rows=[])

    session = FakeSession(execute_fn=exec_fn)
    _override_db(session)
    headers = _token_for(admin_a)

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # GET /fee-heads filters strictly by inst_a.id
            compiled_queries.clear()
            assert (await client.get("/api/v1/fee-heads", headers=headers)).status_code == 200
            assert any("fee_heads.institute_id" in q and str(inst_a.id) in q for q in compiled_queries)

            # POST /fee-heads ignores spoofed institute_id and scopes to admin_a.institute_id
            r_post_fh = await client.post(
                "/api/v1/fee-heads",
                json={
                    "head_name": "Computer Lab",
                    "default_amount": 500,
                    "is_monthly": False,
                    "institute_id": str(foreign_inst_id),
                },
                headers=headers,
            )
            assert r_post_fh.status_code == 201
            created_fh = next(o for o in session.added if isinstance(o, FeeHead))
            assert created_fh.institute_id == inst_a.id

            # PATCH foreign fee_head_id -> 404 FEE_HEAD_NOT_FOUND
            r_patch_fh = await client.patch(
                f"/api/v1/fee-heads/{foreign_head_id}",
                json={"default_amount": 999},
                headers=headers,
            )
            assert r_patch_fh.status_code == 404
            assert r_patch_fh.json()["error_code"] == "FEE_HEAD_NOT_FOUND"

            # POST /student-fee-overrides with foreign fee_head_id -> 404 FEE_HEAD_NOT_FOUND
            r_ov_bad_head = await client.post(
                "/api/v1/student-fee-overrides",
                json={
                    "student_id": str(stu_a.id),
                    "fee_head_id": str(foreign_head_id),
                    "amount": 800,
                    "effective_from": "2026-12-01",
                },
                headers=headers,
            )
            assert r_ov_bad_head.status_code == 404
            assert r_ov_bad_head.json()["error_code"] == "FEE_HEAD_NOT_FOUND"

            # POST /student-fee-overrides with foreign student_id -> 404 STUDENT_NOT_FOUND
            r_ov_bad_stu = await client.post(
                "/api/v1/student-fee-overrides",
                json={
                    "student_id": str(foreign_student_id),
                    "fee_head_id": str(head_a.id),
                    "amount": 800,
                    "effective_from": "2026-12-01",
                },
                headers=headers,
            )
            assert r_ov_bad_stu.status_code == 404
            assert r_ov_bad_stu.json()["error_code"] == "STUDENT_NOT_FOUND"

            # PATCH foreign override_id -> 404 OVERRIDE_NOT_FOUND
            r_ov_patch = await client.patch(
                f"/api/v1/student-fee-overrides/{foreign_override_id}",
                json={"amount": 1000},
                headers=headers,
            )
            assert r_ov_patch.status_code == 404
            assert r_ov_patch.json()["error_code"] == "OVERRIDE_NOT_FOUND"

            # GET /fees/ledger?fee_head_id=<foreign> -> 404 FEE_HEAD_NOT_FOUND
            r_ledger_bad = await client.get(
                f"/api/v1/fees/ledger?fee_month=2026-12&fee_head_id={foreign_head_id}",
                headers=headers,
            )
            assert r_ledger_bad.status_code == 404
            assert r_ledger_bad.json()["error_code"] == "FEE_HEAD_NOT_FOUND"

            # POST /fees/receipts with foreign fee_head_id -> 404 FEE_HEAD_NOT_FOUND
            r_rcpt_bad_head = await client.post(
                "/api/v1/fees/receipts",
                json={
                    "student_id": str(stu_a.id),
                    "fee_head_id": str(foreign_head_id),
                    "fee_month": "2026-12",
                    "amount_paid": 800,
                    "payment_mode": "UPI",
                    "payment_date": today_ist().isoformat(),
                },
                headers=headers,
            )
            assert r_rcpt_bad_head.status_code == 404
            assert r_rcpt_bad_head.json()["error_code"] == "FEE_HEAD_NOT_FOUND"

            # POST /fees/receipts with foreign student_id -> 404 STUDENT_NOT_FOUND
            r_rcpt_bad_stu = await client.post(
                "/api/v1/fees/receipts",
                json={
                    "student_id": str(foreign_student_id),
                    "fee_head_id": str(head_a.id),
                    "fee_month": "2026-12",
                    "amount_paid": 800,
                    "payment_mode": "UPI",
                    "payment_date": today_ist().isoformat(),
                },
                headers=headers,
            )
            assert r_rcpt_bad_stu.status_code == 404
            assert r_rcpt_bad_stu.json()["error_code"] == "STUDENT_NOT_FOUND"
    finally:
        app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# 2. RBAC & Privilege Escalation + School vs Tuition Scoping
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_v30_rbac_escalation_and_school_vs_tuition_isolation() -> None:
    """operator/viewer/teacher/super_admin blocked from fee_heads & overrides mutations; tuition mode locked."""
    app.dependency_overrides.clear()
    tuition_inst = _make_institute(institute_type="tuition", name="Tuition Co")
    tuition_admin = _make_user("admin", institute_id=tuition_inst.id)
    operator = _make_user("operator", institute_id=tuition_inst.id)
    viewer = _make_user("viewer", institute_id=tuition_inst.id)
    teacher_no_fee = _make_user("teacher", institute_id=tuition_inst.id, can_collect_fees=False)
    teacher_with_fee = _make_user("teacher", institute_id=tuition_inst.id, can_collect_fees=True)
    super_admin = _make_user("super_admin")

    current_actor = operator
    current_inst: Institute | None = tuition_inst

    def exec_fn(stmt):
        sql = str(stmt)
        if "FROM users" in sql:
            return _FakeResult(value=current_actor)
        if "FROM institutes" in sql:
            return _FakeResult(value=current_inst)
        return _FakeResult(value=None, rows=[])

    _override_db(FakeSession(execute_fn=exec_fn))
    some_id = uuid4()

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # 2a. operator, viewer, teacher (even with can_collect_fees=True), and super_admin get 403
            for actor, inst_obj in (
                (operator, tuition_inst),
                (viewer, tuition_inst),
                (teacher_with_fee, tuition_inst),
                (super_admin, None),
            ):
                current_actor = actor
                current_inst = inst_obj
                hdrs = _token_for(actor)

                calls = [
                    ("POST", "/api/v1/fee-heads", {"head_name": "Lab", "default_amount": 500, "is_monthly": False}),
                    ("PATCH", f"/api/v1/fee-heads/{some_id}", {"default_amount": 600}),
                    ("GET", "/api/v1/student-fee-overrides", None),
                    (
                        "POST",
                        "/api/v1/student-fee-overrides",
                        {
                            "student_id": str(some_id),
                            "fee_head_id": str(some_id),
                            "amount": 500,
                            "effective_from": "2026-12-01",
                        },
                    ),
                    ("PATCH", f"/api/v1/student-fee-overrides/{some_id}", {"amount": 700, "is_enrolled": False}),
                ]
                for method, path, body in calls:
                    resp = await client.request(method, path, json=body, headers=hdrs)
                    assert resp.status_code == 403, f"{actor.role} got {resp.status_code} on {method} {path}"
                    assert resp.json()["error_code"] == "FORBIDDEN"

            # 2b. teacher without can_collect_fees cannot read fee_heads or ledger -> 403 FORBIDDEN
            current_actor = teacher_no_fee
            current_inst = tuition_inst
            tn_hdrs = _token_for(teacher_no_fee)
            assert (await client.get("/api/v1/fee-heads", headers=tn_hdrs)).status_code == 403
            assert (await client.get("/api/v1/fees/ledger?fee_month=2026-12", headers=tn_hdrs)).status_code == 403

            # 2c. Tuition-mode admin cannot create configurable fee_heads (409 TUITION_MODE_ONLY)
            # and cannot escalate institute_type via super-admin route (403 FORBIDDEN) or settings PUT
            current_actor = tuition_admin
            current_inst = tuition_inst
            adm_hdrs = _token_for(tuition_admin)

            r_tuition = await client.post(
                "/api/v1/fee-heads",
                json={"head_name": "Bus Fee", "default_amount": 800, "is_monthly": True},
                headers=adm_hdrs,
            )
            assert r_tuition.status_code == 409
            assert r_tuition.json()["error_code"] == "TUITION_MODE_ONLY"

            r_type_esc = await client.patch(
                f"/api/v1/super-admin/institutes/{tuition_inst.id}/type",
                json={"institute_type": "school"},
                headers=adm_hdrs,
            )
            assert r_type_esc.status_code == 403

            r_settings_esc = await client.put(
                "/api/v1/settings/institute",
                json={
                    "institute_name": "Tuition Co",
                    "address": "10 MG Road",
                    "phone": "9876543210",
                    "upi_id": "tuition@upi",
                    "institute_type": "school",
                },
                headers=adm_hdrs,
            )
            assert r_settings_esc.status_code == 200
            assert tuition_inst.institute_type == "tuition"
    finally:
        app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# 3. Mass Assignment, Bounds Validation & Idempotency Key Replay
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_v30_mass_assignment_bounds_and_idempotency_replay() -> None:
    """Reject <=0/>2-decimal amounts & mid-month effective_from; ignore restricted fields; prevent double-posting."""
    app.dependency_overrides.clear()
    inst = _make_institute(institute_type="school", name="School B")
    admin = _make_user("admin", institute_id=inst.id)
    batch = _make_batch(institute_id=inst.id)
    stu = _make_student(institute_id=inst.id, batch_id=batch.id)

    sys_head = _make_fee_head(
        institute_id=inst.id,
        name="Tuition Fee",
        default_amount="2000.00",
        is_monthly=True,
        is_system_default=True,
    )
    bus_head = _make_fee_head(
        institute_id=inst.id,
        name="Bus Fee",
        default_amount="800.00",
        is_monthly=True,
        is_system_default=False,
    )
    exam_head = _make_fee_head(
        institute_id=inst.id,
        name="Exam Fee",
        default_amount="500.00",
        is_monthly=False,
        is_system_default=False,
    )
    bus_override = StudentFeeOverride(
        id=uuid4(),
        institute_id=inst.id,
        student_id=stu.id,
        fee_head_id=bus_head.id,
        is_enrolled=True,
        amount=Decimal("800.00"),
        effective_from=date(today_ist().year, today_ist().month, 1),
        created_by=admin.id,
        updated_by=admin.id,
    )

    stored_receipts: list[FeeReceipt] = []
    current_head = bus_head
    seq_counter = 200

    def exec_fn(stmt):
        nonlocal seq_counter
        sql = str(stmt)
        if "FROM users" in sql:
            return _FakeResult(value=admin)
        if "FROM institutes" in sql:
            return _FakeResult(value=inst)
        if "FROM batches" in sql:
            return _FakeResult(value=batch)
        if "FROM students" in sql:
            return _FakeResult(value=stu, rows=[stu])
        if "FROM fee_heads" in sql:
            return _FakeResult(value=current_head, rows=[sys_head, bus_head, exam_head])
        if "FROM student_fee_overrides" in sql:
            if "student_fee_overrides.id =" in sql:
                return _FakeResult(value=bus_override)
            return _FakeResult(value=bus_override)
        if "FROM fee_receipts" in sql:
            if "fee_receipts.idempotency_key =" in sql:
                for r in stored_receipts:
                    if r.idempotency_key and r.idempotency_key in _compile_sql(stmt):
                        return _FakeResult(value=r)
                return _FakeResult(value=None)
            return _FakeResult(rows=[r for r in stored_receipts if r.fee_head_id == current_head.id])
        if "nextval('receipt_no_seq')" in sql:
            seq_counter += 1
            return _FakeResult(value=seq_counter)
        return _FakeResult(value=None, rows=[])

    session = FakeSession(execute_fn=exec_fn)
    _override_db(session)
    headers = _token_for(admin)
    today_str = today_ist().isoformat()

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # 3a. Negative, zero, >1M, and >2-decimal default_amount & override amount rejected (422)
            for bad_amt in (-10, -0.01, 0, 1000000.01, "100.123"):
                assert (
                    await client.post(
                        "/api/v1/fee-heads",
                        json={"head_name": "Test Head", "default_amount": bad_amt, "is_monthly": True},
                        headers=headers,
                    )
                ).status_code == 422
                assert (
                    await client.post(
                        "/api/v1/student-fee-overrides",
                        json={
                            "student_id": str(stu.id),
                            "fee_head_id": str(bus_head.id),
                            "amount": bad_amt,
                            "effective_from": "2026-12-01",
                        },
                        headers=headers,
                    )
                ).status_code == 422

            # Mid-month effective_from rejected (422)
            assert (
                await client.post(
                    "/api/v1/student-fee-overrides",
                    json={
                        "student_id": str(stu.id),
                        "fee_head_id": str(bus_head.id),
                        "amount": 800,
                        "effective_from": "2026-12-15",
                    },
                    headers=headers,
                )
            ).status_code == 422

            # 3b. Mass assignment on fee_heads: is_system_default=True, institute_id, created_by ignored
            current_head = sys_head
            r_ma_fh = await client.post(
                "/api/v1/fee-heads",
                json={
                    "head_name": "Sports Fee",
                    "default_amount": 300,
                    "is_monthly": True,
                    "is_system_default": True,
                    "institute_id": str(uuid4()),
                    "created_by": str(uuid4()),
                },
                headers=headers,
            )
            assert r_ma_fh.status_code == 201
            assert r_ma_fh.json()["is_system_default"] is False
            assert r_ma_fh.json()["created_by"] == str(admin.id)

            # System Tuition Fee head cannot be deactivated -> 409 SYSTEM_FEE_HEAD_IMMUTABLE
            r_sys_deact = await client.patch(
                f"/api/v1/fee-heads/{sys_head.id}",
                json={"is_active": False, "is_system_default": False},
                headers=headers,
            )
            assert r_sys_deact.status_code == 409
            assert r_sys_deact.json()["error_code"] == "SYSTEM_FEE_HEAD_IMMUTABLE"
            assert sys_head.is_system_default is True

            # 3c. Mass assignment on overrides & receipts: effective_from on PATCH and amount_due/status on receipt ignored
            r_ov_patch = await client.patch(
                f"/api/v1/student-fee-overrides/{bus_override.id}",
                json={"amount": 900, "effective_from": "2026-12-18", "institute_id": str(uuid4())},
                headers=headers,
            )
            assert r_ov_patch.status_code == 200
            assert bus_override.effective_from == date(today_ist().year, today_ist().month, 1)
            assert bus_override.institute_id == inst.id

            # Reset bus_override to 800 for receipt test
            bus_override.amount = Decimal("800.00")
            current_head = bus_head

            # 3d. Idempotency replay on monthly fee head (Bus-Fee)
            bus_payload = {
                "student_id": str(stu.id),
                "fee_head_id": str(bus_head.id),
                "idempotency_key": "bus-idem-key-0001",
                "fee_month": "2026-12",
                "amount_paid": 800,
                "payment_mode": "UPI",
                "payment_date": today_str,
                "amount_due": 1,
                "status": "Voided",
                "institute_id": str(uuid4()),
            }
            r_bus_1 = await client.post("/api/v1/fees/receipts", json=bus_payload, headers=headers)
            assert r_bus_1.status_code == 201
            assert Decimal(str(r_bus_1.json()["amount_due"])) == Decimal("800.00")
            assert r_bus_1.json()["status"] == "Paid"
            stored_receipts.extend(o for o in session.added if isinstance(o, FeeReceipt))
            rcpt_count = len(stored_receipts)

            # Replay exact payload -> returns original receipt, zero new rows
            r_bus_replay = await client.post("/api/v1/fees/receipts", json=bus_payload, headers=headers)
            assert r_bus_replay.status_code == 200
            assert r_bus_replay.json()["id"] == r_bus_1.json()["id"]
            assert len([o for o in session.added if isinstance(o, FeeReceipt)]) == rcpt_count

            # Same idempotency_key with altered amount -> 409 IDEMPOTENCY_CONFLICT
            r_bus_conflict = await client.post(
                "/api/v1/fees/receipts",
                json={**bus_payload, "amount_paid": 500},
                headers=headers,
            )
            assert r_bus_conflict.status_code == 409
            assert r_bus_conflict.json()["error_code"] == "IDEMPOTENCY_CONFLICT"

            # 3e. Idempotency replay & mandatory key on non-monthly fee head (Exam Fee)
            current_head = exam_head
            r_exam_nokey = await client.post(
                "/api/v1/fees/receipts",
                json={
                    "student_id": str(stu.id),
                    "fee_head_id": str(exam_head.id),
                    "fee_month": "2026-12",
                    "amount_paid": 500,
                    "payment_mode": "Cash",
                    "payment_date": today_str,
                },
                headers=headers,
            )
            assert r_exam_nokey.status_code == 422
            assert r_exam_nokey.json()["error_code"] == "IDEMPOTENCY_KEY_REQUIRED"

            exam_payload = {
                "student_id": str(stu.id),
                "fee_head_id": str(exam_head.id),
                "idempotency_key": "exam-idem-key-0001",
                "fee_month": "2026-12",
                "amount_paid": 500,
                "payment_mode": "Cash",
                "payment_date": today_str,
            }
            r_exam_1 = await client.post("/api/v1/fees/receipts", json=exam_payload, headers=headers)
            assert r_exam_1.status_code == 201
            stored_receipts.extend(
                o for o in session.added if isinstance(o, FeeReceipt) and o not in stored_receipts
            )
            rcpt_count = len(stored_receipts)

            r_exam_replay = await client.post("/api/v1/fees/receipts", json=exam_payload, headers=headers)
            assert r_exam_replay.status_code == 200
            assert r_exam_replay.json()["id"] == r_exam_1.json()["id"]
            assert len([o for o in session.added if isinstance(o, FeeReceipt)]) == rcpt_count
    finally:
        app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# 4. Concurrency / Race Serialization on Monthly Non-Tuition Override (Bus-Fee)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_v30_concurrent_bus_fee_receipts_serialize_and_match_collected_by_head() -> None:
    """Receipts against Bus-Fee lock Student FOR UPDATE first, block overpay races, and total collected_by_head."""
    app.dependency_overrides.clear()
    inst = _make_institute(institute_type="school", name="School C")
    admin = _make_user("admin", institute_id=inst.id)
    batch = _make_batch(institute_id=inst.id)
    stu = _make_student(institute_id=inst.id, batch_id=batch.id)
    bus_head = _make_fee_head(
        institute_id=inst.id,
        name="Bus Fee",
        default_amount="800.00",
        is_monthly=True,
        is_system_default=False,
    )
    bus_ov = StudentFeeOverride(
        id=uuid4(),
        institute_id=inst.id,
        student_id=stu.id,
        fee_head_id=bus_head.id,
        is_enrolled=True,
        amount=Decimal("800.00"),
        effective_from=date(today_ist().year, today_ist().month, 1),
        created_by=admin.id,
        updated_by=admin.id,
    )

    receipts: list[FeeReceipt] = []
    student_locks: list[str] = []
    seq_no = 300

    def exec_fn(stmt):
        nonlocal seq_no
        sql_lit = _compile_sql(stmt)
        if "FROM students" in sql_lit and "FOR UPDATE" in sql_lit:
            student_locks.append(sql_lit)
        if "FROM users" in sql_lit:
            return _FakeResult(value=admin)
        if "FROM institutes" in sql_lit:
            return _FakeResult(value=inst)
        if "FROM batches" in sql_lit:
            if "count(" in sql_lit:
                return _FakeResult(value=1)
            return _FakeResult(value=batch, rows=[batch])
        if "FROM attendance" in sql_lit:
            return _FakeResult(rows=[])
        if "FROM non_billing_months" in sql_lit:
            return _FakeResult(rows=[])
        if "FROM student_fee_history" in sql_lit:
            return _FakeResult(rows=[])
        if "FROM students" in sql_lit:
            if "JOIN batches" in sql_lit:
                return _FakeResult(rows=[(stu, batch.batch_name)])
            return _FakeResult(value=stu, rows=[stu])
        if "FROM fee_heads" in sql_lit:
            if "fee_heads.id =" in sql_lit:
                return _FakeResult(value=bus_head)
            return _FakeResult(value=None, rows=[bus_head])
        if "FROM student_fee_overrides" in sql_lit:
            return _FakeResult(value=bus_ov, rows=[bus_ov])
        if "FROM fee_receipts" in sql_lit:
            if "fee_receipts.fee_month =" in sql_lit:
                return _FakeResult(rows=receipts)
            return _FakeResult(rows=[])
        if "nextval('receipt_no_seq')" in sql_lit:
            seq_no += 1
            return _FakeResult(value=seq_no)
        return _FakeResult(value=0, rows=[])

    session = FakeSession(execute_fn=exec_fn)
    _override_db(session)
    headers = _token_for(admin)
    today_str = today_ist().isoformat()

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # First installment: 500 of 800 -> Partial (remaining 300)
            r1 = await client.post(
                "/api/v1/fees/receipts",
                json={
                    "student_id": str(stu.id),
                    "fee_head_id": str(bus_head.id),
                    "fee_month": "2026-12",
                    "amount_paid": 500,
                    "payment_mode": "UPI",
                    "payment_date": today_str,
                },
                headers=headers,
            )
            assert r1.status_code == 201
            assert r1.json()["status"] == "Partial"
            assert Decimal(str(r1.json()["balance_remaining"])) == Decimal("300.00")
            receipts.extend(o for o in session.added if isinstance(o, FeeReceipt))

            # Concurrent second payment racing with full 500 (exceeds remaining 300) -> 400
            r_race_over = await client.post(
                "/api/v1/fees/receipts",
                json={
                    "student_id": str(stu.id),
                    "fee_head_id": str(bus_head.id),
                    "fee_month": "2026-12",
                    "amount_paid": 500,
                    "payment_mode": "Cash",
                    "payment_date": today_str,
                },
                headers=headers,
            )
            assert r_race_over.status_code == 400
            assert r_race_over.json()["error_code"] == "OVERPAYMENT_EXCEEDS_BALANCE"

            # Valid remaining 300 settles Bus-Fee -> 201 Paid (remaining 0.00)
            r2 = await client.post(
                "/api/v1/fees/receipts",
                json={
                    "student_id": str(stu.id),
                    "fee_head_id": str(bus_head.id),
                    "fee_month": "2026-12",
                    "amount_paid": 300,
                    "payment_mode": "Cash",
                    "payment_date": today_str,
                },
                headers=headers,
            )
            assert r2.status_code == 201
            assert r2.json()["status"] == "Paid"
            assert Decimal(str(r2.json()["balance_remaining"])) == Decimal("0.00")
            receipts.extend(o for o in session.added if isinstance(o, FeeReceipt) and o not in receipts)

            # Subsequent attempt blocked with 409 ALREADY_FULLY_PAID
            r_settled = await client.post(
                "/api/v1/fees/receipts",
                json={
                    "student_id": str(stu.id),
                    "fee_head_id": str(bus_head.id),
                    "fee_month": "2026-12",
                    "amount_paid": 100,
                    "payment_mode": "Cash",
                    "payment_date": today_str,
                },
                headers=headers,
            )
            assert r_settled.status_code == 409
            assert r_settled.json()["error_code"] == "ALREADY_FULLY_PAID"

            # Every receipt creation acquired Student row FOR UPDATE lock
            assert len(student_locks) == 4

            # Verify dashboard collected_by_head matches settled Bus Fee (800.00)
            r_dash = await client.get("/api/v1/dashboard/summary?fee_month=2026-12", headers=headers)
            assert r_dash.status_code == 200
            by_head = r_dash.json()["current_month_fees"]["collected_by_head"]
            assert len(by_head) == 1
            assert by_head[0]["head_name"] == "Bus Fee"
            assert Decimal(str(by_head[0]["total_collected"])) == Decimal("800.00")
    finally:
        app.dependency_overrides.clear()

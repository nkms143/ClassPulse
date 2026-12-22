"""Part A verification tests: M-1, M-2, M-3, M-4, Op-1, Op-2 (ClassPulse v3.1.0)."""

from collections.abc import AsyncGenerator
from datetime import date, datetime, timezone
from decimal import Decimal
import io
from unittest.mock import patch
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from pypdf import PdfReader
from sqlalchemy.dialects import postgresql

from app.core.database import get_db
from app.core.security import create_access_token, hash_password
from app.core.utils import today_ist
from app.main import app
from app.models.batch import Batch
from app.models.fee_head import FeeHead
from app.models.fee_receipt import FeeReceipt
from app.models.institute import Institute
from app.models.rollover import RolloverRun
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
        institute_name="Part A Academy",
        phone="9876543210",
        address="10 MG Road",
        upi_id="parta@upi",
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


def _make_batch(inst_id, name: str = "Class 5A", academic_year: str | None = "2026-27", fee: str = "1500.00") -> Batch:
    now = datetime.now(timezone.utc)
    return Batch(
        id=uuid4(),
        institute_id=inst_id,
        batch_name=name,
        schedule_description="Morning",
        default_monthly_fee=Decimal(fee),
        academic_year=academic_year,
        is_active=True,
        created_by=uuid4(),
        updated_by=uuid4(),
        created_at=now,
        updated_at=now,
    )


def _make_student(inst_id, batch_id, *, enrollment_date: date = date(2026, 4, 1), fee: str = "1500.00") -> Student:
    now = datetime.now(timezone.utc)
    sid = uuid4()
    return Student(
        id=sid,
        institute_id=inst_id,
        student_code=f"STU-{sid.hex[:5].upper()}",
        full_name="Aarav Mehta",
        batch_id=batch_id,
        parent_name="Raj Mehta",
        parent_whatsapp="9876543210",
        enrollment_date=enrollment_date,
        monthly_fee_amount=Decimal(fee),
        billing_cycle_day=5,
        status="Active",
        created_at=now,
        updated_at=now,
    )


@pytest.mark.asyncio
async def test_m1_m2_dashboard_excludes_zero_student_batches_and_guards_upi_and_overdue_metadata() -> None:
    """M-1 + M-2: 0-student batches excluded from unmarked_batches; teacher keeps assigned_classes; UPI guarded."""
    app.dependency_overrides.clear()
    inst = _make_inst("school")
    admin = _make_user(inst.id, "admin")
    operator = _make_user(inst.id, "operator")
    viewer = _make_user(inst.id, "viewer")
    teacher = _make_user(inst.id, "teacher", can_collect_fees=False)

    batch_with_stu = _make_batch(inst.id, "Class 5A", "2026-27")
    batch_empty = _make_batch(inst.id, "Class 5B (Empty)", "2026-27")
    stu = _make_student(inst.id, batch_with_stu.id, enrollment_date=date(2026, 4, 1))
    tuition_head = FeeHead(
        id=uuid4(),
        institute_id=inst.id,
        head_name="Tuition Fee",
        default_amount=Decimal("1500.00"),
        is_monthly=True,
        is_system_default=True,
        is_active=True,
        created_at=datetime.now(timezone.utc),
        updated_at=datetime.now(timezone.utc),
    )

    tca1 = TeacherClassAssignment(
        id=uuid4(),
        institute_id=inst.id,
        user_id=teacher.id,
        batch_id=batch_with_stu.id,
        is_primary=True,
        created_at=datetime.now(timezone.utc),
        updated_at=datetime.now(timezone.utc),
    )
    tca2 = TeacherClassAssignment(
        id=uuid4(),
        institute_id=inst.id,
        user_id=teacher.id,
        batch_id=batch_empty.id,
        is_primary=False,
        created_at=datetime.now(timezone.utc),
        updated_at=datetime.now(timezone.utc),
    )

    current_actor = admin

    def execute_fn(_stmt, sql: str):
        if "FROM users" in sql:
            return _FakeResult(value=current_actor)
        if "FROM institutes" in sql:
            return _FakeResult(value=inst)
        if "FROM students" in sql and "JOIN batches" in sql:
            return _FakeResult(rows=[(stu, batch_with_stu.batch_name, batch_with_stu.academic_year)])
        if "FROM students" in sql and "GROUP BY students.batch_id" in sql:
            return _FakeResult(rows=[(batch_with_stu.id, 1)])
        if "FROM batches" in sql:
            return _FakeResult(rows=[batch_with_stu, batch_empty])
        if "FROM fee_heads" in sql:
            return _FakeResult(rows=[tuition_head])
        if "FROM teacher_class_assignments" in sql:
            return _FakeResult(
                rows=[
                    (tca1, batch_with_stu.batch_name, batch_with_stu.academic_year),
                    (tca2, batch_empty.batch_name, batch_empty.academic_year),
                ]
            )
        return _FakeResult(rows=[])

    session = FakeSession(execute_fn)

    async def _override_db() -> AsyncGenerator[FakeSession, None]:
        yield session

    app.dependency_overrides[get_db] = _override_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            r_adm = await client.get("/api/v1/dashboard/summary?fee_month=2026-12", headers=_token_for(admin))
            assert r_adm.status_code == 200
            data_adm = r_adm.json()
            assert data_adm["institute_upi_id"] == "parta@upi"
            unmarked_ids = [b["batch_id"] for b in data_adm["today_attendance"]["unmarked_batches"]]
            assert str(batch_with_stu.id) in unmarked_ids
            assert str(batch_empty.id) not in unmarked_ids
            assert len(data_adm["overdue_students"]) >= 1
            od0 = data_adm["overdue_students"][0]
            assert od0["fee_head_id"] == str(tuition_head.id)
            assert od0["head_name"] == "Tuition Fee"
            assert od0["fee_head_name"] == "Tuition Fee"
            assert od0["is_monthly"] is True
            assert od0["academic_year"] is None
            assert od0["batch_academic_year"] == "2026-27"

            current_actor = operator
            r_op = await client.get("/api/v1/dashboard/summary?fee_month=2026-12", headers=_token_for(operator))
            assert r_op.status_code == 200
            assert r_op.json()["institute_upi_id"] == "parta@upi"

            current_actor = viewer
            r_view = await client.get("/api/v1/dashboard/summary?fee_month=2026-12", headers=_token_for(viewer))
            assert r_view.status_code == 200
            assert r_view.json()["institute_upi_id"] is None

            current_actor = teacher
            r_tch = await client.get("/api/v1/teacher/dashboard", headers=_token_for(teacher))
            assert r_tch.status_code == 200
            cls_list = r_tch.json()["assigned_classes"]
            assert len(cls_list) == 2
            assert {c["batch_id"]: c["active_student_count"] for c in cls_list} == {
                str(batch_with_stu.id): 1,
                str(batch_empty.id): 0,
            }
            assert all(c["batch_academic_year"] == "2026-27" for c in cls_list)
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_m3_reminder_link_supports_annual_bus_and_default_tuition_heads() -> None:
    """M-3: reminder-link works for Annual (Session: YYYY-YY), Bus-Fee, and default Tuition Fee."""
    app.dependency_overrides.clear()
    inst = _make_inst("school")
    admin = _make_user(inst.id, "admin")
    batch = _make_batch(inst.id, "Class 6", "2026-27", fee="0.00")
    stu = _make_student(inst.id, batch.id, fee="0.00")
    now = datetime.now(timezone.utc)
    tuition_head = FeeHead(
        id=uuid4(), institute_id=inst.id, head_name="Tuition Fee", default_amount=Decimal("1000.00"),
        is_monthly=True, is_system_default=True, is_active=True, created_at=now, updated_at=now,
    )
    annual_head = FeeHead(
        id=uuid4(), institute_id=inst.id, head_name="Annual Fee", default_amount=Decimal("50000.00"),
        is_monthly=False, is_system_default=False, is_active=True, created_at=now, updated_at=now,
    )
    bus_head = FeeHead(
        id=uuid4(), institute_id=inst.id, head_name="Bus-Fee", default_amount=Decimal("1200.00"),
        is_monthly=True, is_system_default=False, is_active=True, created_at=now, updated_at=now,
    )
    annual_ov = StudentFeeOverride(
        id=uuid4(), institute_id=inst.id, student_id=stu.id, fee_head_id=annual_head.id,
        is_enrolled=True, amount=Decimal("40000.00"), effective_from=date(2026, 6, 1),
        created_by=admin.id, updated_by=admin.id, created_at=now, updated_at=now,
    )
    bus_ov = StudentFeeOverride(
        id=uuid4(), institute_id=inst.id, student_id=stu.id, fee_head_id=bus_head.id,
        is_enrolled=True, amount=Decimal("1200.00"), effective_from=date(2026, 6, 1),
        created_by=admin.id, updated_by=admin.id, created_at=now, updated_at=now,
    )

    def execute_fn(_stmt, sql: str):
        if "FROM users" in sql:
            return _FakeResult(value=admin)
        if "FROM institutes" in sql:
            return _FakeResult(value=inst)
        if "FROM students" in sql:
            return _FakeResult(value=stu)
        if "FROM fee_heads" in sql:
            if str(annual_head.id) in sql:
                return _FakeResult(value=annual_head)
            if str(bus_head.id) in sql:
                return _FakeResult(value=bus_head)
            return _FakeResult(value=tuition_head)
        if "FROM student_fee_overrides" in sql:
            if str(annual_head.id) in sql:
                return _FakeResult(rows=[annual_ov])
            if str(bus_head.id) in sql:
                return _FakeResult(value=bus_ov)
            return _FakeResult(rows=[])
        if "FROM student_fee_history" in sql:
            return _FakeResult(rows=[])
        return _FakeResult(rows=[])

    session = FakeSession(execute_fn)

    async def _override_db() -> AsyncGenerator[FakeSession, None]:
        yield session

    app.dependency_overrides[get_db] = _override_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            r_ann = await client.get(
                f"/api/v1/fees/reminder-link?student_id={stu.id}&fee_month=2026-12&fee_head_id={annual_head.id}",
                headers=_token_for(admin),
            )
            assert r_ann.status_code == 200
            assert r_ann.json()["fee_head_name"] == "Annual Fee"
            assert "Session%3A+2026-27" in r_ann.json()["whatsapp_url"] or "Session%3A%202026-27" in r_ann.json()["whatsapp_url"]

            r_bus = await client.get(
                f"/api/v1/fees/reminder-link?student_id={stu.id}&fee_month=2026-12&fee_head_id={bus_head.id}",
                headers=_token_for(admin),
            )
            assert r_bus.status_code == 200
            assert r_bus.json()["fee_head_name"] == "Bus-Fee"

            # Default Tuition (omitted fee_head_id) for 0.00-tuition student -> 400
            r_tui = await client.get(
                f"/api/v1/fees/reminder-link?student_id={stu.id}&fee_month=2026-12",
                headers=_token_for(admin),
            )
            assert r_tui.status_code == 400

            # Default Tuition (omitted fee_head_id) for student with positive unpaid Tuition -> 200
            stu.monthly_fee_amount = Decimal("1500.00")
            r_tui_pos = await client.get(
                f"/api/v1/fees/reminder-link?student_id={stu.id}&fee_month=2026-12",
                headers=_token_for(admin),
            )
            assert r_tui_pos.status_code == 200
            assert r_tui_pos.json()["fee_head_name"] == "Tuition Fee"
            assert Decimal(str(r_tui_pos.json()["pending_amount"])) == Decimal("1500.00")
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_m4_op1_op2_academic_year_validation_lock_rollover_and_pdf_header() -> None:
    """M-4 + Op-1 + Op-2: consecutive year, school vs tuition, ACADEMIC_YEAR_LOCKED, API-008 alias, PDF header."""
    app.dependency_overrides.clear()
    inst = _make_inst("school")
    admin = _make_user(inst.id, "admin")
    legacy_batch = _make_batch(inst.id, "Legacy Null", None, fee="1000.00")
    locked_batch = _make_batch(inst.id, "Class 7", "2026-27", fee="1000.00")
    empty_batch = _make_batch(inst.id, "Class 8", "2026-27", fee="1000.00")
    stu = _make_student(inst.id, locked_batch.id, fee="1000.00")
    now = datetime.now(timezone.utc)
    tuition_head = FeeHead(
        id=uuid4(), institute_id=inst.id, head_name="Tuition Fee", default_amount=Decimal("1000.00"),
        is_monthly=True, is_system_default=True, is_active=True, created_at=now, updated_at=now,
    )
    rcpt = FeeReceipt(
        id=uuid4(), institute_id=inst.id, receipt_no="RCPT-202612-00001", student_id=stu.id,
        batch_id=locked_batch.id, fee_head_id=tuition_head.id, fee_month="2026-12",
        amount_due=Decimal("1000.00"), amount_paid=Decimal("1000.00"), discount_amount=Decimal("0.00"),
        payment_mode="Cash", payment_date=today_ist(), status="Paid",
        created_by=admin.id, updated_by=admin.id, created_at=now, updated_at=now,
    )

    def execute_fn(_stmt, sql: str):
        if "FROM users" in sql:
            return _FakeResult(value=admin)
        if "SELECT institutes.institute_type" in sql and "institutes.id," not in sql:
            return _FakeResult(value=inst.institute_type)
        if "FROM institutes" in sql:
            return _FakeResult(value=inst)
        if "FROM batches" in sql:
            if str(legacy_batch.id) in sql:
                return _FakeResult(value=legacy_batch)
            if str(locked_batch.id) in sql:
                return _FakeResult(value=locked_batch)
            if str(empty_batch.id) in sql:
                return _FakeResult(value=empty_batch)
            if "SELECT batches.id" in sql and "LEFT OUTER JOIN" not in sql:
                return _FakeResult(value=None)
            return _FakeResult(rows=[(locked_batch, 1)])
        if "FROM students" in sql:
            if str(locked_batch.id) in sql:
                return _FakeResult(value=stu.id)
            if str(stu.id) in sql:
                return _FakeResult(value=stu)
            return _FakeResult(value=None)
        if "FROM fee_receipts" in sql:
            if "JOIN students" in sql and "JOIN batches" in sql:
                return _FakeResult(value=(rcpt, stu, locked_batch))
            if "fee_receipts.id IN" in sql or str(rcpt.id) in sql:
                return _FakeResult(value=rcpt, rows=[rcpt])
            return _FakeResult(value=None, rows=[rcpt])
        if "FROM fee_heads" in sql:
            return _FakeResult(value=tuition_head, rows=[tuition_head])
        return _FakeResult(value=None, rows=[])

    session = FakeSession(execute_fn)

    async def _override_db() -> AsyncGenerator[FakeSession, None]:
        yield session

    app.dependency_overrides[get_db] = _override_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # 1. Non-consecutive academic_year -> 422
            r_bad_yr = await client.post(
                "/api/v1/batches",
                json={"batch_name": "Class 9", "default_monthly_fee": 1000, "academic_year": "2026-28"},
                headers=_token_for(admin),
            )
            assert r_bad_yr.status_code == 422

            # 2. School mode requires academic_year -> 422
            r_missing_yr = await client.post(
                "/api/v1/batches",
                json={"batch_name": "Class 9", "default_monthly_fee": 1000},
                headers=_token_for(admin),
            )
            assert r_missing_yr.status_code == 422

            # 3. Tuition mode allows optional academic_year (None)
            inst.institute_type = "tuition"
            r_tuition_ok = await client.post(
                "/api/v1/batches",
                json={"batch_name": "Evening Batch", "default_monthly_fee": 1000},
                headers=_token_for(admin),
            )
            assert r_tuition_ok.status_code == 201
            assert r_tuition_ok.json()["academic_year"] is None

            # 4. Updating unrelated field on legacy NULL batch in school mode succeeds
            inst.institute_type = "school"
            r_legacy_patch = await client.patch(
                f"/api/v1/batches/{legacy_batch.id}",
                json={"schedule_description": "Afternoon"},
                headers=_token_for(admin),
            )
            assert r_legacy_patch.status_code == 200

            # 5. Historical Cohort Lock -> 409 ACADEMIC_YEAR_LOCKED; empty batch -> 200
            r_locked = await client.patch(
                f"/api/v1/batches/{locked_batch.id}",
                json={"academic_year": "2027-28"},
                headers=_token_for(admin),
            )
            assert r_locked.status_code == 409
            assert r_locked.json()["error_code"] == "ACADEMIC_YEAR_LOCKED"

            r_empty = await client.patch(
                f"/api/v1/batches/{empty_batch.id}",
                json={"academic_year": "2027-28"},
                headers=_token_for(admin),
            )
            assert r_empty.status_code == 200
            assert r_empty.json()["academic_year"] == "2027-28"

            # 5b. School mode: PATCH academic_year null and blank string -> 422 on a batch with a year
            r_clear_null = await client.patch(
                f"/api/v1/batches/{empty_batch.id}",
                json={"academic_year": None},
                headers=_token_for(admin),
            )
            assert r_clear_null.status_code == 422

            r_clear_blank = await client.patch(
                f"/api/v1/batches/{empty_batch.id}",
                json={"academic_year": "   "},
                headers=_token_for(admin),
            )
            assert r_clear_blank.status_code == 422

            # 6. API-008 returns academic_year and batch_academic_year with the same value
            r_list = await client.get("/api/v1/batches", headers=_token_for(admin))
            assert r_list.status_code == 200
            b0 = r_list.json()["items"][0]
            assert b0["academic_year"] == b0["batch_academic_year"] == "2026-27"

            # 7. Single & Bulk PDF pass batch_academic_year when non-null and omit when NULL
            with patch(
                "app.services.fee_service.generate_fee_receipt_pdf",
                return_value=(b"%PDF-1.4\n", "x.pdf"),
            ) as mock_single_pdf:
                r_pdf1 = await client.get(
                    f"/api/v1/fees/receipts/{rcpt.id}/pdf", headers=_token_for(admin)
                )
                assert r_pdf1.status_code == 200
                assert mock_single_pdf.call_args.kwargs["batch_academic_year"] == "2026-27"

            with patch(
                "app.services.fee_service.generate_consolidated_fee_receipt_pdf",
                return_value=b"%PDF-1.4\n",
            ) as mock_bulk_pdf:
                r_pdf2 = await client.post(
                    "/api/v1/fees/receipts/bulk-pdf",
                    json={"receipt_ids": [str(rcpt.id)]},
                    headers=_token_for(admin),
                )
                assert r_pdf2.status_code == 200
                assert mock_bulk_pdf.call_args.kwargs["batch_academic_year"] == "2026-27"
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "ref_table",
    ["fee_receipts", "attendance", "exams", "student_promotions_from", "student_promotions_to"],
)
async def test_m4_academic_year_locked_for_each_referencing_table_and_unrelated_patch_200(
    ref_table: str,
) -> None:
    """M-4: ACADEMIC_YEAR_LOCKED 409 for each referencing table; unrelated PATCH remains 200."""
    app.dependency_overrides.clear()
    inst = _make_inst("school")
    admin = _make_user(inst.id, "admin")
    batch = _make_batch(inst.id, "Class 7B", "2026-27", fee="1000.00")
    ref_id = uuid4()

    def execute_fn(_stmt, sql: str):
        if "FROM users" in sql:
            return _FakeResult(value=admin)
        if "FROM institutes" in sql:
            return _FakeResult(value=inst)
        if "FROM batches" in sql:
            if str(batch.id) in sql:
                return _FakeResult(value=batch)
            return _FakeResult(value=None)
        if ref_table == "fee_receipts" and "FROM fee_receipts" in sql:
            return _FakeResult(value=ref_id)
        if ref_table == "attendance" and "FROM attendance" in sql:
            return _FakeResult(value=ref_id)
        if ref_table == "exams" and "FROM exams" in sql:
            return _FakeResult(value=ref_id)
        if ref_table in ("student_promotions_from", "student_promotions_to") and "FROM student_promotions" in sql:
            return _FakeResult(value=ref_id)
        return _FakeResult(value=None)

    session = FakeSession(execute_fn)

    async def _override_db() -> AsyncGenerator[FakeSession, None]:
        yield session

    app.dependency_overrides[get_db] = _override_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            r_lock = await client.patch(
                f"/api/v1/batches/{batch.id}",
                json={"academic_year": "2027-28"},
                headers=_token_for(admin),
            )
            assert r_lock.status_code == 409
            assert r_lock.json()["error_code"] == "ACADEMIC_YEAR_LOCKED"

            r_ok = await client.patch(
                f"/api/v1/batches/{batch.id}",
                json={"schedule_description": "Updated Schedule"},
                headers=_token_for(admin),
            )
            assert r_ok.status_code == 200
            assert r_ok.json()["schedule_description"] == "Updated Schedule"
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_op1_rollover_execute_keeps_batch_name_clean_without_year_suffix() -> None:
    """Op-1: rollover execute stores target year in batches.academic_year and leaves batch_name clean."""
    app.dependency_overrides.clear()
    inst = _make_inst("school")
    admin = _make_user(inst.id, "admin")
    src_batch = _make_batch(inst.id, "Class 7", "2026-27", fee="1500.00")
    stu = _make_student(inst.id, src_batch.id, fee="1500.00")

    def execute_fn(_stmt, sql: str):
        if "FROM users" in sql:
            return _FakeResult(value=admin)
        if "FROM institutes" in sql:
            return _FakeResult(value=inst)
        if "FROM rollover_runs" in sql:
            return _FakeResult(value=None)
        if "FROM batches" in sql:
            return _FakeResult(rows=[src_batch])
        if "FROM students" in sql:
            return _FakeResult(rows=[stu])
        if "FROM student_fee_history" in sql:
            return _FakeResult(rows=[])
        if "count(" in sql.lower():
            return _FakeResult(value=0)
        return _FakeResult(rows=[])

    session = FakeSession(execute_fn)

    async def _override_db() -> AsyncGenerator[FakeSession, None]:
        yield session

    app.dependency_overrides[get_db] = _override_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            r_exec = await client.post(
                "/api/v1/rollover/execute",
                json={
                    "from_academic_year": "2026-27",
                    "to_academic_year": "2027-28",
                    "first_billable_month": "2027-06",
                    "idempotency_key": "op1-clean-name-01",
                    "batch_mappings": [
                        {
                            "from_batch_id": str(src_batch.id),
                            "new_batch_name": "Class 8",
                            "new_default_monthly_fee": 1800,
                        }
                    ],
                    "student_actions": [
                        {
                            "student_id": str(stu.id),
                            "action": "promote",
                            "to_batch_id": None,
                            "new_monthly_fee_amount": 1800,
                        }
                    ],
                },
                headers=_token_for(admin),
            )
            assert r_exec.status_code == 200
            new_batches = [o for o in session.added if isinstance(o, Batch)]
            assert len(new_batches) == 1
            assert new_batches[0].batch_name == "Class 8"
            assert "(2027-28)" not in new_batches[0].batch_name
            assert new_batches[0].academic_year == "2027-28"
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_op2_real_single_and_bulk_pdf_academic_year_header_present_and_absent() -> None:
    """Op-2: real ReportLab single and bulk PDFs render 'Academic Year:' when set and omit when NULL."""
    app.dependency_overrides.clear()
    inst = _make_inst("school")
    admin = _make_user(inst.id, "admin")
    batch = _make_batch(inst.id, "Class 10A", "2026-27", fee="2000.00")
    stu = _make_student(inst.id, batch.id, fee="2000.00")
    now = datetime.now(timezone.utc)
    tuition_head = FeeHead(
        id=uuid4(), institute_id=inst.id, head_name="Tuition Fee", default_amount=Decimal("2000.00"),
        is_monthly=True, is_system_default=True, is_active=True, created_at=now, updated_at=now,
    )
    rcpt = FeeReceipt(
        id=uuid4(), institute_id=inst.id, receipt_no="RCPT-202612-00077", student_id=stu.id,
        batch_id=batch.id, fee_head_id=tuition_head.id, fee_month="2026-12",
        amount_due=Decimal("2000.00"), amount_paid=Decimal("2000.00"), discount_amount=Decimal("0.00"),
        payment_mode="Cash", payment_date=today_ist(), status="Paid",
        created_by=admin.id, updated_by=admin.id, created_at=now, updated_at=now,
    )

    def execute_fn(_stmt, sql: str):
        if "FROM users" in sql:
            return _FakeResult(value=admin, rows=[admin])
        if "FROM institutes" in sql:
            return _FakeResult(value=inst)
        if "FROM batches" in sql:
            return _FakeResult(value=batch)
        if "FROM students" in sql:
            return _FakeResult(value=stu)
        if "FROM fee_heads" in sql:
            return _FakeResult(value=tuition_head, rows=[tuition_head])
        if "FROM fee_receipts" in sql:
            if "JOIN students" in sql and "JOIN batches" in sql:
                return _FakeResult(value=(rcpt, stu, batch))
            return _FakeResult(rows=[rcpt])
        return _FakeResult(rows=[])

    session = FakeSession(execute_fn)

    async def _override_db() -> AsyncGenerator[FakeSession, None]:
        yield session

    app.dependency_overrides[get_db] = _override_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # 1. With academic_year = "2026-27"
            r_s1 = await client.get(f"/api/v1/fees/receipts/{rcpt.id}/pdf", headers=_token_for(admin))
            assert r_s1.status_code == 200
            txt_s1 = "\n".join(p.extract_text() or "" for p in PdfReader(io.BytesIO(r_s1.content)).pages)
            assert "Academic Year:" in txt_s1
            assert "2026-27" in txt_s1

            r_b1 = await client.post(
                "/api/v1/fees/receipts/bulk-pdf",
                json={"receipt_ids": [str(rcpt.id)]},
                headers=_token_for(admin),
            )
            assert r_b1.status_code == 200
            txt_b1 = "\n".join(p.extract_text() or "" for p in PdfReader(io.BytesIO(r_b1.content)).pages)
            assert "Academic Year:" in txt_b1
            assert "2026-27" in txt_b1

            # 2. With academic_year = None
            batch.academic_year = None
            r_s2 = await client.get(f"/api/v1/fees/receipts/{rcpt.id}/pdf", headers=_token_for(admin))
            assert r_s2.status_code == 200
            txt_s2 = "\n".join(p.extract_text() or "" for p in PdfReader(io.BytesIO(r_s2.content)).pages)
            assert "Academic Year:" not in txt_s2

            r_b2 = await client.post(
                "/api/v1/fees/receipts/bulk-pdf",
                json={"receipt_ids": [str(rcpt.id)]},
                headers=_token_for(admin),
            )
            assert r_b2.status_code == 200
            txt_b2 = "\n".join(p.extract_text() or "" for p in PdfReader(io.BytesIO(r_b2.content)).pages)
            assert "Academic Year:" not in txt_b2
    finally:
        app.dependency_overrides.clear()

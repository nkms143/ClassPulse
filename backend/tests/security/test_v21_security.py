"""Adversarial security verification suite for ClassPulse v2.1.0 additions.

Covers the four v2.1.0 red-team audit pillars:
1. IDOR & Multi-Tenant Isolation (exam_id, exam_scores, alert-sent, prior-dues, birthdays, messages/recipients)
2. Rebate & Payment Math Abuse (negative/sub-cent discount_amount, overpayment, cumulative balance overflow)
3. Exam Marks RBAC & Bounds (viewer 403, super_admin 403, unauthenticated 401, marks bounds, batch mismatch)
4. Input & URL Injection (discount_reason, remarks, exam_name, PDF output, WhatsApp wa.me deep-link encoding)
"""

from collections.abc import AsyncGenerator
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.dialects import postgresql

from app.core.database import get_db
from app.core.security import create_access_token, hash_password
from app.core.utils import build_whatsapp_url, today_ist
from app.main import app
from app.models.exam import Exam
from app.models.exam_score import ExamScore
from app.models.fee_receipt import FeeReceipt
from app.models.institute import Institute
from app.models.student import Student
from app.models.user import User
from app.services.pdf_service import generate_fee_receipt_pdf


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


def _make_institute(
    *,
    plan_status: str = "Active",
    is_active: bool = True,
    trial_ends_at: datetime | None = None,
) -> Institute:
    now = datetime.now(timezone.utc)
    return Institute(
        id=uuid4(),
        institute_name="Tenant A Coaching",
        address="10 MG Road, Bengaluru",
        phone="+91-9876543210",
        upi_id="tenanta@upi",
        plan_status=plan_status,
        trial_ends_at=trial_ends_at,
        is_active=is_active,
        created_by=None,
        updated_by=None,
        created_at=now,
        updated_at=now,
    )


def _make_user(role: str, institute_id=None, is_active: bool = True) -> User:
    now = datetime.now(timezone.utc)
    uid = uuid4()
    resolved_inst = None if role == "super_admin" else (institute_id or uuid4())
    return User(
        id=uid,
        institute_id=resolved_inst,
        full_name=f"V21 {role.title()}",
        email=f"v21.{role}.{uid.hex[:6]}@classpulse.local",
        password_hash=hash_password("StrongPass@123"),
        role=role,
        is_active=is_active,
        token_version=1,
        created_by=None,
        updated_by=None,
        created_at=now,
        updated_at=now,
    )


def _make_student(*, institute_id, batch_id, fee_amount: str = "2000.00") -> Student:
    now = datetime.now(timezone.utc)
    sid = uuid4()
    return Student(
        id=sid,
        institute_id=institute_id,
        student_code=f"STU-{sid.hex[:6].upper()}",
        full_name="Aarav Sharma",
        batch_id=batch_id,
        parent_name="Rajesh Sharma",
        parent_whatsapp="9876543210",
        date_of_birth=date(2009, 5, 14),
        enrollment_date=date(2026, 1, 5),
        monthly_fee_amount=Decimal(fee_amount),
        status="Active",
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
# 1. IDOR & Tenant Isolation on v2.1.0 endpoints
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_v21_cross_tenant_idor_and_sql_institute_scoping() -> None:
    """Institute A cannot read or mutate Institute B's v2.1.0 records, and queries filter by institute_id."""
    app.dependency_overrides.clear()
    inst_a = _make_institute()
    admin_a = _make_user("admin", institute_id=inst_a.id)

    inst_b_id = uuid4()
    foreign_batch_id = uuid4()
    foreign_exam_id = uuid4()
    foreign_student_id = uuid4()

    own_batch = SimpleNamespace(
        id=uuid4(),
        institute_id=inst_a.id,
        batch_name="Physics A",
        academic_year="2026-2027",
        default_monthly_fee=Decimal("2000.00"),
    )
    own_exam = Exam(
        id=uuid4(),
        institute_id=inst_a.id,
        batch_id=own_batch.id,
        exam_name="Own Unit Test",
        exam_date=date(2026, 12, 10),
        max_marks=Decimal("100.00"),
        created_by=admin_a.id,
    )

    compiled_queries: list[str] = []

    def exec_fn(stmt):
        sql_lit = _compile_sql(stmt)
        compiled_queries.append(sql_lit)

        if "FROM users" in sql_lit and "users.id =" in sql_lit:
            return _FakeResult(value=admin_a)
        if "FROM institutes" in sql_lit:
            return _FakeResult(value=inst_a)

        # Own exam lookup returns own_exam only when queried with own_exam.id and inst_a.id
        if "FROM exams" in sql_lit and str(own_exam.id) in sql_lit and str(inst_a.id) in sql_lit:
            if "JOIN batches" in sql_lit:
                return _FakeResult(value=(own_exam, own_batch.batch_name))
            return _FakeResult(value=own_exam)

        if "count(" in sql_lit:
            return _FakeResult(value=0, rows=[])

        # Simulate PostgreSQL enforcing `institute_id = inst_a.id`: foreign IDs never match
        return _FakeResult(value=None, rows=[])

    session = FakeSession(execute_fn=exec_fn)
    _override_db(session)
    headers = _token_for(admin_a)

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # Foreign exam scores read -> 404
            r_scores = await client.get(f"/api/v1/exams/{foreign_exam_id}/scores", headers=headers)
            assert r_scores.status_code == 404
            assert r_scores.json()["error_code"] == "EXAM_NOT_FOUND"

            # Foreign exam scores bulk write -> 404
            r_bulk_foreign_exam = await client.put(
                f"/api/v1/exams/{foreign_exam_id}/scores/bulk",
                json={"scores": [{"student_id": str(foreign_student_id), "marks_obtained": 50, "is_absent": False}]},
                headers=headers,
            )
            assert r_bulk_foreign_exam.status_code == 404
            assert r_bulk_foreign_exam.json()["error_code"] == "EXAM_NOT_FOUND"

            # Own exam, but foreign student_id injected into bulk scores -> 404
            r_bulk_foreign_stu = await client.put(
                f"/api/v1/exams/{own_exam.id}/scores/bulk",
                json={"scores": [{"student_id": str(foreign_student_id), "marks_obtained": 50, "is_absent": False}]},
                headers=headers,
            )
            assert r_bulk_foreign_stu.status_code == 404
            assert r_bulk_foreign_stu.json()["error_code"] == "STUDENT_NOT_FOUND"

            # Foreign exam/student alert-sent mutation -> 404
            r_alert_foreign_exam = await client.patch(
                f"/api/v1/exams/{foreign_exam_id}/scores/{foreign_student_id}/alert-sent",
                headers=headers,
            )
            assert r_alert_foreign_exam.status_code == 404
            assert r_alert_foreign_exam.json()["error_code"] == "EXAM_NOT_FOUND"

            r_alert_foreign_stu = await client.patch(
                f"/api/v1/exams/{own_exam.id}/scores/{foreign_student_id}/alert-sent",
                headers=headers,
            )
            assert r_alert_foreign_stu.status_code == 404
            assert r_alert_foreign_stu.json()["error_code"] == "EXAM_SCORE_NOT_FOUND"

            # Create exam against foreign batch_id -> 404
            r_create_foreign_batch = await client.post(
                "/api/v1/exams",
                json={
                    "batch_id": str(foreign_batch_id),
                    "exam_name": "Cross Tenant Test",
                    "exam_date": "2026-12-10",
                    "max_marks": 100,
                },
                headers=headers,
            )
            assert r_create_foreign_batch.status_code == 404
            assert r_create_foreign_batch.json()["error_code"] == "BATCH_NOT_FOUND"

            # List exams with foreign batch_id returns empty items (no existence oracle/leak)
            r_list_exams = await client.get(f"/api/v1/exams?batch_id={foreign_batch_id}", headers=headers)
            assert r_list_exams.status_code == 200
            assert r_list_exams.json()["items"] == []
            assert r_list_exams.json()["total"] == 0

            # Prior dues with foreign batch_id -> 404
            r_prior_foreign = await client.get(
                f"/api/v1/fees/prior-dues?before_month=2026-12&batch_id={foreign_batch_id}",
                headers=headers,
            )
            assert r_prior_foreign.status_code == 404
            assert r_prior_foreign.json()["error_code"] == "BATCH_NOT_FOUND"

            # Unfiltered prior-dues, birthdays, and messages/recipients queries must bind inst_a.id
            compiled_queries.clear()
            assert (await client.get("/api/v1/fees/prior-dues?before_month=2026-12", headers=headers)).status_code == 200
            assert any(
                "students.institute_id" in q and str(inst_a.id) in q and str(inst_b_id) not in q
                for q in compiled_queries
            )

            compiled_queries.clear()
            assert (await client.get("/api/v1/students/birthdays?days_ahead=7", headers=headers)).status_code == 200
            assert any("students.institute_id" in q and str(inst_a.id) in q for q in compiled_queries)

            compiled_queries.clear()
            r_msg_foreign = await client.get(
                f"/api/v1/messages/recipients?batch_id={foreign_batch_id}",
                headers=headers,
            )
            assert r_msg_foreign.status_code == 404
            assert r_msg_foreign.json()["error_code"] == "BATCH_NOT_FOUND"

            compiled_queries.clear()
            assert (await client.get("/api/v1/messages/recipients", headers=headers)).status_code == 200
            assert any("students.institute_id" in q and str(inst_a.id) in q for q in compiled_queries)
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_v21_super_admin_and_suspended_tenant_blocked() -> None:
    """super_admin cannot access tenant-scoped v2.1.0 endpoints; suspended institutes are locked out."""
    app.dependency_overrides.clear()
    super_admin = _make_user("super_admin")
    suspended_inst = _make_institute(plan_status="Suspended", is_active=False)
    suspended_admin = _make_user("admin", institute_id=suspended_inst.id)

    current_actor = super_admin
    current_inst = None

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
            for actor, inst_obj, expected_code in (
                (super_admin, None, "FORBIDDEN"),
                (suspended_admin, suspended_inst, "INSTITUTE_SUSPENDED"),
            ):
                current_actor = actor
                current_inst = inst_obj
                hdrs = _token_for(actor)

                endpoints = [
                    ("GET", "/api/v1/exams", None),
                    ("POST", "/api/v1/exams", {"batch_id": str(some_id), "exam_name": "T", "exam_date": "2026-12-10", "max_marks": 50}),
                    ("GET", f"/api/v1/exams/{some_id}/scores", None),
                    ("PUT", f"/api/v1/exams/{some_id}/scores/bulk", {"scores": [{"student_id": str(some_id), "marks_obtained": 10, "is_absent": False}]}),
                    ("PATCH", f"/api/v1/exams/{some_id}/scores/{some_id}/alert-sent", None),
                    ("GET", "/api/v1/fees/prior-dues?before_month=2026-12", None),
                    ("GET", "/api/v1/students/birthdays?days_ahead=7", None),
                    ("GET", "/api/v1/messages/recipients", None),
                ]
                for method, path, body in endpoints:
                    resp = await client.request(method, path, json=body, headers=hdrs)
                    assert resp.status_code == 403, f"{actor.role} on {method} {path} returned {resp.status_code}"
                    assert resp.json()["error_code"] == expected_code
    finally:
        app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# 2. Rebate & Payment Math Abuse
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_v21_fee_discount_and_payment_math_abuse() -> None:
    """Negative discounts, >2 decimal places, overpayments, cumulative rebate overflows, and paid retries fail cleanly."""
    app.dependency_overrides.clear()
    inst = _make_institute()
    admin = _make_user("admin", institute_id=inst.id)
    batch = SimpleNamespace(
        id=uuid4(),
        institute_id=inst.id,
        batch_name="Batch Math",
        academic_year="2026-2027",
        default_monthly_fee=Decimal("2000.00"),
    )
    stu = _make_student(institute_id=inst.id, batch_id=batch.id, fee_amount="2000.00")
    existing_receipts: list[FeeReceipt] = []

    def exec_fn(stmt):
        sql = str(stmt)
        if "FROM users" in sql:
            return _FakeResult(value=admin)
        if "FROM institutes" in sql:
            return _FakeResult(value=inst)
        if "FROM students" in sql:
            return _FakeResult(value=stu)
        if "FROM batches" in sql:
            return _FakeResult(value=batch)
        if "FROM fee_receipts" in sql:
            return _FakeResult(rows=existing_receipts)
        if "nextval('receipt_no_seq')" in sql:
            return _FakeResult(value=101)
        return _FakeResult(rows=[])

    session = FakeSession(execute_fn=exec_fn)
    _override_db(session)
    headers = _token_for(admin)
    today_str = today_ist().isoformat()

    try:
        with patch("app.services.fee_service.generate_fee_receipt_pdf", return_value=(b"%PDF-1.4", "receipt.pdf")):
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                # 2a. Negative discount_amount -> 422
                for bad_discount in (-1, -0.01, -500.50):
                    r = await client.post(
                        "/api/v1/fees/receipts",
                        json={
                            "student_id": str(stu.id),
                            "fee_month": "2026-12",
                            "amount_paid": 1000,
                            "discount_amount": bad_discount,
                            "payment_mode": "UPI",
                            "payment_date": today_str,
                        },
                        headers=headers,
                    )
                    assert r.status_code == 422

                # 2b. Sub-cent (>2 decimal places) discount_amount and amount_paid -> 422
                for field, bad_val in (
                    ("discount_amount", "10.123"),
                    ("discount_amount", "0.001"),
                    ("amount_paid", "500.999"),
                ):
                    payload = {
                        "student_id": str(stu.id),
                        "fee_month": "2026-12",
                        "amount_paid": 500,
                        "discount_amount": 0,
                        "payment_mode": "Cash",
                        "payment_date": today_str,
                    }
                    payload[field] = bad_val
                    r = await client.post("/api/v1/fees/receipts", json=payload, headers=headers)
                    assert r.status_code == 422

                # 2c. Combined amount_paid + discount_amount exceeds amount_due (1500 + 600 > 2000) -> 400
                r_over = await client.post(
                    "/api/v1/fees/receipts",
                    json={
                        "student_id": str(stu.id),
                        "fee_month": "2026-12",
                        "amount_paid": 1500,
                        "discount_amount": 600,
                        "discount_reason": "Sibling rebate",
                        "payment_mode": "UPI",
                        "payment_date": today_str,
                    },
                    headers=headers,
                )
                assert r_over.status_code == 400
                assert r_over.json()["error_code"] == "OVERPAYMENT_EXCEEDS_BALANCE"

                # 2d. Valid partial payment + discount (800 + 400 = 1200 of 2000) -> 201 Partial
                r_part = await client.post(
                    "/api/v1/fees/receipts",
                    json={
                        "student_id": str(stu.id),
                        "fee_month": "2026-12",
                        "amount_paid": 800,
                        "discount_amount": 400,
                        "discount_reason": "First installment rebate",
                        "payment_mode": "Cash",
                        "payment_date": today_str,
                    },
                    headers=headers,
                )
                assert r_part.status_code == 201
                assert r_part.json()["status"] == "Partial"
                assert Decimal(str(r_part.json()["balance_remaining"])) == Decimal("800.00")

                existing_receipts.append(next(o for o in session.added if isinstance(o, FeeReceipt)))

                # 2e. Cumulative second installment + discount overflows remaining 800 (500 + 300.01 = 800.01 > 800) -> 400
                r_cum_over = await client.post(
                    "/api/v1/fees/receipts",
                    json={
                        "student_id": str(stu.id),
                        "fee_month": "2026-12",
                        "amount_paid": 500,
                        "discount_amount": "300.01",
                        "payment_mode": "UPI",
                        "payment_date": today_str,
                    },
                    headers=headers,
                )
                assert r_cum_over.status_code == 400
                assert r_cum_over.json()["error_code"] == "OVERPAYMENT_EXCEEDS_BALANCE"

                # 2f. Exact remaining settlement (500 + 300 = 800) -> 201 Paid
                r_settle = await client.post(
                    "/api/v1/fees/receipts",
                    json={
                        "student_id": str(stu.id),
                        "fee_month": "2026-12",
                        "amount_paid": 500,
                        "discount_amount": 300,
                        "payment_mode": "UPI",
                        "payment_date": today_str,
                    },
                    headers=headers,
                )
                assert r_settle.status_code == 201
                assert r_settle.json()["status"] == "Paid"
                assert Decimal(str(r_settle.json()["balance_remaining"])) == Decimal("0.00")

                existing_receipts.extend(
                    o for o in session.added if isinstance(o, FeeReceipt) and o not in existing_receipts
                )

                # 2g. Further payment after full settlement -> 409 ALREADY_FULLY_PAID
                r_post = await client.post(
                    "/api/v1/fees/receipts",
                    json={
                        "student_id": str(stu.id),
                        "fee_month": "2026-12",
                        "amount_paid": 1,
                        "discount_amount": 0,
                        "payment_mode": "Cash",
                        "payment_date": today_str,
                    },
                    headers=headers,
                )
                assert r_post.status_code == 409
                assert r_post.json()["error_code"] == "ALREADY_FULLY_PAID"
    finally:
        app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# 3. Exam Marks RBAC & Bounds
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_v21_exam_rbac_viewer_blocked_and_bounds_enforced() -> None:
    """viewer gets 403 on exam mutations; negative/fractional-subcent/over-max marks and wrong-batch students fail."""
    app.dependency_overrides.clear()
    inst = _make_institute()
    viewer = _make_user("viewer", institute_id=inst.id)
    operator = _make_user("operator", institute_id=inst.id)

    batch_a = SimpleNamespace(id=uuid4(), institute_id=inst.id, batch_name="Batch A")
    batch_b = SimpleNamespace(id=uuid4(), institute_id=inst.id, batch_name="Batch B")
    stu_in_b = _make_student(institute_id=inst.id, batch_id=batch_b.id)
    stu_in_a = _make_student(institute_id=inst.id, batch_id=batch_a.id)

    exam = Exam(
        id=uuid4(),
        institute_id=inst.id,
        batch_id=batch_a.id,
        exam_name="Physics Mid-Term",
        exam_date=date(2026, 12, 10),
        max_marks=Decimal("75.00"),
        created_by=operator.id,
    )

    current_actor = viewer
    student_lookup = stu_in_a

    def exec_fn(stmt):
        sql = str(stmt)
        if "FROM users" in sql:
            return _FakeResult(value=current_actor)
        if "FROM institutes" in sql:
            return _FakeResult(value=inst)
        if "FROM exams" in sql:
            return _FakeResult(value=exam)
        if "FROM students" in sql:
            return _FakeResult(rows=[student_lookup])
        if "FROM exam_scores" in sql:
            return _FakeResult(rows=[])
        return _FakeResult(rows=[])

    _override_db(FakeSession(execute_fn=exec_fn))

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # Unauthenticated -> 401
            assert (await client.post("/api/v1/exams", json={})).status_code == 401
            assert (await client.put(f"/api/v1/exams/{exam.id}/scores/bulk", json={"scores": []})).status_code == 401
            assert (
                await client.patch(f"/api/v1/exams/{exam.id}/scores/{stu_in_a.id}/alert-sent")
            ).status_code == 401

            # Viewer RBAC -> 403 on POST /exams, PUT /scores/bulk, PATCH /alert-sent
            viewer_hdrs = _token_for(viewer)
            r_v_create = await client.post(
                "/api/v1/exams",
                json={
                    "batch_id": str(batch_a.id),
                    "exam_name": "Unauthorized Exam",
                    "exam_date": "2026-12-10",
                    "max_marks": 100,
                },
                headers=viewer_hdrs,
            )
            assert r_v_create.status_code == 403
            assert r_v_create.json()["error_code"] == "FORBIDDEN"

            r_v_bulk = await client.put(
                f"/api/v1/exams/{exam.id}/scores/bulk",
                json={"scores": [{"student_id": str(stu_in_a.id), "marks_obtained": 60, "is_absent": False}]},
                headers=viewer_hdrs,
            )
            assert r_v_bulk.status_code == 403
            assert r_v_bulk.json()["error_code"] == "FORBIDDEN"

            r_v_alert = await client.patch(
                f"/api/v1/exams/{exam.id}/scores/{stu_in_a.id}/alert-sent",
                headers=viewer_hdrs,
            )
            assert r_v_alert.status_code == 403
            assert r_v_alert.json()["error_code"] == "FORBIDDEN"

            # Operator: bounds validation on exam creation & marks_obtained
            current_actor = operator
            op_hdrs = _token_for(operator)

            for bad_max in (0, -10, "10.123", 10000.01):
                r_bad_exam = await client.post(
                    "/api/v1/exams",
                    json={
                        "batch_id": str(batch_a.id),
                        "exam_name": "Bad Bounds Test",
                        "exam_date": "2026-12-10",
                        "max_marks": bad_max,
                    },
                    headers=op_hdrs,
                )
                assert r_bad_exam.status_code == 422

            for bad_marks in (-0.01, -5, "45.678", 10000.01):
                r_bad_marks = await client.put(
                    f"/api/v1/exams/{exam.id}/scores/bulk",
                    json={
                        "scores": [
                            {
                                "student_id": str(stu_in_a.id),
                                "marks_obtained": bad_marks,
                                "is_absent": False,
                            }
                        ]
                    },
                    headers=op_hdrs,
                )
                assert r_bad_marks.status_code == 422

            # marks_obtained > exam.max_marks (75.01 > 75.00) -> 400 MARKS_EXCEED_MAX_MARKS
            r_exceed = await client.put(
                f"/api/v1/exams/{exam.id}/scores/bulk",
                json={
                    "scores": [
                        {
                            "student_id": str(stu_in_a.id),
                            "marks_obtained": "75.01",
                            "is_absent": False,
                        }
                    ]
                },
                headers=op_hdrs,
            )
            assert r_exceed.status_code == 400
            assert r_exceed.json()["error_code"] == "MARKS_EXCEED_MAX_MARKS"

            # Student belonging to a different batch -> 400 STUDENT_BATCH_MISMATCH
            student_lookup = stu_in_b
            r_mismatch = await client.put(
                f"/api/v1/exams/{exam.id}/scores/bulk",
                json={
                    "scores": [
                        {
                            "student_id": str(stu_in_b.id),
                            "marks_obtained": 50,
                            "is_absent": False,
                        }
                    ]
                },
                headers=op_hdrs,
            )
            assert r_mismatch.status_code == 400
            assert r_mismatch.json()["error_code"] == "STUDENT_BATCH_MISMATCH"
    finally:
        app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# 4. Input & URL Injection (discount_reason, remarks, exam_name, wa.me)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_v21_input_sanitization_pdf_and_whatsapp_url_encoding(tmp_path) -> None:
    """Payloads in exam_name, remarks, and discount_reason are safely normalized, PDF-rendered, and URL-encoded."""
    app.dependency_overrides.clear()
    inst = _make_institute()
    operator = _make_user("operator", institute_id=inst.id)
    batch = SimpleNamespace(id=uuid4(), institute_id=inst.id, batch_name="Batch & Co", is_active=True)
    stu = _make_student(institute_id=inst.id, batch_id=batch.id)
    stu.full_name = "Aarav & <script>alert(1)</script>"
    stu.parent_name = "Rajesh ?foo=bar#frag"

    injected_exam_name = "Unit Test & Eval ?x=1#frag <img src=x onerror=alert(1)> =1+1\nLine2"
    injected_remarks = "Topper & <script>alert(1)</script> ?admin=true#pwn\r\nNext"
    injected_discount_reason = "Sibling & <script>alert(1)</script> ?redirect=evil.test =cmd|'/C calc'!A0"

    exam = Exam(
        id=uuid4(),
        institute_id=inst.id,
        batch_id=batch.id,
        exam_name=injected_exam_name,
        exam_date=date(2026, 12, 10),
        max_marks=Decimal("100.00"),
        created_by=operator.id,
    )
    score = ExamScore(
        id=uuid4(),
        institute_id=inst.id,
        exam_id=exam.id,
        student_id=stu.id,
        marks_obtained=Decimal("92.50"),
        is_absent=False,
        remarks=injected_remarks,
        alert_sent=False,
    )

    def exec_fn(stmt):
        sql = str(stmt)
        if "FROM users" in sql:
            return _FakeResult(value=operator)
        if "FROM institutes" in sql:
            return _FakeResult(value=inst)
        if "FROM batches" in sql:
            return _FakeResult(value=batch)
        if "FROM exams" in sql:
            return _FakeResult(value=exam)
        if "FROM students" in sql:
            if "students.id IN" in sql:
                return _FakeResult(rows=[stu])
            return _FakeResult(value=stu)
        if "FROM exam_scores" in sql:
            return _FakeResult(value=score, rows=[score])
        return _FakeResult(rows=[])

    _override_db(FakeSession(execute_fn=exec_fn))
    headers = _token_for(operator)

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # 4a. Blank/whitespace-only or over-length strings rejected
            r_blank_exam = await client.post(
                "/api/v1/exams",
                json={"batch_id": str(batch.id), "exam_name": "   \t\n  ", "exam_date": "2026-12-10", "max_marks": 100},
                headers=headers,
            )
            assert r_blank_exam.status_code == 422

            r_long_reason = await client.post(
                "/api/v1/fees/receipts",
                json={
                    "student_id": str(stu.id),
                    "fee_month": "2026-12",
                    "amount_paid": 1000,
                    "discount_amount": 100,
                    "discount_reason": "X" * 256,
                    "payment_mode": "Cash",
                    "payment_date": today_ist().isoformat(),
                },
                headers=headers,
            )
            assert r_long_reason.status_code == 422

            r_long_remarks = await client.put(
                f"/api/v1/exams/{exam.id}/scores/bulk",
                json={"scores": [{"student_id": str(stu.id), "marks_obtained": 80, "is_absent": False, "remarks": "R" * 256}]},
                headers=headers,
            )
            assert r_long_remarks.status_code == 422

            # 4b. Newlines in exam_name are rejected (422), while single-line special/markup payloads normalize safely
            r_newline_exam = await client.post(
                "/api/v1/exams",
                json={
                    "batch_id": str(batch.id),
                    "exam_name": injected_exam_name,
                    "exam_date": "2026-12-10",
                    "max_marks": 100,
                },
                headers=headers,
            )
            assert r_newline_exam.status_code == 422

            single_line_exam_name = "Unit Test & Eval ?x=1#frag <img src=x onerror=alert(1)> =1+1"
            r_created = await client.post(
                "/api/v1/exams",
                json={
                    "batch_id": str(batch.id),
                    "exam_name": single_line_exam_name,
                    "exam_date": "2026-12-10",
                    "max_marks": 100,
                },
                headers=headers,
            )
            assert r_created.status_code == 201
            assert r_created.json()["exam_name"] == single_line_exam_name

            # 4c. Bulk upsert remarks normalizes newlines/whitespace cleanly
            r_bulk = await client.put(
                f"/api/v1/exams/{exam.id}/scores/bulk",
                json={
                    "scores": [
                        {
                            "student_id": str(stu.id),
                            "marks_obtained": 92.5,
                            "is_absent": False,
                            "remarks": injected_remarks,
                        }
                    ]
                },
                headers=headers,
            )
            assert r_bulk.status_code == 200
            saved_remarks = r_bulk.json()["items"][0]["remarks"] or ""
            assert "\n" not in saved_remarks
            assert "\r" not in saved_remarks

            # 4d. alert-sent generates a safely percent-encoded wa.me URL with no injected query params or fragments
            r_alert = await client.patch(
                f"/api/v1/exams/{exam.id}/scores/{stu.id}/alert-sent",
                headers=headers,
            )
            assert r_alert.status_code == 200
            wa_url = r_alert.json()["whatsapp_url"]
            parsed = urlparse(wa_url)
            assert parsed.scheme == "https"
            assert parsed.netloc == "wa.me"
            assert parsed.path == "/919876543210"
            assert parsed.fragment == ""
            assert " " not in parsed.query
            query_params = parse_qs(parsed.query)
            assert list(query_params.keys()) == ["text"]
            assert "admin" not in query_params
            assert "x" not in query_params

        # 4e. Direct build_whatsapp_url parameter-smuggling resistance
        crafted_url = build_whatsapp_url(
            "9876543210",
            "Hello &admin=1 ?phone=1111111111 #fragment\n=cmd|'/C calc'!A0 <script>alert(1)</script>",
        )
        p_direct = urlparse(crafted_url)
        assert p_direct.scheme == "https"
        assert p_direct.netloc == "wa.me"
        assert p_direct.path == "/919876543210"
        assert p_direct.fragment == ""
        assert list(parse_qs(p_direct.query).keys()) == ["text"]

        # 4f. PDF receipt rendering handles malicious discount_reason safely without ReportLab parser crash
        with patch("app.services.pdf_service.get_settings") as mock_settings:
            mock_settings.return_value = SimpleNamespace(pdf_storage_path=tmp_path)
            pdf_bytes, _ = generate_fee_receipt_pdf(
                receipt_id=uuid4(),
                receipt_no="CP-2026-99999",
                institute_name="Institute <script> & Co",
                institute_address="10 Road",
                institute_phone="9876543210",
                institute_upi_id="inst@upi",
                student_name=stu.full_name,
                student_code=stu.student_code,
                batch_name="Batch A",
                fee_month="2026-12",
                amount_due=Decimal("2000.00"),
                amount_paid=Decimal("1500.00"),
                balance_remaining=Decimal("0.00"),
                payment_mode="UPI",
                transaction_ref_no="TXN&<script>",
                payment_date="2026-12-18",
                status_value="Paid",
                remarks=injected_remarks,
                discount_amount=Decimal("500.00"),
                discount_reason=injected_discount_reason,
                persist_to_disk=False,
            )
            assert pdf_bytes.startswith(b"%PDF-")
    finally:
        app.dependency_overrides.clear()

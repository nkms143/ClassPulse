"""Tests for v2.1.0 features: prior-dues (API-039), fee discounts, birthdays (API-042), messages (API-043), and exams (API-044..API-048)."""

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient

from app.core.database import get_db
from app.core.security import create_access_token
from app.core.utils import today_ist
from app.main import app
from app.models.audit_log import AuditLog
from app.models.exam import Exam
from app.models.exam_score import ExamScore
from app.models.fee_receipt import FeeReceipt
from app.models.message_log import MessageLog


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
    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        return False


class _FakeSession:
    def __init__(self, execute_fn):
        self._execute_fn = execute_fn
        self.added: list[object] = []

    def begin(self):
        return _FakeTx()

    def add(self, obj):
        if getattr(obj, "id", None) is None:
            setattr(obj, "id", uuid4())
        now = datetime.now(timezone.utc)
        if getattr(obj, "created_at", None) is None:
            setattr(obj, "created_at", now)
        if getattr(obj, "updated_at", None) is None:
            setattr(obj, "updated_at", now)
        self.added.append(obj)

    async def execute(self, stmt, *args, **kwargs):
        return self._execute_fn(stmt)

    async def flush(self):
        pass

    async def rollback(self):
        pass

    def expunge(self, _obj):
        pass


def _make_user(role: str = "operator", institute_id=None):
    return SimpleNamespace(
        id=uuid4(),
        institute_id=institute_id or uuid4(),
        full_name="Test Staff",
        email=f"{role}@inst.com",
        role=role,
        is_active=True,
        token_version=1,
    )


def _make_institute(inst_id):
    now = datetime.now(timezone.utc)
    return SimpleNamespace(
        id=inst_id,
        institute_name="ClassPulse Academy",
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


def _auth_headers(user) -> dict[str, str]:
    token, _ = create_access_token(
        user_id=user.id,
        email=user.email,
        full_name=user.full_name,
        role=user.role,
        institute_id=user.institute_id,
    )
    return {"Authorization": f"Bearer {token}"}


def _override_db(session: _FakeSession) -> None:
    async def _gen():
        yield session

    app.dependency_overrides[get_db] = _gen


@pytest.mark.asyncio
async def test_api_039_prior_dues_batched_and_respects_discounts() -> None:
    """API-039: GET /api/v1/fees/prior-dues computes unpaid/partial prior balances in one batched receipt query."""
    app.dependency_overrides.clear()
    user = _make_user("operator")
    inst = _make_institute(user.institute_id)
    batch_id = uuid4()

    stu1 = SimpleNamespace(
        id=uuid4(),
        student_code="CP-2026-0001",
        full_name="Aarav",
        batch_id=batch_id,
        monthly_fee_amount=Decimal("2000.00"),
        enrollment_date=date(2026, 9, 1),
    )
    stu2 = SimpleNamespace(
        id=uuid4(),
        student_code="CP-2026-0002",
        full_name="Diya",
        batch_id=batch_id,
        monthly_fee_amount=Decimal("2000.00"),
        enrollment_date=date(2026, 10, 1),
    )

    # stu1 paid 1500 + 500 discount in 2026-09 (settled), and nothing in 2026-10 / 2026-11
    # stu2 paid 1200 in 2026-10 (800 due) and 2000 in 2026-11 (settled)
    receipts = [
        SimpleNamespace(
            student_id=stu1.id,
            fee_month="2026-09",
            amount_due=Decimal("2000.00"),
            amount_paid=Decimal("1500.00"),
            discount_amount=Decimal("500.00"),
            status="Paid",
        ),
        SimpleNamespace(
            student_id=stu2.id,
            fee_month="2026-10",
            amount_due=Decimal("2000.00"),
            amount_paid=Decimal("1200.00"),
            discount_amount=Decimal("0.00"),
            status="Partial",
        ),
        SimpleNamespace(
            student_id=stu2.id,
            fee_month="2026-11",
            amount_due=Decimal("2000.00"),
            amount_paid=Decimal("2000.00"),
            discount_amount=Decimal("0.00"),
            status="Paid",
        ),
    ]

    receipt_query_count = 0

    def exec_fn(stmt):
        nonlocal receipt_query_count
        sql = str(stmt)
        if "FROM users" in sql:
            return _FakeResult(value=user)
        if "FROM institutes" in sql:
            return _FakeResult(value=inst)
        if "FROM students" in sql:
            return _FakeResult(rows=[(stu1, "Maths"), (stu2, "Maths")])
        if "FROM fee_receipts" in sql:
            receipt_query_count += 1
            return _FakeResult(rows=receipts)
        return _FakeResult(rows=[])

    _override_db(_FakeSession(exec_fn))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.get(
            "/api/v1/fees/prior-dues?before_month=2026-12",
            headers=_auth_headers(user),
        )

    assert resp.status_code == 200
    assert receipt_query_count == 1
    body = resp.json()
    assert body["before_month"] == "2026-12"
    assert body["total_students_with_prior_dues"] == 2
    assert Decimal(str(body["total_prior_due_amount"])) == Decimal("4800.00")
    assert body["items"][0]["overdue_months"] == ["2026-10", "2026-11"]
    assert Decimal(str(body["items"][0]["prior_due_amount"])) == Decimal("4000.00")
    assert body["items"][1]["overdue_months"] == ["2026-10"]
    assert Decimal(str(body["items"][1]["prior_due_amount"])) == Decimal("800.00")
    app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_fee_discount_create_overpay_and_void_flow() -> None:
    """API-021 & API-022: Discount settles fee_month, rejects overpayment, and voiding restores balance."""
    app.dependency_overrides.clear()
    admin = _make_user("admin")
    inst = _make_institute(admin.institute_id)
    batch = SimpleNamespace(id=uuid4(), batch_name="Physics", is_active=True)
    stu = SimpleNamespace(
        id=uuid4(),
        institute_id=admin.institute_id,
        student_code="CP-2026-0010",
        full_name="Riya",
        parent_name="Suresh",
        parent_whatsapp="9876543210",
        batch_id=batch.id,
        monthly_fee_amount=Decimal("2500.00"),
    )

    existing_receipts: list[object] = []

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
            if "fee_receipts.id =" in sql and "SELECT fee_receipts.student_id" in sql:
                return _FakeResult(value=stu.id)
            if "fee_receipts.id =" in sql:
                return _FakeResult(value=existing_receipts[0])
            return _FakeResult(rows=existing_receipts)
        if "nextval('receipt_no_seq')" in sql:
            return _FakeResult(value=42)
        return _FakeResult(rows=[])

    session = _FakeSession(exec_fn)
    _override_db(session)
    headers = _auth_headers(admin)
    today_str = today_ist().isoformat()

    with patch("app.services.fee_service.generate_fee_receipt_pdf", return_value=(b"%PDF", "k.pdf")):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # 1. Overpay (2000 + 600 > 2500) -> 400
            r_over = await client.post(
                "/api/v1/fees/receipts",
                json={
                    "student_id": str(stu.id),
                    "fee_month": "2026-12",
                    "amount_paid": 2000,
                    "discount_amount": 600,
                    "discount_reason": "Sibling discount",
                    "payment_mode": "UPI",
                    "payment_date": today_str,
                },
                headers=headers,
            )
            assert r_over.status_code == 400
            assert r_over.json()["error_code"] == "OVERPAYMENT_EXCEEDS_BALANCE"

            # 2. Exact settlement (2000 + 500 == 2500) -> 201 Paid, balance 0.00
            r_ok = await client.post(
                "/api/v1/fees/receipts",
                json={
                    "student_id": str(stu.id),
                    "fee_month": "2026-12",
                    "amount_paid": 2000,
                    "discount_amount": 500,
                    "discount_reason": "Sibling discount",
                    "payment_mode": "UPI",
                    "payment_date": today_str,
                },
                headers=headers,
            )
            assert r_ok.status_code == 201
            data = r_ok.json()
            assert data["status"] == "Paid"
            assert Decimal(str(data["discount_amount"])) == Decimal("500.00")
            assert data["discount_reason"] == "Sibling discount"
            assert Decimal(str(data["balance_remaining"])) == Decimal("0.00")

            # Simulate persisted receipt in existing_receipts
            created_rcpt = next(o for o in session.added if isinstance(o, FeeReceipt))
            existing_receipts.append(created_rcpt)

            # 3. Attempt another payment on settled month -> 409 ALREADY_FULLY_PAID
            r_dup = await client.post(
                "/api/v1/fees/receipts",
                json={
                    "student_id": str(stu.id),
                    "fee_month": "2026-12",
                    "amount_paid": 100,
                    "payment_mode": "Cash",
                    "payment_date": today_str,
                },
                headers=headers,
            )
            assert r_dup.status_code == 409
            assert r_dup.json()["error_code"] == "ALREADY_FULLY_PAID"

            # 4. Void the receipt -> 200 Voided
            r_void = await client.post(
                f"/api/v1/fees/receipts/{created_rcpt.id}/void",
                json={"void_reason": "Wrong month selected"},
                headers=headers,
            )
            assert r_void.status_code == 200
            assert r_void.json()["status"] == "Voided"

    app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_api_042_birthdays_and_api_043_message_recipients() -> None:
    """API-042 & API-043: Birthdays window (days_ahead) and batch-filtered messaging recipients."""
    app.dependency_overrides.clear()
    viewer = _make_user("viewer")
    inst = _make_institute(viewer.institute_id)
    today = today_ist()
    in_3_days = today + timedelta(days=3)
    in_20_days = today + timedelta(days=20)
    batch_id = uuid4()

    stu_soon = SimpleNamespace(
        id=uuid4(),
        student_code="CP-2026-0001",
        full_name="Kabir",
        parent_name="Raj",
        parent_whatsapp="9876543210",
        batch_id=batch_id,
        date_of_birth=date(2012, in_3_days.month, in_3_days.day),
        status="Active",
    )
    stu_later = SimpleNamespace(
        id=uuid4(),
        student_code="CP-2026-0002",
        full_name="Meera",
        parent_name="Sita",
        parent_whatsapp="9876543211",
        batch_id=batch_id,
        date_of_birth=date(2011, in_20_days.month, in_20_days.day),
        status="Active",
    )

    sent_ts = datetime.now(timezone.utc)
    recorded_logs: list[MessageLog] = []
    current_actor = viewer

    def exec_fn(stmt):
        sql = str(stmt)
        if "FROM users" in sql:
            return _FakeResult(value=current_actor)
        if "FROM institutes" in sql:
            return _FakeResult(value=inst)
        if "FROM batches" in sql:
            return _FakeResult(value=batch_id)
        if "FROM message_logs" in sql:
            if "message_logs.context_key IN" in sql:
                return _FakeResult(
                    rows=[
                        (m.student_id, m.context_key, m.sent_at)
                        for m in recorded_logs
                        if m.message_type == "birthday"
                    ]
                )
            if "message_logs.student_id IN" in sql:
                return _FakeResult(
                    rows=[
                        (m.student_id, m.sent_at)
                        for m in recorded_logs
                        if m.message_type == "broadcast"
                    ]
                )
            return _FakeResult(value=recorded_logs[0] if recorded_logs else None)
        if "FROM students" in sql:
            if "students.id =" in sql:
                return _FakeResult(value=stu_soon)
            return _FakeResult(rows=[(stu_soon, "Batch A"), (stu_later, "Batch A")])
        return _FakeResult(rows=[])

    session = _FakeSession(exec_fn)
    _override_db(session)
    headers = _auth_headers(viewer)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r_bday = await client.get("/api/v1/students/birthdays?days_ahead=7", headers=headers)
        assert r_bday.status_code == 200
        bday_items = r_bday.json()["items"]
        assert len(bday_items) == 1
        assert bday_items[0]["student_code"] == "CP-2026-0001"
        assert bday_items[0]["turns_age"] >= 1
        assert bday_items[0]["last_sent_at"] is None

        # Viewer forbidden on POST /messages/log-sent
        r_forbidden = await client.post(
            "/api/v1/messages/log-sent",
            json={
                "student_id": str(stu_soon.id),
                "message_type": "birthday",
                "context_key": str(today.year),
            },
            headers=headers,
        )
        assert r_forbidden.status_code == 403

        # Operator logs birthday message -> last_sent_at appears in GET /birthdays
        op = _make_user("operator", institute_id=viewer.institute_id)
        current_actor = op
        op_headers = _auth_headers(op)
        bday_ctx = str(in_3_days.year if in_3_days >= today else today.year + 1)
        r_log_bday = await client.post(
            "/api/v1/messages/log-sent",
            json={
                "student_id": str(stu_soon.id),
                "message_type": "birthday",
                "context_key": bday_ctx,
            },
            headers=op_headers,
        )
        assert r_log_bday.status_code == 200
        assert r_log_bday.json()["student_id"] == str(stu_soon.id)
        assert r_log_bday.json()["message_type"] == "birthday"
        assert r_log_bday.json()["context_key"] == bday_ctx
        recorded_logs.extend(o for o in session.added if isinstance(o, MessageLog))

        current_actor = viewer
        r_bday_after = await client.get("/api/v1/students/birthdays?days_ahead=7", headers=headers)
        assert r_bday_after.status_code == 200
        assert r_bday_after.json()["items"][0]["last_sent_at"] is not None

        # Log broadcast message and verify GET /messages/recipients returns last_sent_at
        recorded_logs.append(
            SimpleNamespace(
                student_id=stu_soon.id,
                message_type="broadcast",
                context_key="holiday-2026",
                sent_at=sent_ts,
            )
        )
        r_msg = await client.get(
            f"/api/v1/messages/recipients?batch_id={batch_id}&message_type=broadcast&context_key=holiday-2026",
            headers=headers,
        )
        assert r_msg.status_code == 200
        assert r_msg.json()["total"] == 2
        assert r_msg.json()["items"][0]["last_sent_at"] is not None
        assert r_msg.json()["items"][1]["last_sent_at"] is None

    app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_api_044_to_048_exams_scores_and_rbac() -> None:
    """API-044..API-048: Create exam, bulk upsert scores, alert-sent wa.me link, and viewer 403 RBAC."""
    app.dependency_overrides.clear()
    op = _make_user("operator")
    viewer = _make_user("viewer", institute_id=op.institute_id)
    inst = _make_institute(op.institute_id)
    batch = SimpleNamespace(id=uuid4(), batch_name="Chemistry", is_active=True)
    stu = SimpleNamespace(
        id=uuid4(),
        institute_id=op.institute_id,
        student_code="CP-2026-0021",
        full_name="Ananya",
        parent_name="Vikram",
        parent_whatsapp="9876543210",
        batch_id=batch.id,
        status="Active",
    )
    exam_obj = SimpleNamespace(
        id=uuid4(),
        institute_id=op.institute_id,
        batch_id=batch.id,
        exam_name="Unit Test 1",
        exam_date=date(2026, 12, 10),
        max_marks=Decimal("100.00"),
        created_at=datetime.now(timezone.utc),
        updated_at=datetime.now(timezone.utc),
    )
    saved_scores: list[ExamScore] = []

    current_actor = op

    def exec_fn(stmt):
        sql = str(stmt)
        if "FROM users" in sql:
            return _FakeResult(value=current_actor)
        if "FROM institutes" in sql:
            return _FakeResult(value=inst)
        if "FROM batches" in sql:
            return _FakeResult(value=batch)
        if "FROM exams" in sql:
            if "count(exams.id)" in sql:
                return _FakeResult(value=1)
            if "JOIN batches" in sql:
                if "exams.id =" in sql:
                    return _FakeResult(value=(exam_obj, batch.batch_name))
                return _FakeResult(rows=[(exam_obj, batch.batch_name)])
            return _FakeResult(value=exam_obj)
        if "FROM students" in sql:
            if "students.id IN" in sql:
                return _FakeResult(rows=[stu])
            if "students.id =" in sql:
                return _FakeResult(value=stu)
            return _FakeResult(rows=[stu])
        if "FROM exam_scores" in sql:
            if "GROUP BY exam_scores.exam_id" in sql:
                return _FakeResult(rows=[(exam_obj.id, len(saved_scores))])
            if "exam_scores.student_id =" in sql and "exam_scores.exam_id =" in sql:
                return _FakeResult(value=saved_scores[0] if saved_scores else None)
            return _FakeResult(rows=saved_scores)
        if "FROM attendance" in sql:
            return _FakeResult(rows=[(stu.id, "Present")])
        return _FakeResult(rows=[])

    session = _FakeSession(exec_fn)
    _override_db(session)
    op_headers = _auth_headers(op)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # 1. Create exam -> 201
        r_create = await client.post(
            "/api/v1/exams",
            json={
                "batch_id": str(batch.id),
                "exam_name": "Unit Test 1",
                "exam_date": "2026-12-10",
                "max_marks": 100,
            },
            headers=op_headers,
        )
        assert r_create.status_code == 201
        assert r_create.json()["exam_name"] == "Unit Test 1"

        # 2. Marks > max_marks -> 400
        r_bad_marks = await client.put(
            f"/api/v1/exams/{exam_obj.id}/scores/bulk",
            json={"scores": [{"student_id": str(stu.id), "marks_obtained": 105, "is_absent": False}]},
            headers=op_headers,
        )
        assert r_bad_marks.status_code == 400
        assert r_bad_marks.json()["error_code"] == "MARKS_EXCEED_MAX_MARKS"

        # 3. Bulk upsert valid score -> 200
        r_bulk = await client.put(
            f"/api/v1/exams/{exam_obj.id}/scores/bulk",
            json={
                "scores": [
                    {
                        "student_id": str(stu.id),
                        "marks_obtained": 88.5,
                        "is_absent": False,
                        "remarks": "Good",
                    }
                ]
            },
            headers=op_headers,
        )
        assert r_bulk.status_code == 200
        assert r_bulk.json()["updated_count"] == 1
        saved_scores.extend(o for o in session.added if isinstance(o, ExamScore))

        # 4. List exams + Get exam scores -> 200
        r_list = await client.get("/api/v1/exams", headers=op_headers)
        assert r_list.status_code == 200
        assert r_list.json()["items"][0]["scored_count"] == 1

        r_scores = await client.get(f"/api/v1/exams/{exam_obj.id}/scores", headers=op_headers)
        assert r_scores.status_code == 200
        assert Decimal(str(r_scores.json()["items"][0]["marks_obtained"])) == Decimal("88.50")
        assert r_scores.json()["items"][0]["attendance_status"] == "Present"

        # Explicit makeup/retest override updates is_absent and marks_obtained cleanly
        r_override = await client.put(
            f"/api/v1/exams/{exam_obj.id}/scores/bulk",
            json={
                "scores": [
                    {
                        "student_id": str(stu.id),
                        "marks_obtained": 92,
                        "is_absent": False,
                        "remarks": "Retest",
                    }
                ]
            },
            headers=op_headers,
        )
        assert r_override.status_code == 200
        assert Decimal(str(r_override.json()["items"][0]["marks_obtained"])) == Decimal("92.00")
        assert r_override.json()["items"][0]["is_absent"] is False

        # 5. Mark alert sent -> 200 with wa.me URL and ALERT_SENT audit log
        r_alert = await client.patch(
            f"/api/v1/exams/{exam_obj.id}/scores/{stu.id}/alert-sent",
            headers=op_headers,
        )
        assert r_alert.status_code == 200
        assert r_alert.json()["alert_sent"] is True
        assert r_alert.json()["whatsapp_url"].startswith("https://wa.me/919876543210?text=")
        assert any(isinstance(o, AuditLog) and o.action == "ALERT_SENT" for o in session.added)

        # 6. Viewer RBAC -> 403 on mutations
        current_actor = viewer
        viewer_headers = _auth_headers(viewer)
        assert (
            await client.post(
                "/api/v1/exams",
                json={
                    "batch_id": str(batch.id),
                    "exam_name": "Viewer Exam",
                    "exam_date": "2026-12-10",
                    "max_marks": 50,
                },
                headers=viewer_headers,
            )
        ).status_code == 403
        assert (
            await client.put(
                f"/api/v1/exams/{exam_obj.id}/scores/bulk",
                json={"scores": [{"student_id": str(stu.id), "marks_obtained": 40}]},
                headers=viewer_headers,
            )
        ).status_code == 403
        assert (
            await client.patch(
                f"/api/v1/exams/{exam_obj.id}/scores/{stu.id}/alert-sent",
                headers=viewer_headers,
            )
        ).status_code == 403

    app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_audit_logs_entity_label_batch_resolution() -> None:
    """API-031: GET /api/v1/audit-logs batch-resolves entity_label per entity_type with None fallback."""
    app.dependency_overrides.clear()
    admin = _make_user("admin")
    inst = _make_institute(admin.institute_id)
    now = datetime.now(timezone.utc)

    stu_id, rcpt_id, batch_id, usr_id, exam_id, missing_id = (
        uuid4(),
        uuid4(),
        uuid4(),
        uuid4(),
        uuid4(),
        uuid4(),
    )
    entries = [
        (
            SimpleNamespace(
                id=uuid4(),
                actor_user_id=admin.id,
                actor_role="admin",
                entity_type="student",
                entity_id=stu_id,
                action="CREATE",
                reason=None,
                metadata_json={},
                created_at=now,
            ),
            "Admin User",
        ),
        (
            SimpleNamespace(
                id=uuid4(),
                actor_user_id=admin.id,
                actor_role="admin",
                entity_type="fee_receipt",
                entity_id=rcpt_id,
                action="CREATE",
                reason=None,
                metadata_json={},
                created_at=now,
            ),
            "Admin User",
        ),
        (
            SimpleNamespace(
                id=uuid4(),
                actor_user_id=admin.id,
                actor_role="admin",
                entity_type="batch",
                entity_id=batch_id,
                action="CREATE",
                reason=None,
                metadata_json={},
                created_at=now,
            ),
            "Admin User",
        ),
        (
            SimpleNamespace(
                id=uuid4(),
                actor_user_id=admin.id,
                actor_role="admin",
                entity_type="user",
                entity_id=usr_id,
                action="CREATE",
                reason=None,
                metadata_json={},
                created_at=now,
            ),
            "Admin User",
        ),
        (
            SimpleNamespace(
                id=uuid4(),
                actor_user_id=admin.id,
                actor_role="admin",
                entity_type="exam",
                entity_id=exam_id,
                action="CREATE",
                reason=None,
                metadata_json={},
                created_at=now,
            ),
            "Admin User",
        ),
        (
            SimpleNamespace(
                id=uuid4(),
                actor_user_id=admin.id,
                actor_role="admin",
                entity_type="attendance",
                entity_id=missing_id,
                action="BULK_UPSERT",
                reason=None,
                metadata_json={},
                created_at=now,
            ),
            "Admin User",
        ),
    ]

    def exec_fn(stmt):
        sql = str(stmt)
        if "FROM users" in sql and "users.id =" in sql:
            return _FakeResult(value=admin)
        if "FROM institutes" in sql:
            return _FakeResult(value=inst)
        if "FROM audit_logs" in sql:
            if "count(audit_logs.id)" in sql:
                return _FakeResult(value=len(entries))
            return _FakeResult(rows=entries)
        if "FROM students" in sql:
            return _FakeResult(rows=[(stu_id, "Aarav", "CP-2026-0001")])
        if "FROM fee_receipts" in sql:
            return _FakeResult(rows=[(rcpt_id, "RCPT-202612-00001", Decimal("1500.00"))])
        if "FROM batches" in sql:
            return _FakeResult(rows=[(batch_id, "Maths Batch")])
        if "FROM users" in sql:
            return _FakeResult(rows=[(usr_id, "Rohan Staff", "operator")])
        if "FROM exams" in sql:
            return _FakeResult(rows=[(exam_id, "Midterm Test")])
        return _FakeResult(rows=[])

    _override_db(_FakeSession(exec_fn))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.get("/api/v1/audit-logs", headers=_auth_headers(admin))

    assert resp.status_code == 200
    items = resp.json()["items"]
    assert items[0]["entity_label"] == "Aarav (CP-2026-0001)"
    assert items[1]["entity_label"] == "RCPT-202612-00001 (₹1500.00)"
    assert items[2]["entity_label"] == "Maths Batch"
    assert items[3]["entity_label"] == "Rohan Staff (operator)"
    assert items[4]["entity_label"] == "Midterm Test"
    assert items[5]["entity_label"] is None
    assert items[5]["entity_id"] == str(missing_id)
    app.dependency_overrides.clear()

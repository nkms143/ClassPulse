"""Tests for additive overdue_amount and all_time_pending_amount dashboard KPIs."""

from collections.abc import AsyncGenerator
from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient

from app.core.database import get_db
from app.core.security import create_access_token, hash_password
from app.main import app
from app.models.fee_receipt import FeeReceipt
from app.models.user import User


class _FakeResult:
    def __init__(self, value=None, rows=None):
        self._value = value
        self._rows = rows if rows is not None else []

    def scalar_one_or_none(self):
        return self._value

    def scalars(self):
        rows = self._rows

        class _Scalars:
            def all(self_inner):
                return rows

        return _Scalars()

    def all(self):
        return self._rows


class _FakeSession:
    def __init__(self, execute_fn):
        self._execute_fn = execute_fn

    async def rollback(self):
        pass

    def expunge(self, _obj):
        pass

    async def execute(self, stmt, *_args, **_kwargs):
        return self._execute_fn(stmt)


def _make_admin() -> User:
    now = datetime.now(timezone.utc)
    return User(
        id=uuid4(),
        institute_id=uuid4(),
        full_name="Dash Admin",
        email=f"dash.admin.{uuid4().hex[:6]}@classpulse.local",
        password_hash=hash_password("StrongPass@123"),
        role="admin",
        is_active=True,
        token_version=1,
        created_by=None,
        updated_by=None,
        created_at=now,
        updated_at=now,
    )


@pytest.mark.asyncio
async def test_dashboard_summary_overdue_and_all_time_pending_include_prior_months() -> None:
    """Prior-month unpaid dues appear in overdue_amount and all_time_pending_amount while total_pending reflects selected month."""
    admin = _make_admin()
    now = datetime.now(timezone.utc)
    fixed_today = date(2026, 12, 10)
    fixed_month = "2026-12"

    batch = SimpleNamespace(id=uuid4(), batch_name="Maths", is_active=True)
    # Enrolled 2026-11-01, billing_cycle_day=5:
    # - 2026-11 due date = 2026-11-05 (35 days past due > 7 -> OVERDUE, partial 500 paid -> 1500 remaining)
    # - 2026-12 due date = 2026-12-05 (5 days past due <= 7 -> NOT overdue yet, 0 paid -> 2000 remaining)
    stu = SimpleNamespace(
        id=uuid4(),
        student_code="CP-2026-0001",
        full_name="Aarav Sharma",
        parent_name="Rajesh Sharma",
        parent_whatsapp="9876543210",
        batch_id=batch.id,
        monthly_fee_amount=Decimal("2000.00"),
        billing_cycle_day=5,
        enrollment_date=date(2026, 11, 1),
        status="Active",
    )
    prior_partial_receipt = FeeReceipt(
        id=uuid4(),
        receipt_no="RCPT-202611-00001",
        student_id=stu.id,
        batch_id=batch.id,
        fee_month="2026-11",
        amount_due=Decimal("2000.00"),
        amount_paid=Decimal("500.00"),
        payment_mode="UPI",
        transaction_ref_no="UTR111",
        payment_date=date(2026, 11, 6),
        status="Partial",
        remarks=None,
        pdf_storage_key=None,
        void_reason=None,
        voided_by=None,
        voided_at=None,
        created_by=admin.id,
        updated_by=admin.id,
        created_at=now,
        updated_at=now,
    )
    inst = SimpleNamespace(
        id=admin.institute_id,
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

    def exec_fn(stmt):
        sql = str(stmt)
        if "FROM users" in sql:
            return _FakeResult(value=admin)
        if "FROM students" in sql:
            return _FakeResult(rows=[(stu, batch.batch_name)])
        if "FROM batches" in sql:
            return _FakeResult(rows=[batch])
        if "FROM attendance" in sql:
            return _FakeResult(rows=[])
        if "FROM institutes" in sql:
            return _FakeResult(value=inst)
        if "FROM fee_receipts" in sql:
            # Target-month query has "fee_receipts.fee_month ="
            if "fee_receipts.fee_month =" in sql:
                return _FakeResult(rows=[])
            # All-time valid receipts query returns prior_partial_receipt
            return _FakeResult(rows=[prior_partial_receipt])
        return _FakeResult(rows=[])

    async def override_db() -> AsyncGenerator[_FakeSession, None]:
        yield _FakeSession(exec_fn)

    app.dependency_overrides[get_db] = override_db
    token, _ = create_access_token(
        user_id=admin.id,
        email=admin.email,
        full_name=admin.full_name,
        role="admin",
        institute_id=admin.institute_id,
    )

    with (
        patch("app.services.dashboard_service.today_ist", return_value=fixed_today),
        patch("app.services.dashboard_service.current_month_ist", return_value=fixed_month),
    ):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            resp = await client.get(
                "/api/v1/dashboard/summary?fee_month=2026-12",
                headers={"Authorization": f"Bearer {token}"},
            )

    app.dependency_overrides.clear()
    assert resp.status_code == 200
    body = resp.json()
    assert body["current_month_fees"]["fee_month"] == "2026-12"
    assert body["current_month_fees"]["total_collected"] == 0.0
    assert body["current_month_fees"]["total_pending"] == 2000.0
    assert len(body["overdue_students"]) == 1
    assert body["overdue_students"][0]["fee_month"] == "2026-11"
    assert body["overdue_students"][0]["balance_remaining"] == 1500.0
    assert body["overdue_amount"] == 1500.0
    assert body["all_time_pending_amount"] == 3500.0

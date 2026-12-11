"""Adversarial RBAC, privilege escalation, and IDOR/BOLA verification tests."""

from collections.abc import AsyncGenerator
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient

from app.core.database import get_db
from app.core.security import create_access_token, hash_password
from app.core.utils import today_ist
from app.main import app


def _make_user(role: str) -> SimpleNamespace:
    now = datetime.now(timezone.utc)
    return SimpleNamespace(
        id=uuid4(),
        institute_id=None if role == "super_admin" else uuid4(),
        full_name=f"Sec {role.title()}",
        email=f"sec.{role}@classpulse.local",
        password_hash=hash_password("StrongPass@123"),
        role=role,
        is_active=True,
        created_by=None,
        updated_by=None,
        created_at=now,
        updated_at=now,
    )


def _mock_user_db(user: SimpleNamespace) -> AsyncMock:
    session = AsyncMock()
    active_inst = SimpleNamespace(
        id=user.institute_id,
        plan_status="Active",
        trial_ends_at=None,
        is_active=True,
    )

    def _exec(stmt):
        res = MagicMock()
        if "FROM institutes" in str(stmt):
            res.scalar_one_or_none.return_value = active_inst
        else:
            res.scalar_one_or_none.return_value = user
        return res

    session.execute.side_effect = _exec
    session.expunge = MagicMock()
    session.rollback = AsyncMock()
    return session


@pytest.mark.asyncio
async def test_vertical_privilege_escalation_blocked_across_all_roles() -> None:
    """Verify operator and viewer cannot escalate to admin endpoints or tamper with other user accounts."""
    operator = _make_user("operator")
    viewer = _make_user("viewer")
    target_id = uuid4()

    op_token, _ = create_access_token(
        user_id=operator.id,
        email=operator.email,
        full_name=operator.full_name,
        role="operator",
        institute_id=operator.institute_id,
    )
    viewer_token, _ = create_access_token(
        user_id=viewer.id,
        email=viewer.email,
        full_name=viewer.full_name,
        role="viewer",
        institute_id=viewer.institute_id,
    )

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # Operator horizontal/vertical escalation attempts (including patching own user account role!)
        async def override_op() -> AsyncGenerator[AsyncMock, None]:
            yield _mock_user_db(operator)

        app.dependency_overrides[get_db] = override_op
        op_headers = {"Authorization": f"Bearer {op_token}"}

        for method, path, payload in [
            ("GET", "/api/v1/users", None),
            ("POST", "/api/v1/users", {"full_name": "Evil Admin", "email": "evil@x.com", "password": "Password123", "role": "admin"}),
            ("PATCH", f"/api/v1/users/{operator.id}", {"role": "admin"}),
            ("PATCH", f"/api/v1/users/{target_id}", {"is_active": False}),
            ("PUT", "/api/v1/settings/institute", {"institute_name": "Hacked", "address": "X", "phone": "1234567", "upi_id": "evil@upi"}),
            ("POST", "/api/v1/batches", {"batch_name": "Rogue Batch", "default_monthly_fee": 500}),
            ("PATCH", f"/api/v1/batches/{target_id}", {"default_monthly_fee": 1}),
            ("POST", f"/api/v1/fees/receipts/{target_id}/void", {"void_reason": "Self-void"}),
            ("PUT", f"/api/v1/fees/receipts/{target_id}", {"amount_paid": 1}),
            ("PATCH", f"/api/v1/fees/receipts/{target_id}", {"status": "Voided"}),
            ("DELETE", f"/api/v1/fees/receipts/{target_id}", None),
            ("GET", "/api/v1/reports/fees/export?fee_month=2026-12&format=xlsx", None),
            ("GET", "/api/v1/audit-logs", None),
            (
                "PUT",
                "/api/v1/attendance/bulk",
                {
                    "batch_id": str(target_id),
                    "attendance_date": (today_ist() - timedelta(days=2)).isoformat(),
                    "records": [{"student_id": str(target_id), "status": "Present"}],
                },
            ),
        ]:
            resp = await client.request(method, path, json=payload, headers=op_headers)
            assert resp.status_code == 403, f"Operator bypass on {method} {path}: {resp.status_code}"

        # Viewer write / alert / sensitive user & audit endpoint attempts
        async def override_viewer() -> AsyncGenerator[AsyncMock, None]:
            yield _mock_user_db(viewer)

        app.dependency_overrides[get_db] = override_viewer
        viewer_headers = {"Authorization": f"Bearer {viewer_token}"}

        for method, path, payload in [
            ("GET", "/api/v1/users", None),
            ("PATCH", f"/api/v1/users/{viewer.id}", {"role": "admin"}),
            ("POST", "/api/v1/students", {"full_name": "X", "parent_name": "Y", "parent_whatsapp": "9876543210", "batch_id": str(target_id), "billing_cycle_day": 5, "enrollment_date": "2026-12-01"}),
            ("PATCH", f"/api/v1/students/{target_id}", {"monthly_fee_amount": 1}),
            ("PUT", "/api/v1/attendance/bulk", {"batch_id": str(target_id), "attendance_date": today_ist().isoformat(), "records": [{"student_id": str(target_id), "status": "Present"}]}),
            ("POST", f"/api/v1/attendance/{target_id}/absent-alert", {}),
            ("POST", "/api/v1/fees/receipts", {"student_id": str(target_id), "fee_month": "2026-12", "amount_paid": 100, "payment_mode": "Cash", "payment_date": today_ist().isoformat()}),
            ("GET", f"/api/v1/fees/reminder-link?student_id={target_id}&fee_month=2026-12", None),
            ("GET", "/api/v1/audit-logs", None),
        ]:
            resp = await client.request(method, path, json=payload, headers=viewer_headers)
            assert resp.status_code == 403, f"Viewer bypass on {method} {path}: {resp.status_code}"

    app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_cross_batch_student_attendance_injection_blocked() -> None:
    """Verify operator cannot mark attendance for a student belonging to a different batch (IDOR scope check)."""
    operator = _make_user("operator")
    batch_a = SimpleNamespace(id=uuid4(), batch_name="Batch A", is_active=True)
    batch_b_id = uuid4()
    stu_in_b = SimpleNamespace(
        id=uuid4(),
        student_code="CP-2026-0099",
        full_name="Cross Batch Student",
        batch_id=batch_b_id,
        status="Active",
    )

    class _FakeTx:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return False

    class _Session:
        def begin(self):
            return _FakeTx()

        def expunge(self, _o):
            pass

        async def rollback(self):
            pass

        async def execute(self, stmt, *_a, **_kw):
            sql = str(stmt)
            res = MagicMock()
            if "FROM users" in sql:
                res.scalar_one_or_none.return_value = operator
                return res
            if "FROM institutes" in sql:
                res.scalar_one_or_none.return_value = SimpleNamespace(
                    id=operator.institute_id,
                    plan_status="Active",
                    trial_ends_at=None,
                    is_active=True,
                )
                return res
            if "FROM batches" in sql:
                res.scalar_one_or_none.return_value = batch_a
                return res
            if "FROM students" in sql:
                res.scalars.return_value.all.return_value = [stu_in_b]
                return res
            return res

    async def override_db():
        yield _Session()

    app.dependency_overrides[get_db] = override_db
    op_token, _ = create_access_token(
        user_id=operator.id,
        email=operator.email,
        full_name=operator.full_name,
        role="operator",
        institute_id=operator.institute_id,
    )
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.put(
            "/api/v1/attendance/bulk",
            json={
                "batch_id": str(batch_a.id),
                "attendance_date": today_ist().isoformat(),
                "records": [{"student_id": str(stu_in_b.id), "status": "Absent"}],
            },
            headers={"Authorization": f"Bearer {op_token}"},
        )
        assert resp.status_code == 400
        assert resp.json()["error_code"] == "STUDENT_BATCH_MISMATCH"

    app.dependency_overrides.clear()

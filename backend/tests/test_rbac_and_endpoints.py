"""API RBAC, JWT auth validation, immutability guards, and error schema tests."""

from collections.abc import AsyncGenerator
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import jwt
import pytest
from httpx import ASGITransport, AsyncClient

from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import create_access_token, hash_password
from app.core.utils import today_ist
from app.main import app


def _make_fake_user(role: str, is_active: bool = True) -> SimpleNamespace:
    now = datetime.now(timezone.utc)
    return SimpleNamespace(
        id=uuid4(),
        institute_id=None if role == "super_admin" else uuid4(),
        full_name=f"Test {role.title()}",
        email=f"{role}@classpulse.local",
        password_hash=hash_password("StrongPass@123"),
        role=role,
        is_active=is_active,
        token_version=1,
        created_by=None,
        updated_by=None,
        created_at=now,
        updated_at=now,
    )


def _mock_db_returning_user(user: SimpleNamespace | None) -> AsyncMock:
    session = AsyncMock()
    active_inst = (
        SimpleNamespace(
            id=user.institute_id,
            institute_name="Test Institute",
            plan_status="Active",
            trial_ends_at=None,
            is_active=True,
        )
        if user is not None and user.institute_id is not None
        else None
    )

    def _exec(stmt):
        sql = str(stmt)
        res = MagicMock()
        if "FROM institutes" in sql:
            res.scalar_one_or_none.return_value = active_inst
        else:
            res.scalar_one_or_none.return_value = user
        return res

    session.execute.side_effect = _exec
    session.expunge = MagicMock()
    session.rollback = AsyncMock()
    return session


@pytest.mark.asyncio
async def test_unauthenticated_requests_return_401() -> None:
    """REQ-001 / EDGE-010: Protected routes without bearer token return HTTP 401 with standard_error_schema."""
    app.dependency_overrides.clear()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        for method, path in [
            ("GET", "/api/v1/auth/me"),
            ("GET", "/api/v1/users"),
            ("GET", "/api/v1/settings/institute"),
            ("GET", "/api/v1/batches"),
            ("GET", "/api/v1/students"),
            ("GET", "/api/v1/attendance"),
            ("GET", "/api/v1/fees/ledger?fee_month=2026-12"),
            ("GET", "/api/v1/dashboard/summary"),
            ("GET", "/api/v1/audit-logs"),
        ]:
            resp = await client.request(method, path)
            assert resp.status_code == 401, f"Expected 401 for {method} {path}, got {resp.status_code}"
            body = resp.json()
            assert "detail" in body and "error_code" in body


@pytest.mark.asyncio
async def test_expired_deactivated_and_role_mismatch_jwt_rejected_with_401() -> None:
    """EDGE-010: Expired, deactivated-user, and role-tampered JWTs must return 401."""
    settings = get_settings()
    active_admin = _make_fake_user("admin", is_active=True)

    # 1. Expired JWT
    expired_payload = {
        "sub": str(active_admin.id),
        "user_id": str(active_admin.id),
        "email": active_admin.email,
        "full_name": active_admin.full_name,
        "role": "admin",
        "institute_id": str(active_admin.institute_id),
        "iat": int((datetime.now(timezone.utc) - timedelta(hours=10)).timestamp()),
        "exp": int((datetime.now(timezone.utc) - timedelta(hours=1)).timestamp()),
    }
    expired_token = jwt.encode(
        expired_payload, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM
    )

    async def override_active() -> AsyncGenerator[AsyncMock, None]:
        yield _mock_db_returning_user(active_admin)

    app.dependency_overrides[get_db] = override_active
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.get(
            "/api/v1/auth/me", headers={"Authorization": f"Bearer {expired_token}"}
        )
        assert resp.status_code == 401

        # 2. JWT claiming admin while DB says operator
        op_user = _make_fake_user("operator", is_active=True)
        forged_role_token, _ = create_access_token(
            user_id=op_user.id,
            email=op_user.email,
            full_name=op_user.full_name,
            role="admin",
            institute_id=op_user.institute_id,
        )

        async def override_op() -> AsyncGenerator[AsyncMock, None]:
            yield _mock_db_returning_user(op_user)

        app.dependency_overrides[get_db] = override_op
        resp_mismatch = await client.get(
            "/api/v1/auth/me", headers={"Authorization": f"Bearer {forged_role_token}"}
        )
        assert resp_mismatch.status_code == 401

        # 3. Valid JWT for deactivated user
        inactive_user = _make_fake_user("operator", is_active=False)
        inactive_token, _ = create_access_token(
            user_id=inactive_user.id,
            email=inactive_user.email,
            full_name=inactive_user.full_name,
            role="operator",
            institute_id=inactive_user.institute_id,
        )

        async def override_inactive() -> AsyncGenerator[AsyncMock, None]:
            yield _mock_db_returning_user(inactive_user)

        app.dependency_overrides[get_db] = override_inactive
        resp_inactive = await client.get(
            "/api/v1/auth/me", headers={"Authorization": f"Bearer {inactive_token}"}
        )
        assert resp_inactive.status_code == 401

    app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_operator_and_viewer_rbac_forbidden_matrix() -> None:
    """EDGE-007, EDGE-008, EDGE-009: Enforce strict HTTP 403 RBAC matrix across all endpoints."""
    op_user = _make_fake_user("operator", is_active=True)
    viewer_user = _make_fake_user("viewer", is_active=True)
    admin_user = _make_fake_user("admin", is_active=True)

    op_token, _ = create_access_token(
        user_id=op_user.id,
        email=op_user.email,
        full_name=op_user.full_name,
        role="operator",
        institute_id=op_user.institute_id,
    )
    viewer_token, _ = create_access_token(
        user_id=viewer_user.id,
        email=viewer_user.email,
        full_name=viewer_user.full_name,
        role="viewer",
        institute_id=viewer_user.institute_id,
    )
    admin_token, _ = create_access_token(
        user_id=admin_user.id,
        email=admin_user.email,
        full_name=admin_user.full_name,
        role="admin",
        institute_id=admin_user.institute_id,
    )

    sample_id = uuid4()
    old_date = (today_ist() - timedelta(days=2)).isoformat()
    future_date = (today_ist() + timedelta(days=1)).isoformat()

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # Operator forbidden cases
        async def override_op() -> AsyncGenerator[AsyncMock, None]:
            yield _mock_db_returning_user(op_user)

        app.dependency_overrides[get_db] = override_op
        op_headers = {"Authorization": f"Bearer {op_token}"}

        operator_forbidden = [
            ("GET", "/api/v1/users", None),
            ("POST", "/api/v1/users", {"full_name": "X Y", "email": "x@y.com", "password": "Password123", "role": "viewer"}),
            ("PATCH", f"/api/v1/users/{sample_id}", {"is_active": False}),
            ("PUT", "/api/v1/settings/institute", {"institute_name": "A", "address": "B", "phone": "1234567", "upi_id": "a@upi"}),
            ("POST", "/api/v1/batches", {"batch_name": "Batch A", "default_monthly_fee": 1000}),
            ("PATCH", f"/api/v1/batches/{sample_id}", {"batch_name": "Batch B"}),
            ("POST", f"/api/v1/fees/receipts/{sample_id}/void", {"void_reason": "test"}),
            ("PUT", f"/api/v1/fees/receipts/{sample_id}", {}),
            ("PATCH", f"/api/v1/fees/receipts/{sample_id}", {}),
            ("DELETE", f"/api/v1/fees/receipts/{sample_id}", None),
            ("GET", "/api/v1/reports/fees/export?fee_month=2026-12&format=csv", None),
            ("GET", "/api/v1/audit-logs", None),
            # Operator attempting attendance older than yesterday -> 403
            (
                "PUT",
                "/api/v1/attendance/bulk",
                {
                    "batch_id": str(sample_id),
                    "attendance_date": old_date,
                    "records": [{"student_id": str(sample_id), "status": "Present"}],
                },
            ),
        ]
        for method, path, payload in operator_forbidden:
            resp = await client.request(method, path, json=payload, headers=op_headers)
            assert resp.status_code == 403, f"Operator should get 403 on {method} {path}, got {resp.status_code}"

        # Future attendance date rejected with 422
        resp_future = await client.put(
            "/api/v1/attendance/bulk",
            json={
                "batch_id": str(sample_id),
                "attendance_date": future_date,
                "records": [{"student_id": str(sample_id), "status": "Present"}],
            },
            headers=op_headers,
        )
        assert resp_future.status_code == 422

        # Viewer forbidden cases
        async def override_viewer() -> AsyncGenerator[AsyncMock, None]:
            yield _mock_db_returning_user(viewer_user)

        app.dependency_overrides[get_db] = override_viewer
        viewer_headers = {"Authorization": f"Bearer {viewer_token}"}

        viewer_forbidden = [
            ("GET", "/api/v1/users", None),
            ("POST", "/api/v1/students", {"full_name": "Aarav S", "parent_name": "Rajesh S", "parent_whatsapp": "9876543210", "batch_id": str(sample_id), "billing_cycle_day": 5, "enrollment_date": "2026-12-01"}),
            ("PATCH", f"/api/v1/students/{sample_id}", {"status": "Inactive"}),
            ("PUT", "/api/v1/attendance/bulk", {"batch_id": str(sample_id), "attendance_date": today_ist().isoformat(), "records": [{"student_id": str(sample_id), "status": "Present"}]}),
            ("POST", f"/api/v1/attendance/{sample_id}/absent-alert", {}),
            ("POST", "/api/v1/fees/receipts", {"student_id": str(sample_id), "fee_month": "2026-12", "amount_paid": 1000, "payment_mode": "UPI", "payment_date": today_ist().isoformat()}),
            ("POST", f"/api/v1/fees/receipts/{sample_id}/void", {"void_reason": "test"}),
            ("PUT", f"/api/v1/fees/receipts/{sample_id}", {}),
            ("PATCH", f"/api/v1/fees/receipts/{sample_id}", {}),
            ("DELETE", f"/api/v1/fees/receipts/{sample_id}", None),
            ("GET", f"/api/v1/fees/reminder-link?student_id={sample_id}&fee_month=2026-12", None),
            ("GET", "/api/v1/audit-logs", None),
        ]
        for method, path, payload in viewer_forbidden:
            resp = await client.request(method, path, json=payload, headers=viewer_headers)
            assert resp.status_code == 403, f"Viewer should get 403 on {method} {path}, got {resp.status_code}"

        # Admin immutability guard on PUT/PATCH/DELETE receipts -> 403
        async def override_admin() -> AsyncGenerator[AsyncMock, None]:
            yield _mock_db_returning_user(admin_user)

        app.dependency_overrides[get_db] = override_admin
        admin_headers = {"Authorization": f"Bearer {admin_token}"}
        for method in ("PUT", "PATCH", "DELETE"):
            resp = await client.request(
                method, f"/api/v1/fees/receipts/{sample_id}", json={}, headers=admin_headers
            )
            assert resp.status_code == 403
            assert resp.json()["error_code"] == "RECEIPT_IMMUTABLE"

    app.dependency_overrides.clear()

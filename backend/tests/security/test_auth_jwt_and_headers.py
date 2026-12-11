"""Adversarial security tests for JWT auth, mass assignment, error leakage, and session/header hardening."""

from collections.abc import AsyncGenerator
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
import inspect
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import jwt
import pytest
from httpx import ASGITransport, AsyncClient

from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.core.security import create_access_token, hash_password
from app.core.utils import today_ist
from app.main import app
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

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        return False


class FakeSession:
    def __init__(self, execute_fn=None) -> None:
        self._execute_fn = execute_fn
        self.added: list[object] = []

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

    async def rollback(self) -> None:
        pass

    def expunge(self, _obj: object) -> None:
        pass

    async def execute(self, stmt, *_args, **_kwargs):
        if self._execute_fn is None:
            return _FakeResult()
        res = self._execute_fn(stmt)
        if "FROM institutes" in str(stmt) and isinstance(res, _FakeResult) and not hasattr(res._value, "plan_status"):
            return _FakeResult(
                value=SimpleNamespace(
                    id=uuid4(),
                    institute_name="ClassPulse",
                    address="Bengaluru",
                    phone="+91-9876543210",
                    upi_id="cp@upi",
                    plan_status="Active",
                    trial_ends_at=None,
                    is_active=True,
                )
            )
        return res


def _make_user(
    role: str = "admin",
    is_active: bool = True,
    email: str | None = None,
    institute_id=None,
) -> User:
    now = datetime.now(timezone.utc)
    uid = uuid4()
    resolved_inst = None if role == "super_admin" else (institute_id or uuid4())
    return User(
        id=uid,
        institute_id=resolved_inst,
        full_name=f"Sec {role.title()}",
        email=email or f"sec.{role}.{uid.hex[:6]}@classpulse.local",
        password_hash=hash_password("StrongPass@123"),
        role=role,
        is_active=is_active,
        created_by=None,
        updated_by=None,
        created_at=now,
        updated_at=now,
    )


def _override_session(session: FakeSession) -> None:
    async def _gen() -> AsyncGenerator[FakeSession, None]:
        yield session

    app.dependency_overrides[get_db] = _gen


@pytest.mark.asyncio
async def test_jwt_alg_none_missing_claims_and_sub_mismatch_rejected() -> None:
    """Verify JWT alg=none, missing claims, and sub != user_id tampering are rejected with 401."""
    user = _make_user("admin")
    _override_session(FakeSession(execute_fn=lambda _s: _FakeResult(value=user)))
    settings = get_settings()

    now = int(datetime.now(timezone.utc).timestamp())
    alg_none_token = jwt.encode(
        {
            "sub": str(user.id),
            "user_id": str(user.id),
            "email": user.email,
            "full_name": user.full_name,
            "role": "admin",
            "iat": now,
            "exp": now + 3600,
        },
        "",
        algorithm="none",
    )
    missing_exp_token = jwt.encode(
        {
            "sub": str(user.id),
            "user_id": str(user.id),
            "email": user.email,
            "full_name": user.full_name,
            "role": "admin",
            "iat": now,
        },
        settings.JWT_SECRET_KEY,
        algorithm="HS256",
    )
    sub_mismatch_token = jwt.encode(
        {
            "sub": str(uuid4()),
            "user_id": str(user.id),
            "email": user.email,
            "full_name": user.full_name,
            "role": "admin",
            "iat": now,
            "exp": now + 3600,
        },
        settings.JWT_SECRET_KEY,
        algorithm="HS256",
    )

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        for tok in (alg_none_token, missing_exp_token, sub_mismatch_token):
            resp = await client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {tok}"})
            assert resp.status_code == 401

    app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_mass_assignment_ignored_on_student_and_receipt_create() -> None:
    """Verify restricted fields (created_by, student_code, status, amount_due, voided_by) cannot be mass-assigned."""
    op = _make_user("operator")
    attacker_fake_id = str(uuid4())
    batch = SimpleNamespace(
        id=uuid4(),
        batch_name="Maths",
        default_monthly_fee=Decimal("2500.00"),
        is_active=True,
    )
    stu = SimpleNamespace(
        id=uuid4(),
        student_code="CP-2026-0001",
        full_name="Aarav Sharma",
        parent_name="Rajesh Sharma",
        parent_whatsapp="9876543210",
        batch_id=batch.id,
        monthly_fee_amount=Decimal("2500.00"),
    )
    inst = SimpleNamespace(
        id=op.institute_id,
        institute_name="ClassPulse",
        address="Bengaluru",
        phone="+91-9876543210",
        upi_id="cp@upi",
        plan_status="Active",
        trial_ends_at=None,
        is_active=True,
        created_by=None,
        updated_by=None,
        created_at=datetime.now(timezone.utc),
        updated_at=datetime.now(timezone.utc),
    )

    def exec_fn(stmt):
        sql = str(stmt)
        if "FROM users" in sql:
            return _FakeResult(value=op)
        if "FROM batches" in sql:
            return _FakeResult(value=batch)
        if "FROM students" in sql:
            if "students.normalized_full_name =" in sql:
                return _FakeResult(value=None)
            return _FakeResult(value=stu)
        if "FROM institutes" in sql:
            return _FakeResult(value=inst)
        if "nextval('student_code_seq')" in sql or "nextval('receipt_no_seq')" in sql:
            return _FakeResult(value=1)
        return _FakeResult(rows=[])

    _override_session(FakeSession(execute_fn=exec_fn))
    token, _ = create_access_token(
        user_id=op.id,
        email=op.email,
        full_name=op.full_name,
        role=op.role,
        institute_id=op.institute_id,
    )
    headers = {"Authorization": f"Bearer {token}"}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r_stu = await client.post(
            "/api/v1/students",
            json={
                "full_name": "Riya Verma",
                "parent_name": "Suresh Verma",
                "parent_whatsapp": "9876543212",
                "batch_id": str(batch.id),
                "billing_cycle_day": 5,
                "enrollment_date": "2026-12-01",
                # Attempted mass-assignment overrides:
                "student_code": "HACKED-9999",
                "created_by": attacker_fake_id,
                "updated_by": attacker_fake_id,
            },
            headers=headers,
        )
        assert r_stu.status_code == 201
        assert r_stu.json()["student_code"] != "HACKED-9999"
        assert r_stu.json()["created_by"] == str(op.id)

        r_rcpt = await client.post(
            "/api/v1/fees/receipts",
            json={
                "student_id": str(stu.id),
                "fee_month": "2026-12",
                "amount_paid": 1000,
                "payment_mode": "UPI",
                "payment_date": today_ist().isoformat(),
                # Attempted mass-assignment overrides:
                "amount_due": 1000,
                "status": "Paid",
                "receipt_no": "FAKE-0001",
                "created_by": attacker_fake_id,
            },
            headers=headers,
        )
        assert r_rcpt.status_code == 201
        assert r_rcpt.json()["amount_due"] == 2500.0
        assert r_rcpt.json()["status"] == "Partial"
        assert r_rcpt.json()["receipt_no"].startswith("RCPT-")
        assert r_rcpt.json()["created_by"] == str(op.id)

    app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_error_responses_do_not_leak_secrets_hashes_or_stack_traces() -> None:
    """Verify validation, 401, and 500 errors suppress stack traces, secrets, and password inputs."""
    _override_session(FakeSession(execute_fn=lambda _s: _FakeResult(value=None)))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r_422 = await client.post(
            "/api/v1/auth/login",
            json={"email": "not-an-email", "password": "MySecretPassword123!"},
        )
        assert r_422.status_code == 422
        assert "MySecretPassword123!" not in r_422.text
        assert "Traceback" not in r_422.text

    def _boom(_stmt):
        raise RuntimeError("psycopg sensitive connection string leak test")

    _override_session(FakeSession(execute_fn=_boom))
    async with AsyncClient(
        transport=ASGITransport(app=app, raise_app_exceptions=False), base_url="http://test"
    ) as client:
        r_500 = await client.post(
            "/api/v1/auth/login",
            json={"email": "admin@classpulse.local", "password": "Password@123"},
        )
        assert r_500.status_code == 500
        assert "psycopg" not in r_500.text
        assert "Traceback" not in r_500.text

    app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_vuln_007_login_constant_time_against_nonexistent_users() -> None:
    """VULN-007: Login must perform constant-time bcrypt verification for nonexistent emails to prevent timing enumeration."""
    active_user = _make_user("admin", email="real@classpulse.local")

    def exec_login(stmt):
        params = stmt.compile().params
        email_val = next(iter(params.values()), "")
        if email_val == active_user.email:
            return _FakeResult(value=active_user)
        return _FakeResult(value=None)

    _override_session(FakeSession(execute_fn=exec_login))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        t0 = time.perf_counter()
        await client.post(
            "/api/v1/auth/login",
            json={"email": "real@classpulse.local", "password": "WrongPassword!"},
        )
        existing_elapsed = time.perf_counter() - t0

        t1 = time.perf_counter()
        await client.post(
            "/api/v1/auth/login",
            json={"email": "missing@classpulse.local", "password": "WrongPassword!"},
        )
        missing_elapsed = time.perf_counter() - t1

    app.dependency_overrides.clear()
    # If dummy bcrypt is skipped, missing_elapsed is <10% of existing_elapsed (~2ms vs ~250ms).
    assert missing_elapsed >= existing_elapsed * 0.5, (
        f"VULN-007 timing side-channel detected: existing={existing_elapsed:.4f}s vs missing={missing_elapsed:.4f}s"
    )


@pytest.mark.asyncio
async def test_vuln_008_stale_jwt_invalidated_after_password_reset() -> None:
    """VULN-008: Previously issued JWT must be invalidated when admin resets the user's password."""
    admin = _make_user("admin", email="admin@classpulse.local")
    operator = _make_user(
        "operator", email="op@classpulse.local", institute_id=admin.institute_id
    )

    old_op_token, _ = create_access_token(
        user_id=operator.id,
        email=operator.email,
        full_name=operator.full_name,
        role=operator.role,
        institute_id=operator.institute_id,
    )

    def exec_fn(stmt):
        sql = str(stmt)
        if "FROM users" in sql:
            params = stmt.compile().params
            uid = next(iter(params.values()), None)
            if uid == admin.id:
                return _FakeResult(value=admin)
            if uid == operator.id:
                return _FakeResult(value=operator)
        return _FakeResult(value=None)

    _override_session(FakeSession(execute_fn=exec_fn))
    admin_token, _ = create_access_token(
        user_id=admin.id,
        email=admin.email,
        full_name=admin.full_name,
        role=admin.role,
        institute_id=admin.institute_id,
    )

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r_reset = await client.patch(
            f"/api/v1/users/{operator.id}",
            json={"password": "NewResetPassword@999"},
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert r_reset.status_code == 200

        # Old token issued before password reset must be rejected with 401
        r_stale = await client.get(
            "/api/v1/auth/me",
            headers={"Authorization": f"Bearer {old_op_token}"},
        )
        assert r_stale.status_code == 401, (
            "VULN-008: Stale JWT issued prior to password reset was still accepted!"
        )

    app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_vuln_009_login_rate_limiting_enforced() -> None:
    """VULN-009: Repeated failed login attempts must trigger HTTP 429 rate limiting."""
    _override_session(FakeSession(execute_fn=lambda _s: _FakeResult(value=None)))
    statuses: list[int] = []
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        for _ in range(15):
            resp = await client.post(
                "/api/v1/auth/login",
                json={"email": "bruteforce@classpulse.local", "password": "WrongPassword"},
            )
            statuses.append(resp.status_code)

    app.dependency_overrides.clear()
    assert 429 in statuses, (
        f"VULN-009: No rate limiting enforced across 15 rapid failed logins (statuses={statuses})"
    )


@pytest.mark.asyncio
async def test_vuln_011_security_headers_cors_wildcard_and_prod_docs() -> None:
    """VULN-011: Verify security response headers, production docs disabled, and CORS wildcard + credentials rejected."""
    _override_session(FakeSession(execute_fn=lambda _s: _FakeResult(value=1)))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.get("/api/v1/health")
        assert resp.status_code == 200
        assert resp.headers.get("x-content-type-options") == "nosniff", (
            "VULN-011: Missing X-Content-Type-Options: nosniff header"
        )
        assert resp.headers.get("x-frame-options") in ("DENY", "SAMEORIGIN"), (
            "VULN-011: Missing X-Frame-Options header"
        )

        # Production docs check (ENVIRONMENT defaults to 'production')
        if get_settings().ENVIRONMENT == "production":
            docs_resp = await client.get("/api/openapi.json")
            assert docs_resp.status_code == 404, (
                "VULN-011: /api/openapi.json exposed in production environment"
            )

    app.dependency_overrides.clear()

    # CORS wildcard with credentials should be rejected by Settings validator
    with pytest.raises(ValueError):
        Settings(
            DATABASE_URL="postgresql+asyncpg://u:p@localhost:5432/db",
            JWT_SECRET_KEY="a" * 32,
            CORS_ORIGINS="*",
        )


@pytest.mark.asyncio
async def test_vuln_013_whitespace_only_password_rejected() -> None:
    """VULN-013: Whitespace-only passwords (e.g. 8 spaces) must be rejected with 422."""
    admin = _make_user("admin")

    def exec_fn(stmt):
        sql = str(stmt)
        if "lower(users.email)" in sql:
            return _FakeResult(value=None)
        return _FakeResult(value=admin)

    _override_session(FakeSession(execute_fn=exec_fn))
    admin_token, _ = create_access_token(
        user_id=admin.id,
        email=admin.email,
        full_name=admin.full_name,
        role=admin.role,
        institute_id=admin.institute_id,
    )

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.post(
            "/api/v1/users",
            json={
                "full_name": "Space Pass User",
                "email": "spacepw@classpulse.local",
                "password": "        ",
                "role": "viewer",
            },
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert resp.status_code == 422, (
            f"VULN-013: Whitespace-only password accepted with HTTP {resp.status_code}"
        )

    app.dependency_overrides.clear()

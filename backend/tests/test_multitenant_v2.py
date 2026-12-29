"""Multi-tenant v2.0.0 tests: Flow A, Flow B, Super Admin, Lockout, and Tenant Isolation."""

from collections.abc import AsyncGenerator
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient

from app.core.database import get_db
from app.core.security import create_access_token, decode_access_token, hash_otp, hash_password
from app.main import app
from app.models.audit_log import AuditLog
from app.models.institute import Institute
from app.models.registration_otp import RegistrationOtp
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

    async def __aexit__(self, exc_type, _exc_val, _exc_tb):
        if exc_type is not None:
            self.session.rolled_back = True
        return False


class FakeSession:
    def __init__(self, execute_fn=None) -> None:
        self._execute_fn = execute_fn
        self.added: list[object] = []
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
        if self._execute_fn is None:
            return _FakeResult()
        return self._execute_fn(stmt)


def _override_db(session: FakeSession) -> None:
    async def _gen() -> AsyncGenerator[FakeSession, None]:
        yield session

    app.dependency_overrides[get_db] = _gen


def _make_user(role: str, institute_id=None, is_active: bool = True) -> User:
    now = datetime.now(timezone.utc)
    uid = uuid4()
    resolved_inst = None if role == "super_admin" else (institute_id or uuid4())
    return User(
        id=uid,
        institute_id=resolved_inst,
        full_name=f"Test {role}",
        email=f"{role}.{uid.hex[:6]}@classpulse.local",
        password_hash=hash_password("StrongPass@123"),
        role=role,
        is_active=is_active,
        token_version=1,
        created_by=None,
        updated_by=None,
        created_at=now,
        updated_at=now,
    )


def _auth_headers(user: User) -> dict[str, str]:
    token, _ = create_access_token(
        user_id=user.id,
        email=user.email,
        full_name=user.full_name,
        role=user.role,
        institute_id=user.institute_id,
        token_version=user.token_version,
    )
    return {"Authorization": f"Bearer {token}"}


def test_super_admin_jwt_allows_null_institute_id() -> None:
    """super_admin JWT must include institute_id=None and pass decode_access_token."""
    uid = uuid4()
    token, _ = create_access_token(
        user_id=uid,
        email="super@classpulse.local",
        full_name="Super Admin",
        role="super_admin",
        institute_id=None,
    )
    claims = decode_access_token(token)
    assert claims["role"] == "super_admin"
    assert claims["institute_id"] is None


@pytest.mark.asyncio
async def test_lockout_suspended_and_trial_expired_return_403() -> None:
    """REQ-021 / EDGE-022: Suspended or expired-trial institutes return 403 on login and /auth/me."""
    admin = _make_user("admin")
    now = datetime.now(timezone.utc)
    suspended_inst = SimpleNamespace(
        id=admin.institute_id,
        institute_name="Suspended Coaching",
        plan_status="Suspended",
        trial_ends_at=None,
        is_active=False,
    )
    expired_inst = SimpleNamespace(
        id=admin.institute_id,
        institute_name="Expired Trial Coaching",
        plan_status="Trial",
        trial_ends_at=now - timedelta(hours=1),
        is_active=True,
    )

    for inst_obj, expected_code in (
        (suspended_inst, "INSTITUTE_SUSPENDED"),
        (expired_inst, "TRIAL_EXPIRED"),
    ):
        def exec_fn(stmt, _inst=inst_obj):
            sql = str(stmt)
            if "FROM users" in sql:
                return _FakeResult(value=admin)
            if "FROM institutes" in sql:
                return _FakeResult(value=_inst)
            return _FakeResult(value=None)

        _override_db(FakeSession(execute_fn=exec_fn))
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            r_login = await client.post(
                "/api/v1/auth/login",
                json={"email": admin.email, "password": "StrongPass@123"},
            )
            assert r_login.status_code == 403
            assert r_login.json()["error_code"] == expected_code

            r_me = await client.get("/api/v1/auth/me", headers=_auth_headers(admin))
            assert r_me.status_code == 403
            assert r_me.json()["error_code"] == expected_code

    app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_flow_b_send_otp_cooldown_and_duplicate_email() -> None:
    """API-033 / REQ-020 / EDGE-020: Send-OTP enforces 409 on existing user and 429 on 60s cooldown."""
    now = datetime.now(timezone.utc)
    recent_otp = SimpleNamespace(id=uuid4(), email="new@inst.local", created_at=now - timedelta(seconds=15))

    # 1. Existing user -> 409
    def exec_dup(stmt):
        if "FROM users" in str(stmt):
            return _FakeResult(value=uuid4())
        return _FakeResult(value=None)

    _override_db(FakeSession(execute_fn=exec_dup))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r_dup = await client.post(
            "/api/v1/auth/register-institute/send-otp",
            json={"email": "existing@inst.local"},
        )
        assert r_dup.status_code == 409
        assert r_dup.json()["error_code"] == "EMAIL_ALREADY_EXISTS"

    # 2. Cooldown active -> 429
    def exec_cooldown(stmt):
        if "FROM users" in str(stmt):
            return _FakeResult(value=None)
        if "FROM registration_otps" in str(stmt):
            return _FakeResult(value=recent_otp)
        return _FakeResult(value=None)

    _override_db(FakeSession(execute_fn=exec_cooldown))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r_cool = await client.post(
            "/api/v1/auth/register-institute/send-otp",
            json={"email": "new@inst.local"},
        )
        assert r_cool.status_code == 429
        assert r_cool.json()["error_code"] == "OTP_COOLDOWN_ACTIVE"

    # 3. Happy path -> 200 and stores RegistrationOtp
    ok_session = FakeSession(execute_fn=lambda _s: _FakeResult(value=None))
    _override_db(ok_session)
    with patch("app.services.auth_service.send_registration_otp_email", new_callable=AsyncMock) as mock_mail:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            r_ok = await client.post(
                "/api/v1/auth/register-institute/send-otp",
                json={"email": "NewOwner@Inst.local"},
            )
            assert r_ok.status_code == 200
            body = r_ok.json()
            assert body["email"] == "newowner@inst.local"
            assert body["expires_in_seconds"] == 600
            assert body["cooldown_seconds"] == 60
            assert mock_mail.await_count == 1
            assert any(isinstance(x, RegistrationOtp) for x in ok_session.added)

    app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_flow_b_verify_otp_attempts_expiry_and_atomic_registration() -> None:
    """API-034 / REQ-020 / EDGE-019 / EDGE-020: Verify OTP handles wrong, expired, and valid OTP."""
    now = datetime.now(timezone.utc)
    valid_otp = RegistrationOtp(
        id=uuid4(),
        email="founder@bright.in",
        otp_hash=hash_otp("123456"),
        attempt_count=0,
        expires_at=now + timedelta(minutes=10),
        verified_at=None,
        created_at=now,
        updated_at=now,
    )
    payload = {
        "email": "founder@bright.in",
        "otp": "999999",
        "institute_name": "Bright Tutorials",
        "address": "10 MG Road, Pune",
        "phone": "9876543210",
        "upi_id": "bright@okicici",
        "full_name": "Ananya Rao",
        "password": "StrongPass@123",
    }

    def exec_fn(stmt):
        sql = str(stmt)
        if "FROM users" in sql:
            return _FakeResult(value=None)
        if "FROM registration_otps" in sql:
            return _FakeResult(value=valid_otp)
        return _FakeResult(value=None)

    session = FakeSession(execute_fn=exec_fn)
    _override_db(session)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # 1. Wrong OTP increments attempt_count and returns 400
        r_bad = await client.post("/api/v1/auth/register-institute/verify", json=payload)
        assert r_bad.status_code == 400
        assert r_bad.json()["error_code"] == "INVALID_OTP"
        assert valid_otp.attempt_count == 1

        # 2. Max attempts (5) -> 429
        valid_otp.attempt_count = 5
        r_cap = await client.post("/api/v1/auth/register-institute/verify", json=payload)
        assert r_cap.status_code == 429
        assert r_cap.json()["error_code"] == "OTP_MAX_ATTEMPTS_EXCEEDED"

        # 3. Expired OTP -> 410
        valid_otp.attempt_count = 0
        valid_otp.expires_at = now - timedelta(minutes=1)
        r_exp = await client.post("/api/v1/auth/register-institute/verify", json=payload)
        assert r_exp.status_code == 410
        assert r_exp.json()["error_code"] == "OTP_EXPIRED"

        # 4. Valid OTP -> 201 + Trial institute + admin user + audit_log + alert
        valid_otp.expires_at = now + timedelta(minutes=10)
        payload["otp"] = "123456"
        with patch("app.services.auth_service.send_super_admin_signup_alert", new_callable=AsyncMock) as mock_alert:
            r_ok = await client.post("/api/v1/auth/register-institute/verify", json=payload)
            assert r_ok.status_code == 201
            body = r_ok.json()
            assert body["institute"]["plan_status"] == "Trial"
            assert body["user"]["role"] == "admin"
            assert body["user"]["institute_id"] == body["institute"]["id"]
            assert mock_alert.await_count == 1
            assert any(isinstance(x, Institute) for x in session.added)
            assert any(isinstance(x, User) for x in session.added)
            assert any(
                isinstance(x, AuditLog) and x.action == "INSTITUTE_SELF_REGISTERED"
                for x in session.added
            )

    app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_super_admin_rbac_and_flow_a_lifecycle() -> None:
    """API-035..038 / REQ-018 / REQ-019: Super Admin endpoints enforce role and manage lifecycle."""
    super_admin = _make_user("super_admin")
    tenant_admin = _make_user("admin")
    now = datetime.now(timezone.utc)
    inst = Institute(
        id=uuid4(),
        institute_name="Alpha Academy",
        address="Bengaluru",
        phone="9876543210",
        upi_id="alpha@upi",
        plan_status="Trial",
        trial_ends_at=now + timedelta(days=5),
        is_active=True,
        institute_type="tuition",
        created_by=super_admin.id,
        updated_by=super_admin.id,
        created_at=now,
        updated_at=now,
    )

    # 1. Tenant admin blocked with 403 on /super-admin/*
    def exec_tenant(stmt):
        sql = str(stmt)
        if "FROM users" in sql:
            return _FakeResult(value=tenant_admin)
        if "FROM institutes" in sql:
            return _FakeResult(
                value=SimpleNamespace(
                    id=tenant_admin.institute_id,
                    plan_status="Active",
                    trial_ends_at=None,
                    is_active=True,
                )
            )
        return _FakeResult(value=None)

    _override_db(FakeSession(execute_fn=exec_tenant))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r_forbid = await client.get(
            "/api/v1/super-admin/institutes", headers=_auth_headers(tenant_admin)
        )
        assert r_forbid.status_code == 403

    # 2. Super Admin Flow A + list + suspend + extend-trial
    def exec_super(stmt):
        sql = str(stmt)
        if "count(institutes.id)" in sql:
            return _FakeResult(value=1)
        if "FROM institutes" in sql:
            if "WHERE institutes.id =" in sql:
                return _FakeResult(value=inst)
            return _FakeResult(rows=[(inst, 15, 3, 22)])
        if "FROM users" in sql:
            if "lower(users.email)" in sql:
                return _FakeResult(value=None)
            return _FakeResult(value=super_admin)
        return _FakeResult(value=None)

    session = FakeSession(execute_fn=exec_super)
    _override_db(session)
    sa_headers = _auth_headers(super_admin)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r_list = await client.get("/api/v1/super-admin/institutes", headers=sa_headers)
        assert r_list.status_code == 200
        item = r_list.json()["items"][0]
        assert item["active_student_count"] == 15
        assert item["staff_user_count"] == 3
        assert item["total_receipt_count"] == 22
        assert item["whatsapp_contact_url"] == "https://wa.me/919876543210"

        r_create = await client.post(
            "/api/v1/super-admin/institutes",
            json={
                "institute_name": "Beta Classes",
                "address": "45 Park St, Kolkata",
                "phone": "9876500001",
                "upi_id": "beta@upi",
                "plan_status": "Active",
                "admin_full_name": "Rohan Das",
                "admin_email": "rohan@beta.in",
                "admin_password": "StrongPass@123",
            },
            headers=sa_headers,
        )
        assert r_create.status_code == 201
        assert r_create.json()["admin_user"]["role"] == "admin"

        r_extend = await client.patch(
            f"/api/v1/super-admin/institutes/{inst.id}/extend-trial",
            json={"extend_days": 14, "reason": "Requested evaluation extension"},
            headers=sa_headers,
        )
        assert r_extend.status_code == 200

        r_suspend = await client.patch(
            f"/api/v1/super-admin/institutes/{inst.id}/status",
            json={"plan_status": "Suspended", "is_active": False, "reason": "Non-payment"},
            headers=sa_headers,
        )
        assert r_suspend.status_code == 200
        assert r_suspend.json()["plan_status"] == "Suspended"
        assert r_suspend.json()["is_active"] is False

        # Extending a Suspended institute must return 400
        r_ext_susp = await client.patch(
            f"/api/v1/super-admin/institutes/{inst.id}/extend-trial",
            json={"extend_days": 7},
            headers=sa_headers,
        )
        assert r_ext_susp.status_code == 400

    app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_api_035_returns_institute_type_after_patch_type() -> None:
    """API-035: GET /api/v1/super-admin/institutes returns institute_type (tuition/school)."""
    import os
    from pathlib import Path
    from urllib.parse import urlparse, urlunparse
    from dotenv import load_dotenv
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

    env_path = Path(__file__).resolve().parents[1] / ".env"
    load_dotenv(env_path)
    parsed = urlparse(os.getenv("DATABASE_URL", ""))
    if parsed.hostname not in ("localhost", "127.0.0.1"):
        pytest.skip("Non-localhost DATABASE_URL")

    scratch_url = urlunparse(
        parsed._replace(scheme="postgresql+asyncpg", path="/classpulse_slice2a_scratch")
    )
    engine = create_async_engine(scratch_url, pool_size=2, max_overflow=0)
    sf = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    now = datetime.now(timezone.utc)

    async with sf() as s:
        sa_user = User(
            id=uuid4(),
            institute_id=None,
            full_name="SA Type Test",
            email=f"sa.type.{uuid4().hex[:6]}@scratch.local",
            password_hash="$2b$12$dummyhashdummyhashdummyhashdummyhashdummyhashdummyhash",
            role="super_admin",
            is_active=True,
            token_version=1,
            created_at=now,
            updated_at=now,
        )
        inst_school = Institute(
            id=uuid4(),
            institute_name=f"SchoolTarget-{uuid4().hex[:6]}",
            address="Main Road",
            phone="9100000011",
            upi_id="schoolt@upi",
            plan_status="Active",
            is_active=True,
            institute_type="tuition",
            created_at=now,
            updated_at=now,
        )
        inst_tuition = Institute(
            id=uuid4(),
            institute_name=f"TuitionDefault-{uuid4().hex[:6]}",
            address="Side Road",
            phone="9100000022",
            upi_id="tuitiond@upi",
            plan_status="Active",
            is_active=True,
            institute_type="tuition",
            created_at=now,
            updated_at=now,
        )
        s.add_all([sa_user, inst_school, inst_tuition])
        await s.commit()

    async def _override():
        async with sf() as session:
            yield session

    app.dependency_overrides[get_db] = _override
    try:
        headers = _auth_headers(sa_user)
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            r_patch = await client.patch(
                f"/api/v1/super-admin/institutes/{inst_school.id}/type",
                headers=headers,
                json={"institute_type": "school"},
            )
            assert r_patch.status_code == 200, r_patch.text

            r_list = await client.get(
                "/api/v1/super-admin/institutes?page=1&page_size=100",
                headers=headers,
            )
            assert r_list.status_code == 200, r_list.text
            by_id = {item["id"]: item for item in r_list.json()["items"]}
            assert by_id[str(inst_school.id)]["institute_type"] == "school"
            assert by_id[str(inst_tuition.id)]["institute_type"] == "tuition"
    finally:
        app.dependency_overrides.clear()
        await engine.dispose()

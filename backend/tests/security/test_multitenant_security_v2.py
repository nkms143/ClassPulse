"""v2.0.0 Multi-Tenant Security Verification Tests (EDGE-017 through EDGE-022, REQ-018)."""

from collections.abc import AsyncGenerator
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient

from app.core.database import get_db
from app.core.security import create_access_token, hash_otp, hash_password
from app.core.utils import now_ist, today_ist
from app.main import app
from app.models.batch import Batch
from app.models.fee_receipt import FeeReceipt
from app.models.institute import Institute
from app.models.registration_otp import RegistrationOtp
from app.models.student import Student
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
        self.executed_stmts: list[object] = []
        self.rolled_back = False
        self.committed = False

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
        self.committed = True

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


def _make_institute(
    *,
    plan_status: str = "Active",
    is_active: bool = True,
    trial_ends_at: datetime | None = None,
    institute_type: str = "tuition",
) -> Institute:
    now = datetime.now(timezone.utc)
    return Institute(
        id=uuid4(),
        institute_name="Alpha Academy",
        address="100 MG Road, Bengaluru",
        phone="+91-9876543210",
        upi_id="alpha@upi",
        plan_status=plan_status,
        trial_ends_at=trial_ends_at,
        is_active=is_active,
        institute_type=institute_type,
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
        full_name=f"Sec {role.title()}",
        email=f"sec.{role}.{uid.hex[:6]}@classpulse.local",
        password_hash=hash_password("StrongPass@123"),
        role=role,
        is_active=is_active,
        token_version=1,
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


@pytest.mark.asyncio
async def test_edge_017_cross_tenant_idor_blocked_across_all_resources() -> None:
    """EDGE-017: Institute A user targeting Institute B IDs receives 404 across all tenant endpoints."""
    inst_a = _make_institute()
    admin_a = _make_user("admin", institute_id=inst_a.id)
    foreign_id = uuid4()

    def exec_fn(stmt):
        sql = str(stmt)
        if "FROM users" in sql and "users.id =" in sql and "users.institute_id =" not in sql:
            return _FakeResult(value=admin_a)
        if "FROM institutes" in sql:
            return _FakeResult(value=inst_a)
        # All tenant-scoped lookups filtered by institute_id != foreign_id return None
        return _FakeResult(value=None, rows=[])

    session = FakeSession(execute_fn=exec_fn)
    _override_db(session)
    headers = _token_for(admin_a)
    today = today_ist().isoformat()

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        cases = [
            ("PATCH", f"/api/v1/users/{foreign_id}", {"full_name": "Pwned"}),
            ("PATCH", f"/api/v1/batches/{foreign_id}", {"batch_name": "Pwned Batch"}),
            ("GET", f"/api/v1/students/{foreign_id}", None),
            ("PATCH", f"/api/v1/students/{foreign_id}", {"full_name": "Pwned Student"}),
            ("GET", f"/api/v1/attendance/sheet?batch_id={foreign_id}&attendance_date={today}", None),
            (
                "PUT",
                "/api/v1/attendance/bulk",
                {
                    "batch_id": str(foreign_id),
                    "attendance_date": today,
                    "records": [{"student_id": str(uuid4()), "status": "Present"}],
                },
            ),
            ("POST", f"/api/v1/attendance/{foreign_id}/absent-alert", {}),
            ("POST", f"/api/v1/fees/receipts/{foreign_id}/void", {"void_reason": "Cross-tenant void"}),
            ("GET", f"/api/v1/fees/receipts/{foreign_id}/pdf", None),
            ("GET", f"/api/v1/fees/reminder-link?student_id={foreign_id}&fee_month=2026-12", None),
            ("GET", f"/api/v1/reports/fees/export?fee_month=2026-12&batch_id={foreign_id}&format=csv", None),
            ("GET", f"/api/v1/reports/attendance/export?fee_month=2026-12&batch_id={foreign_id}&format=csv", None),
        ]
        for method, path, payload in cases:
            resp = await client.request(method, path, json=payload, headers=headers)
            assert resp.status_code == 404, f"Expected 404 on cross-tenant {method} {path}, got {resp.status_code}"

    # Verify every tenant-scoped query after auth actually included an institute_id predicate
    tenant_sqls = [
        str(s)
        for s in session.executed_stmts
        if any(
            tbl in str(s)
            for tbl in ("FROM batches", "FROM students", "FROM attendance", "FROM fee_receipts")
        )
    ]
    assert len(tenant_sqls) > 0
    for sql in tenant_sqls:
        assert "institute_id =" in sql, f"Missing institute_id filter in SQL: {sql}"

    app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_edge_018_institute_id_spoofing_ignored_and_jwt_mismatch_rejected() -> None:
    """EDGE-018: Client-supplied institute_id in body/query/header is ignored; JWT claim mismatch returns 401."""
    inst_a = _make_institute()
    spoofed_inst_id = uuid4()
    admin_a = _make_user("admin", institute_id=inst_a.id)

    def exec_fn(stmt):
        sql = str(stmt)
        if "FROM users" in sql and "users.id =" in sql:
            return _FakeResult(value=admin_a)
        if "FROM institutes" in sql:
            return _FakeResult(value=inst_a)
        if "FROM batches" in sql:
            return _FakeResult(value=None)
        return _FakeResult(value=None)

    session = FakeSession(execute_fn=exec_fn)
    _override_db(session)
    headers = {
        **_token_for(admin_a),
        "X-Institute-Id": str(spoofed_inst_id),
    }

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # Attempt to spoof institute_id in body, query param, and X-Institute-Id header
        resp = await client.post(
            f"/api/v1/batches?institute_id={spoofed_inst_id}",
            json={
                "batch_name": "Legit Batch",
                "default_monthly_fee": 1500,
                "institute_id": str(spoofed_inst_id),
            },
            headers=headers,
        )
        assert resp.status_code == 201

        created_batches = [obj for obj in session.added if isinstance(obj, Batch)]
        assert len(created_batches) == 1
        assert created_batches[0].institute_id == inst_a.id
        assert created_batches[0].institute_id != spoofed_inst_id

        # Forged JWT with mismatched institute_id claim must be rejected with 401
        forged_token, _ = create_access_token(
            user_id=admin_a.id,
            email=admin_a.email,
            full_name=admin_a.full_name,
            role=admin_a.role,
            institute_id=spoofed_inst_id,
            token_version=admin_a.token_version,
        )
        resp_forged = await client.get(
            "/api/v1/auth/me",
            headers={"Authorization": f"Bearer {forged_token}"},
        )
        assert resp_forged.status_code == 401

    app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_edge_019_020_flow_b_otp_expiry_reuse_bruteforce_and_cooldown() -> None:
    """EDGE-019/020: Expired, reused, brute-forced OTPs and rapid resends are rejected safely."""
    now = now_ist()
    email = "owner.sec@newinstitute.in"
    base_verify_payload = {
        "email": email,
        "otp": "123456",
        "institute_name": "New Sec Institute",
        "address": "123 Main Street, Pune",
        "phone": "9876543210",
        "upi_id": "newsec@upi",
        "full_name": "Owner Sec",
        "password": "StrongPassword@123",
    }

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # 1. Expired OTP -> 410 OTP_EXPIRED
        expired_otp = RegistrationOtp(
            id=uuid4(),
            email=email,
            otp_hash=hash_otp("123456"),
            attempt_count=0,
            expires_at=now - timedelta(seconds=5),
            verified_at=None,
            created_at=now - timedelta(minutes=11),
            updated_at=now - timedelta(minutes=11),
        )
        session_exp = FakeSession(
            execute_fn=lambda s: _FakeResult(value=expired_otp) if "FROM registration_otps" in str(s) else _FakeResult(value=None)
        )
        _override_db(session_exp)
        r_exp = await client.post("/api/v1/auth/register-institute/verify", json=base_verify_payload)
        assert r_exp.status_code == 410
        assert r_exp.json()["error_code"] == "OTP_EXPIRED"
        assert not any(isinstance(o, (Institute, User)) for o in session_exp.added)

        # 2. Already-used OTP -> 410 OTP_ALREADY_USED
        used_otp = RegistrationOtp(
            id=uuid4(),
            email=email,
            otp_hash=hash_otp("123456"),
            attempt_count=0,
            expires_at=now + timedelta(minutes=5),
            verified_at=now - timedelta(minutes=1),
            created_at=now - timedelta(minutes=2),
            updated_at=now - timedelta(minutes=1),
        )
        session_used = FakeSession(
            execute_fn=lambda s: _FakeResult(value=used_otp) if "FROM registration_otps" in str(s) else _FakeResult(value=None)
        )
        _override_db(session_used)
        r_used = await client.post("/api/v1/auth/register-institute/verify", json=base_verify_payload)
        assert r_used.status_code == 410
        assert r_used.json()["error_code"] == "OTP_ALREADY_USED"
        assert not any(isinstance(o, (Institute, User)) for o in session_used.added)

        # 3. Brute-force: 5th wrong guess locks record and returns 429; 6th guess (even valid) also returns 429
        brute_otp = RegistrationOtp(
            id=uuid4(),
            email=email,
            otp_hash=hash_otp("123456"),
            attempt_count=4,
            expires_at=now + timedelta(minutes=5),
            verified_at=None,
            created_at=now - timedelta(minutes=1),
            updated_at=now - timedelta(minutes=1),
        )
        session_brute = FakeSession(
            execute_fn=lambda s: _FakeResult(value=brute_otp) if "FROM registration_otps" in str(s) else _FakeResult(value=None)
        )
        _override_db(session_brute)
        r_5th = await client.post(
            "/api/v1/auth/register-institute/verify",
            json={**base_verify_payload, "otp": "000000"},
        )
        assert r_5th.status_code == 429
        assert r_5th.json()["error_code"] == "OTP_MAX_ATTEMPTS_EXCEEDED"
        assert brute_otp.attempt_count == 5

        r_6th_valid = await client.post(
            "/api/v1/auth/register-institute/verify",
            json=base_verify_payload,
        )
        assert r_6th_valid.status_code == 429
        assert r_6th_valid.json()["error_code"] == "OTP_MAX_ATTEMPTS_EXCEEDED"
        assert not any(isinstance(o, (Institute, User)) for o in session_brute.added)

        # 4. 60-second resend cooldown -> 429 OTP_COOLDOWN_ACTIVE
        recent_otp = RegistrationOtp(
            id=uuid4(),
            email=email,
            otp_hash=hash_otp("654321"),
            attempt_count=0,
            expires_at=now + timedelta(minutes=9),
            verified_at=None,
            created_at=now - timedelta(seconds=15),
            updated_at=now - timedelta(seconds=15),
        )
        session_cool = FakeSession(
            execute_fn=lambda s: _FakeResult(value=recent_otp) if "FROM registration_otps" in str(s) else _FakeResult(value=None)
        )
        _override_db(session_cool)
        with patch("app.services.auth_service.send_registration_otp_email") as mock_send:
            r_cool = await client.post(
                "/api/v1/auth/register-institute/send-otp",
                json={"email": email},
            )
            assert r_cool.status_code == 429
            assert r_cool.json()["error_code"] == "OTP_COOLDOWN_ACTIVE"
            mock_send.assert_not_called()

    app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_req_018_super_admin_pii_isolation_and_rbac_boundaries() -> None:
    """REQ-018: super_admin cannot access tenant PII endpoints; tenant roles cannot access /super-admin."""
    super_admin = _make_user("super_admin")
    inst = _make_institute()
    tenant_admin = _make_user("admin", institute_id=inst.id)
    tenant_op = _make_user("operator", institute_id=inst.id)
    tenant_viewer = _make_user("viewer", institute_id=inst.id)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # super_admin blocked from all tenant PII / operational endpoints
        def sa_exec(stmt):
            if "FROM users" in str(stmt):
                return _FakeResult(value=super_admin)
            return _FakeResult(value=None, rows=[])

        _override_db(FakeSession(execute_fn=sa_exec))
        sa_headers = _token_for(super_admin)

        for method, path in [
            ("GET", "/api/v1/students"),
            ("GET", f"/api/v1/students/{uuid4()}"),
            ("GET", "/api/v1/attendance"),
            ("GET", "/api/v1/fees/receipts"),
            ("GET", "/api/v1/fees/ledger?fee_month=2026-12"),
            ("GET", "/api/v1/reports/fees/export?fee_month=2026-12&format=csv"),
            ("GET", "/api/v1/reports/attendance/export?fee_month=2026-12&format=csv"),
            ("GET", "/api/v1/dashboard/summary"),
            ("GET", "/api/v1/audit-logs"),
            ("GET", "/api/v1/users"),
            ("GET", "/api/v1/batches"),
            ("GET", "/api/v1/settings/institute"),
        ]:
            resp = await client.request(method, path, headers=sa_headers)
            assert resp.status_code == 403, f"super_admin should get 403 on {method} {path}, got {resp.status_code}"

        # Tenant roles blocked from /api/v1/super-admin/*
        for user in (tenant_admin, tenant_op, tenant_viewer):
            def t_exec(stmt, u=user):
                if "FROM institutes" in str(stmt):
                    return _FakeResult(value=inst)
                return _FakeResult(value=u)

            _override_db(FakeSession(execute_fn=t_exec))
            t_headers = _token_for(user)
            for method, path, body in [
                ("GET", "/api/v1/super-admin/institutes", None),
                ("POST", "/api/v1/super-admin/institutes", {}),
                ("PATCH", f"/api/v1/super-admin/institutes/{inst.id}/status", {"plan_status": "Active", "is_active": True}),
                ("PATCH", f"/api/v1/super-admin/institutes/{inst.id}/extend-trial", {"extend_days": 7}),
            ]:
                resp = await client.request(method, path, json=body, headers=t_headers)
                assert resp.status_code == 403, f"{user.role} should get 403 on {method} {path}, got {resp.status_code}"

    app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_edge_022_expired_trial_and_suspended_institute_403_lockout() -> None:
    """EDGE-022: Suspended or trial-expired institutes get 403 on login and protected APIs; super_admin exempt."""
    expired_inst = _make_institute(
        plan_status="Trial",
        is_active=True,
        trial_ends_at=now_ist() - timedelta(hours=1),
    )
    suspended_inst = _make_institute(
        plan_status="Suspended",
        is_active=False,
        trial_ends_at=None,
    )
    expired_user = _make_user("admin", institute_id=expired_inst.id)
    suspended_user = _make_user("operator", institute_id=suspended_inst.id)
    super_admin = _make_user("super_admin")

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # 1. Expired trial -> 403 TRIAL_EXPIRED on login and protected endpoints
        def exp_exec(stmt):
            if "FROM institutes" in str(stmt):
                return _FakeResult(value=expired_inst)
            return _FakeResult(value=expired_user)

        _override_db(FakeSession(execute_fn=exp_exec))
        r_login_exp = await client.post(
            "/api/v1/auth/login",
            json={"email": expired_user.email, "password": "StrongPass@123"},
        )
        assert r_login_exp.status_code == 403
        assert r_login_exp.json()["error_code"] == "TRIAL_EXPIRED"

        r_api_exp = await client.get("/api/v1/students", headers=_token_for(expired_user))
        assert r_api_exp.status_code == 403
        assert r_api_exp.json()["error_code"] == "TRIAL_EXPIRED"

        # 2. Suspended institute -> 403 INSTITUTE_SUSPENDED on login and protected endpoints
        def susp_exec(stmt):
            if "FROM institutes" in str(stmt):
                return _FakeResult(value=suspended_inst)
            return _FakeResult(value=suspended_user)

        _override_db(FakeSession(execute_fn=susp_exec))
        r_login_susp = await client.post(
            "/api/v1/auth/login",
            json={"email": suspended_user.email, "password": "StrongPass@123"},
        )
        assert r_login_susp.status_code == 403
        assert r_login_susp.json()["error_code"] == "INSTITUTE_SUSPENDED"

        r_api_susp = await client.get("/api/v1/auth/me", headers=_token_for(suspended_user))
        assert r_api_susp.status_code == 403
        assert r_api_susp.json()["error_code"] == "INSTITUTE_SUSPENDED"

        # 3. super_admin remains exempt and can list institutes
        def sa_exec(stmt):
            sql = str(stmt)
            if "FROM users" in sql and "users.id =" in sql:
                return _FakeResult(value=super_admin)
            if "SELECT count(institutes.id)" in sql:
                return _FakeResult(value=1)
            return _FakeResult(rows=[(expired_inst, 0, 1, 0)])

        _override_db(FakeSession(execute_fn=sa_exec))
        r_sa = await client.get("/api/v1/super-admin/institutes", headers=_token_for(super_admin))
        assert r_sa.status_code == 200
        assert r_sa.json()["items"][0]["plan_status"] == "Trial"

    app.dependency_overrides.clear()

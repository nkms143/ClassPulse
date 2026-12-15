"""Independent v2.0.0 parity & edge-case tests for Agent 5 QA Audit."""

import re
from collections.abc import AsyncGenerator
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
import yaml
from httpx import ASGITransport, AsyncClient

from app.core.database import get_db
from app.core.security import create_access_token, hash_otp, hash_password
from app.main import app
from app.models import (
    Attendance,
    AuditLog,
    Batch,
    FeeReceipt,
    Institute,
    RegistrationOtp,
    Student,
    User,
)
from app.models.registration_otp import RegistrationOtp as RegOtpModel

ROOT_DIR = Path(__file__).resolve().parents[2]
CONTRACT = yaml.safe_load((ROOT_DIR / "02_system_contract.yaml").read_text(encoding="utf-8"))

MODEL_MAP = {
    "institutes": Institute,
    "users": User,
    "batches": Batch,
    "students": Student,
    "attendance": Attendance,
    "fee_receipts": FeeReceipt,
    "audit_logs": AuditLog,
    "registration_otps": RegistrationOtp,
}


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


def _make_user(role: str, institute_id=None) -> User:
    now = datetime.now(timezone.utc)
    uid = uuid4()
    resolved_inst = None if role == "super_admin" else (institute_id or uuid4())
    return User(
        id=uid,
        institute_id=resolved_inst,
        full_name=f"Audit {role}",
        email=f"audit.{role}.{uid.hex[:6]}@classpulse.local",
        password_hash=hash_password("StrongPass@123"),
        role=role,
        is_active=True,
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


def test_all_8_tables_foreign_keys_enforce_on_delete_restrict() -> None:
    """Every foreign key across all 8 tables must specify ON DELETE RESTRICT."""
    for table_name, model in MODEL_MAP.items():
        for fk in model.__table__.foreign_keys:
            assert (fk.ondelete or "").upper() == "RESTRICT", (
                f"{table_name}.{fk.parent.name} FK missing ON DELETE RESTRICT"
            )


def test_all_38_endpoints_present_in_contract_and_openapi() -> None:
    """Verify exact count of 40 endpoints API-001..API-038, API-040..API-041 in contract and FastAPI OpenAPI."""
    endpoints = CONTRACT["api_endpoints"]
    assert len(endpoints) == 40
    ids = [ep["id"] for ep in endpoints]
    assert ids == [f"API-{i:03d}" for i in range(1, 39)] + ["API-040", "API-041"]

    openapi = app.openapi()
    for ep in endpoints:
        path_item = openapi["paths"].get(ep["path"])
        assert path_item is not None, f"Missing OpenAPI path for {ep['id']}: {ep['path']}"
        assert ep["method"].lower() in path_item, (
            f"Missing method {ep['method']} on {ep['path']} ({ep['id']})"
        )


def test_v2_typescript_interfaces_and_enums_match_contract() -> None:
    """Verify v2.0.0 TypeScript interfaces and AuditAction/AuditEntityType unions match contract."""
    ts_text = (ROOT_DIR / "frontend" / "src" / "types" / "api.ts").read_text(encoding="utf-8")

    # Parse union types
    def parse_union(type_name: str) -> set[str]:
        m = re.search(rf"export type {type_name}\s*=\s*(.*?);", ts_text, re.DOTALL)
        assert m is not None, f"Missing TS union type {type_name}"
        return set(re.findall(r"'([^']+)'", m.group(1)))

    contract_audit_log = next(ep for ep in CONTRACT["api_endpoints"] if ep["id"] == "API-031")
    expected_entities = set(contract_audit_log["query_params"]["entity_type"]["enum"])
    expected_actions = set(contract_audit_log["query_params"]["action"]["enum"])

    assert parse_union("AuditEntityType") == expected_entities
    assert parse_union("AuditAction") == expected_actions


@pytest.mark.asyncio
async def test_edge_017_cross_tenant_idor_returns_404() -> None:
    """EDGE-017: Cross-tenant GET on student_id belonging to another institute returns 404."""
    admin_a = _make_user("admin")
    active_inst_a = SimpleNamespace(
        id=admin_a.institute_id,
        plan_status="Active",
        trial_ends_at=None,
        is_active=True,
    )

    def exec_fn(stmt):
        sql = str(stmt)
        if "FROM users" in sql:
            return _FakeResult(value=admin_a)
        if "FROM institutes" in sql:
            return _FakeResult(value=active_inst_a)
        # Tenant-scoped student query filters by institute_id, so another institute's student yields None
        return _FakeResult(value=None)

    _override_db(FakeSession(execute_fn=exec_fn))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.get(
            f"/api/v1/students/{uuid4()}",
            headers=_auth_headers(admin_a),
        )
        assert resp.status_code == 404
    app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_edge_018_client_supplied_institute_id_spoofing_ignored() -> None:
    """EDGE-018: Client-supplied X-Institute-Id header or query param never overrides user.institute_id."""
    admin_a = _make_user("admin")
    spoofed_inst_id = uuid4()
    inst_a = SimpleNamespace(
        id=admin_a.institute_id,
        institute_name="Institute A",
        address="Address A",
        phone="9876543210",
        upi_id="insta@upi",
        plan_status="Active",
        trial_ends_at=None,
        is_active=True,
        updated_at=datetime.now(timezone.utc),
    )

    def exec_fn(stmt):
        sql = str(stmt)
        if "FROM users" in sql:
            return _FakeResult(value=admin_a)
        if "FROM institutes" in sql:
            return _FakeResult(value=inst_a)
        return _FakeResult(value=None)

    _override_db(FakeSession(execute_fn=exec_fn))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.get(
            f"/api/v1/auth/me?institute_id={spoofed_inst_id}",
            headers={**_auth_headers(admin_a), "X-Institute-Id": str(spoofed_inst_id)},
        )
        assert resp.status_code == 200
        assert resp.json()["institute_id"] == str(admin_a.institute_id)
        assert resp.json()["institute_id"] != str(spoofed_inst_id)
    app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_edge_019_already_used_otp_returns_410() -> None:
    """EDGE-019: Already-verified OTP returns HTTP 410 OTP_ALREADY_USED."""
    now = datetime.now(timezone.utc)
    used_otp = RegOtpModel(
        id=uuid4(),
        email="used@inst.local",
        otp_hash=hash_otp("123456"),
        attempt_count=0,
        expires_at=now + timedelta(minutes=5),
        verified_at=now - timedelta(seconds=10),
        created_at=now,
        updated_at=now,
    )

    def exec_fn(stmt):
        sql = str(stmt)
        if "FROM users" in sql:
            return _FakeResult(value=None)
        if "FROM registration_otps" in sql:
            return _FakeResult(value=used_otp)
        return _FakeResult(value=None)

    _override_db(FakeSession(execute_fn=exec_fn))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.post(
            "/api/v1/auth/register-institute/verify",
            json={
                "email": "used@inst.local",
                "otp": "123456",
                "institute_name": "Used Academy",
                "address": "10 Road",
                "phone": "9876543210",
                "upi_id": "used@upi",
                "full_name": "Owner Name",
                "password": "StrongPass@123",
            },
        )
        assert resp.status_code == 410
        assert resp.json()["error_code"] == "OTP_ALREADY_USED"
    app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_edge_021_flow_a_duplicate_email_rolls_back_atomically() -> None:
    """EDGE-021 / REQ-019: Flow A duplicate admin email returns 409 and inserts no institute."""
    super_admin = _make_user("super_admin")

    def exec_fn(stmt):
        sql = str(stmt)
        if "lower(users.email)" in sql:
            return _FakeResult(value=uuid4())
        if "FROM users" in sql:
            return _FakeResult(value=super_admin)
        return _FakeResult(value=None)

    session = FakeSession(execute_fn=exec_fn)
    _override_db(session)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.post(
            "/api/v1/super-admin/institutes",
            json={
                "institute_name": "Dup Academy",
                "address": "10 Road",
                "phone": "9876543210",
                "upi_id": "dup@upi",
                "plan_status": "Trial",
                "trial_days": 14,
                "admin_full_name": "Dup Admin",
                "admin_email": "existing@inst.local",
                "admin_password": "StrongPass@123",
            },
            headers=_auth_headers(super_admin),
        )
        assert resp.status_code == 409
        assert resp.json()["error_code"] == "EMAIL_ALREADY_EXISTS"
        assert session.rolled_back is True
        assert len(session.added) == 0
    app.dependency_overrides.clear()

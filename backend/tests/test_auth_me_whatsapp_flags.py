"""Tests for /api/v1/auth/me WhatsApp automation flags (Slice 4a-2, API-002)."""

from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient

from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import create_access_token
from app.main import app


class _FakeScalarResult:
    def __init__(self, value):
        self._value = value

    def scalar_one_or_none(self):
        return self._value


class _FakeSession:
    def __init__(self, user, institute):
        self._user = user
        self._institute = institute

    async def execute(self, stmt):
        sql = str(stmt)
        if "FROM institutes" in sql:
            return _FakeScalarResult(self._institute)
        return _FakeScalarResult(self._user)

    def expunge(self, _obj):
        pass

    async def rollback(self):
        pass


def _make_inst(inst_id):
    now = datetime.now(timezone.utc)
    return SimpleNamespace(
        id=inst_id,
        institute_name="Pilot School",
        institute_type="school",
        plan_status="Active",
        trial_ends_at=None,
        is_active=True,
        created_at=now,
        updated_at=now,
    )


def _make_user(role, inst_id):
    now = datetime.now(timezone.utc)
    return SimpleNamespace(
        id=uuid4(),
        full_name=f"Test {role}",
        email=f"{role}@test.local",
        role=role,
        institute_id=inst_id,
        allow_multiple_classes=False,
        can_collect_fees=False,
        is_active=True,
        token_version=1,
        created_at=now,
        updated_at=now,
    )


def _auth_header(user):
    token, _ = create_access_token(
        user_id=user.id,
        email=user.email,
        full_name=user.full_name,
        role=user.role,
        institute_id=user.institute_id,
        token_version=1,
    )
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "role,flag_on,in_allowlist,window_days,expected_enabled,expected_window",
    [
        ("admin", True, True, 7, True, None),
        ("operator", True, True, 7, True, 7),
        ("operator", True, True, 3, True, 3),
        ("operator", True, True, 0, True, 0),
        ("operator", False, True, 7, False, None),
        ("operator", True, False, 7, False, None),
        ("teacher", True, True, 7, True, None),
        ("viewer", True, True, 7, True, None),
        ("super_admin", True, True, 7, False, None),
    ],
)
async def test_auth_me_whatsapp_automation_flags(
    monkeypatch,
    role,
    flag_on,
    in_allowlist,
    window_days,
    expected_enabled,
    expected_window,
):
    inst_id = uuid4()
    decoy_id = uuid4()
    inst = None if role == "super_admin" else _make_inst(inst_id)
    user = _make_user(role, None if role == "super_admin" else inst_id)

    allowlist_val = f"{inst_id},{decoy_id}" if in_allowlist else str(decoy_id)
    monkeypatch.setenv("WHATSAPP_AUTOMATION_ENABLED", "true" if flag_on else "false")
    monkeypatch.setenv("WHATSAPP_PILOT_INSTITUTE_IDS", allowlist_val)
    monkeypatch.setenv("WHATSAPP_OPERATOR_RECEIPT_WINDOW_DAYS", str(window_days))
    get_settings.cache_clear()

    async def _override_db():
        yield _FakeSession(user, inst)

    app.dependency_overrides[get_db] = _override_db
    try:
        async with AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://test",
        ) as client:
            resp = await client.get("/api/v1/auth/me", headers=_auth_header(user))
            assert resp.status_code == 200
            data = resp.json()
            assert data["whatsapp_automation_enabled"] is expected_enabled
            assert data["whatsapp_operator_receipt_window_days"] == expected_window

            # Ensure pilot allowlist never leaks in response text or JSON keys
            assert allowlist_val not in resp.text
            assert str(decoy_id) not in resp.text
            for key in data.keys():
                lk = key.lower()
                assert "allowlist" not in lk
                assert "pilot_institute" not in lk
    finally:
        app.dependency_overrides.clear()
        get_settings.cache_clear()

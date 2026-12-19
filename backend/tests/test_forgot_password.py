"""Tests for API-040/API-041 forgot-password OTP flow, cross-purpose isolation, and multipart emails."""

import logging
import smtplib
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient

from app.core.config import get_settings
from app.core.database import get_db
from app.core.exceptions import AppException
from app.core.security import create_access_token, hash_otp, verify_password
from app.main import app
from app.models.audit_log import AuditLog
from app.models.registration_otp import RegistrationOtp
from app.services.email_service import (
    _send_smtp_sync,
    send_password_changed_alert,
    send_password_reset_otp_email,
    send_registration_otp_email,
    send_super_admin_signup_alert,
)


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
        self.committed = False

    def begin(self):
        return _FakeTx()

    def add(self, obj):
        if getattr(obj, "id", None) is None:
            setattr(obj, "id", uuid4())
        self.added.append(obj)

    async def execute(self, stmt, *args, **kwargs):
        return self._execute_fn(stmt)

    async def flush(self):
        pass

    async def commit(self):
        self.committed = True

    async def rollback(self):
        pass

    def expunge(self, _obj):
        pass


def _override_db(session: _FakeSession) -> None:
    async def _gen():
        yield session

    app.dependency_overrides[get_db] = _gen


@pytest.mark.asyncio
async def test_forgot_password_send_otp_uniform_200_for_unknown_email() -> None:
    """API-040: Unknown email returns uniform 200 without creating OTP or sending email."""
    app.dependency_overrides.clear()

    def exec_fn(_stmt):
        return _FakeResult(value=None)

    session = _FakeSession(exec_fn)
    _override_db(session)

    with patch("app.services.auth_service.send_password_reset_otp_email") as mock_send:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            resp = await client.post(
                "/api/v1/auth/forgot-password/send-otp",
                json={"email": "nobody@example.com"},
            )

    assert resp.status_code == 200
    assert resp.json()["message"] == (
        "If an active account exists for this email, a 6-digit verification code has been sent."
    )
    assert session.added == []
    mock_send.assert_not_called()
    app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_forgot_password_send_otp_active_user_and_cooldown() -> None:
    """API-040: Active user gets password_reset OTP; repeat request within 60s returns 429."""
    app.dependency_overrides.clear()
    user_id = uuid4()

    def exec_ok(stmt):
        sql = str(stmt)
        if "FROM registration_otps" in sql:
            return _FakeResult(value=None)
        if "FROM users" in sql:
            return _FakeResult(value=user_id)
        return _FakeResult(value=None)

    session = _FakeSession(exec_ok)
    _override_db(session)

    with patch("app.services.auth_service.send_password_reset_otp_email") as mock_send:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            resp = await client.post(
                "/api/v1/auth/forgot-password/send-otp",
                json={"email": "admin@institute.com"},
            )

    assert resp.status_code == 200
    assert len(session.added) == 1
    otp_row = session.added[0]
    assert isinstance(otp_row, RegistrationOtp)
    assert otp_row.purpose == "password_reset"
    mock_send.assert_called_once()

    # Cooldown active within 60s -> 429
    recent_otp = SimpleNamespace(created_at=datetime.now(timezone.utc) - timedelta(seconds=10))

    def exec_cooldown(stmt):
        sql = str(stmt)
        if "FROM registration_otps" in sql:
            return _FakeResult(value=recent_otp)
        return _FakeResult(value=None)

    _override_db(_FakeSession(exec_cooldown))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp_429 = await client.post(
            "/api/v1/auth/forgot-password/send-otp",
            json={"email": "admin@institute.com"},
        )
    assert resp_429.status_code == 429
    assert resp_429.json()["error_code"] == "OTP_COOLDOWN_ACTIVE"
    app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_forgot_password_reset_success_revokes_tokens_and_audits() -> None:
    """API-041: Valid OTP updates password_hash, bumps token_version, logs PASSWORD_RESET, sends confirmation."""
    app.dependency_overrides.clear()
    now = datetime.now(timezone.utc)
    inst_id = uuid4()
    user = SimpleNamespace(
        id=uuid4(),
        institute_id=inst_id,
        full_name="Asha Rao",
        email="asha@institute.com",
        role="admin",
        password_hash="old-hash",
        token_version=2,
        is_active=True,
        updated_by=None,
        updated_at=now,
    )
    otp_row = SimpleNamespace(
        id=uuid4(),
        email="asha@institute.com",
        purpose="password_reset",
        otp_hash=hash_otp("123456"),
        attempt_count=0,
        expires_at=now + timedelta(minutes=8),
        verified_at=None,
        updated_by=None,
        updated_at=now,
    )

    def exec_fn(stmt):
        sql = str(stmt)
        if "FROM registration_otps" in sql:
            return _FakeResult(value=otp_row)
        if "FROM users" in sql:
            return _FakeResult(value=user)
        return _FakeResult(value=None)

    session = _FakeSession(exec_fn)
    _override_db(session)

    with patch("app.services.auth_service.send_password_changed_alert") as mock_alert:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            resp = await client.post(
                "/api/v1/auth/forgot-password/reset",
                json={
                    "email": "asha@institute.com",
                    "otp": "123456",
                    "new_password": "NewStrongPassword123",
                },
            )

    assert resp.status_code == 200
    assert verify_password("NewStrongPassword123", user.password_hash)
    assert user.token_version == 3
    assert otp_row.verified_at is not None
    audit_entries = [obj for obj in session.added if isinstance(obj, AuditLog)]
    assert len(audit_entries) == 1
    assert audit_entries[0].action == "PASSWORD_RESET"
    mock_alert.assert_called_once()
    app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_forgot_password_reset_super_admin_and_audit_constraint() -> None:
    """API-041: super_admin (institute_id=None) resets cleanly without audit_logs NOT NULL error, and ck_audit_logs_action allows PASSWORD_RESET."""
    app.dependency_overrides.clear()
    now = datetime.now(timezone.utc)
    super_admin = SimpleNamespace(
        id=uuid4(),
        institute_id=None,
        full_name="Platform Super Admin",
        email="super@classpulse.in",
        role="super_admin",
        password_hash="old-hash",
        token_version=1,
        is_active=True,
        updated_by=None,
        updated_at=now,
    )
    otp_row = SimpleNamespace(
        id=uuid4(),
        email="super@classpulse.in",
        purpose="password_reset",
        otp_hash=hash_otp("654321"),
        attempt_count=0,
        expires_at=now + timedelta(minutes=8),
        verified_at=None,
        updated_by=None,
        updated_at=now,
    )

    def exec_fn(stmt):
        sql = str(stmt)
        if "FROM registration_otps" in sql:
            return _FakeResult(value=otp_row)
        if "FROM users" in sql:
            return _FakeResult(value=super_admin)
        return _FakeResult(value=None)

    session = _FakeSession(exec_fn)
    _override_db(session)

    with patch("app.services.auth_service.send_password_changed_alert") as mock_alert:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            resp = await client.post(
                "/api/v1/auth/forgot-password/reset",
                json={
                    "email": "super@classpulse.in",
                    "otp": "654321",
                    "new_password": "SuperStrongPassword123",
                },
            )

    assert resp.status_code == 200
    assert verify_password("SuperStrongPassword123", super_admin.password_hash)
    assert super_admin.token_version == 2
    assert otp_row.verified_at is not None
    assert [obj for obj in session.added if isinstance(obj, AuditLog)] == []
    mock_alert.assert_called_once()

    # Verify AuditLog model check constraint includes PASSWORD_RESET
    action_ck = next(
        c for c in AuditLog.__table__.constraints if getattr(c, "name", None) == "ck_audit_logs_action"
    )
    assert "PASSWORD_RESET" in str(action_ck.sqltext)
    app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_forgot_password_reset_error_states_and_cross_purpose_isolation() -> None:
    """API-041 & cross-purpose: wrong OTP (400), expired (410), used (410), max attempts (429), cross-purpose isolation."""
    app.dependency_overrides.clear()
    now = datetime.now(timezone.utc)

    # 1. Wrong OTP -> 400 and attempt_count incremented
    otp_wrong = SimpleNamespace(
        id=uuid4(),
        email="u@institute.com",
        purpose="password_reset",
        otp_hash=hash_otp("654321"),
        attempt_count=0,
        expires_at=now + timedelta(minutes=8),
        verified_at=None,
        updated_at=now,
    )
    sess_wrong = _FakeSession(lambda _s: _FakeResult(value=otp_wrong))
    _override_db(sess_wrong)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r_400 = await client.post(
            "/api/v1/auth/forgot-password/reset",
            json={"email": "u@institute.com", "otp": "111111", "new_password": "Password123"},
        )
    assert r_400.status_code == 400
    assert r_400.json()["error_code"] == "INVALID_OTP"
    assert otp_wrong.attempt_count == 1
    assert sess_wrong.committed is True

    # 2. Expired OTP -> 410 OTP_EXPIRED
    otp_expired = SimpleNamespace(
        id=uuid4(),
        email="u@institute.com",
        purpose="password_reset",
        otp_hash=hash_otp("123456"),
        attempt_count=0,
        expires_at=now - timedelta(seconds=1),
        verified_at=None,
    )
    _override_db(_FakeSession(lambda _s: _FakeResult(value=otp_expired)))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r_exp = await client.post(
            "/api/v1/auth/forgot-password/reset",
            json={"email": "u@institute.com", "otp": "123456", "new_password": "Password123"},
        )
    assert r_exp.status_code == 410
    assert r_exp.json()["error_code"] == "OTP_EXPIRED"

    # 3. Already used OTP -> 410 OTP_ALREADY_USED
    otp_used = SimpleNamespace(
        id=uuid4(),
        email="u@institute.com",
        purpose="password_reset",
        otp_hash=hash_otp("123456"),
        attempt_count=0,
        expires_at=now + timedelta(minutes=5),
        verified_at=now,
    )
    _override_db(_FakeSession(lambda _s: _FakeResult(value=otp_used)))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r_used = await client.post(
            "/api/v1/auth/forgot-password/reset",
            json={"email": "u@institute.com", "otp": "123456", "new_password": "Password123"},
        )
    assert r_used.status_code == 410
    assert r_used.json()["error_code"] == "OTP_ALREADY_USED"

    # 4. 5th failed attempt -> 429 OTP_MAX_ATTEMPTS_EXCEEDED
    otp_max = SimpleNamespace(
        id=uuid4(),
        email="u@institute.com",
        purpose="password_reset",
        otp_hash=hash_otp("654321"),
        attempt_count=4,
        expires_at=now + timedelta(minutes=5),
        verified_at=None,
        updated_at=now,
    )
    _override_db(_FakeSession(lambda _s: _FakeResult(value=otp_max)))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r_max = await client.post(
            "/api/v1/auth/forgot-password/reset",
            json={"email": "u@institute.com", "otp": "111111", "new_password": "Password123"},
        )
    assert r_max.status_code == 429
    assert r_max.json()["error_code"] == "OTP_MAX_ATTEMPTS_EXCEEDED"

    # 5. Cross-purpose isolation: register_institute OTP must NOT match password_reset query (400 INVALID_OTP)
    def exec_cross_reset(stmt):
        sql = str(stmt)
        if "FROM registration_otps" in sql:
            assert "registration_otps.purpose =" in sql
            return _FakeResult(value=None)
        return _FakeResult(value=None)

    _override_db(_FakeSession(exec_cross_reset))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r_cross = await client.post(
            "/api/v1/auth/forgot-password/reset",
            json={"email": "u@institute.com", "otp": "123456", "new_password": "Password123"},
        )
    assert r_cross.status_code == 400
    assert r_cross.json()["error_code"] == "INVALID_OTP"

    # 6. Cross-purpose isolation: register-institute/verify also filters by purpose
    def exec_cross_register(stmt):
        sql = str(stmt)
        if "FROM users" in sql:
            return _FakeResult(value=None)
        if "FROM registration_otps" in sql:
            assert "registration_otps.purpose =" in sql
            return _FakeResult(value=None)
        return _FakeResult(value=None)

    _override_db(_FakeSession(exec_cross_register))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r_cross_reg = await client.post(
            "/api/v1/auth/register-institute/verify",
            json={
                "email": "u@institute.com",
                "otp": "123456",
                "institute_name": "Apex Academy",
                "address": "MG Road",
                "phone": "+91-9876543210",
                "upi_id": "apex@upi",
                "full_name": "Asha Rao",
                "password": "Password123",
            },
        )
    assert r_cross_reg.status_code == 400
    assert r_cross_reg.json()["error_code"] == "INVALID_OTP"
    app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_email_service_multipart_and_smtp_ssl_vs_starttls() -> None:
    """Verify multipart/alternative HTML+text emails, wa.me link, and port 465 vs 587 SMTP."""
    settings = get_settings()
    captured: list[tuple[str, str, str, str | None]] = []

    async def fake_dispatch(to_email, subject, text_body, event_name, html_body=None):
        captured.append((to_email, subject, text_body, html_body))

    now = datetime.now(timezone.utc)
    with (
        patch("app.services.email_service._dispatch_email", side_effect=fake_dispatch),
        patch.object(settings, "SUPER_ADMIN_EMAIL", "super@classpulse.in"),
    ):
        await send_registration_otp_email("reg@inst.com", "112233", 600)
        await send_password_reset_otp_email("rst@inst.com", "445566", 600)
        await send_password_changed_alert("rst@inst.com", "Asha Rao", now)
        await send_super_admin_signup_alert("Apex Academy", "owner@inst.com", "+91 98765-43210", now)

    assert len(captured) == 4
    for _, _, text_body, html_body in captured:
        assert text_body
        assert html_body is not None and "<html" in html_body
    # Super Admin alert includes clickable https://wa.me/919876543210 link
    assert "https://wa.me/919876543210" in captured[3][2]
    assert "https://wa.me/919876543210" in (captured[3][3] or "")

    # Port 465 -> SMTP_SSL
    ssl_mock = MagicMock()
    with (
        patch.object(settings, "SMTP_HOST", "smtp.example.com"),
        patch.object(settings, "SMTP_PORT", 465),
        patch.object(settings, "SMTP_USER", "u"),
        patch.object(settings, "SMTP_PASSWORD", "p"),
        patch("app.services.email_service.smtplib.SMTP_SSL", return_value=ssl_mock) as mock_ssl,
    ):
        _send_smtp_sync("a@b.com", "Subj", "Plain", "<p>HTML</p>")
        mock_ssl.assert_called_once_with("smtp.example.com", 465, timeout=10)
        sent_msg = ssl_mock.__enter__.return_value.send_message.call_args[0][0]
        assert sent_msg.is_multipart()
        assert sent_msg.get_content_type() == "multipart/alternative"

    # Port 587 -> SMTP + starttls
    tls_mock = MagicMock()
    with (
        patch.object(settings, "SMTP_HOST", "smtp.example.com"),
        patch.object(settings, "SMTP_PORT", 587),
        patch.object(settings, "SMTP_USE_TLS", True),
        patch.object(settings, "SMTP_USER", "u"),
        patch.object(settings, "SMTP_PASSWORD", "p"),
        patch("app.services.email_service.smtplib.SMTP", return_value=tls_mock) as mock_smtp,
    ):
        _send_smtp_sync("a@b.com", "Subj", "Plain", "<p>HTML</p>")
        mock_smtp.assert_called_once_with("smtp.example.com", 587, timeout=10)
        tls_mock.__enter__.return_value.starttls.assert_called_once()


@pytest.mark.asyncio
async def test_smtp_error_raises_502_email_delivery_failed_and_request_logging(caplog) -> None:
    """Track 2: SMTP errors raise 502 EMAIL_DELIVERY_FAILED in production, and middleware logs institute_id."""
    settings = get_settings()
    with (
        patch.object(settings, "SMTP_HOST", "smtp.example.com"),
        patch.object(settings, "ENVIRONMENT", "production"),
        patch(
            "app.services.email_service._send_smtp_sync",
            side_effect=smtplib.SMTPException("connection refused"),
        ),
    ):
        with pytest.raises(AppException) as exc_info:
            await send_registration_otp_email("user@example.com", "123456", 600)
        assert exc_info.value.status_code == 502
        assert exc_info.value.error_code == "EMAIL_DELIVERY_FAILED"

    app.dependency_overrides.clear()
    inst_id = uuid4()
    now = datetime.now(timezone.utc)
    user = SimpleNamespace(
        id=uuid4(),
        institute_id=inst_id,
        full_name="Log Tester",
        email="log@inst.com",
        role="admin",
        is_active=True,
        token_version=1,
        created_at=now,
        updated_at=now,
    )
    inst = SimpleNamespace(
        id=inst_id,
        institute_name="Log Academy",
        address="Bengaluru",
        phone="+91-9876543210",
        upi_id="log@upi",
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
            return _FakeResult(value=user)
        if "FROM institutes" in sql:
            return _FakeResult(value=inst)
        return _FakeResult(rows=[])

    _override_db(_FakeSession(exec_fn))
    token, _ = create_access_token(
        user_id=user.id,
        email=user.email,
        full_name=user.full_name,
        role=user.role,
        institute_id=user.institute_id,
    )
    with caplog.at_level(logging.INFO, logger="classpulse"):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            r = await client.get(
                "/api/v1/auth/me",
                headers={"Authorization": f"Bearer {token}"},
            )
    assert r.status_code == 200
    assert any(
        "http_request method=GET path=/api/v1/auth/me status=200" in rec.message
        and f"institute_id={inst_id}" in rec.message
        for rec in caplog.records
    )
    app.dependency_overrides.clear()

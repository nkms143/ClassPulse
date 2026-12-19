"""Adversarial security verification suite for ClassPulse v2.3.0 additions.

Covers the five v2.3.0 delta audit pillars:
1. Request Logging Middleware (no passwords, JWTs, OTPs, or PII leaked)
2. Single-Query get_current_user (Result tuple path enforces is_active, token_version,
   institute_id match, validate_institute_access, and 403 TRIAL_EXPIRED / INSTITUTE_SUSPENDED)
3. SMTP Error Handling (502 EMAIL_DELIVERY_FAILED leaks no credentials, host, or tracebacks)
4. Backup Script Hygiene & Gitignore (no hardcoded credentials/URLs, sslmode=require, backups/ ignored)
5. Frontend Onboarding Checklist Dismissal Key (localStorage scoped by user.institute_id)
"""

import logging
import smtplib
from collections.abc import AsyncGenerator
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.engine import Result
from starlette.requests import Request

from app.core.database import get_db
from app.core.dependencies import get_current_user
from app.core.exceptions import AppException
from app.core.security import create_access_token, hash_password
from app.core.utils import now_ist
from app.main import app
from app.models.institute import Institute
from app.models.user import User
from app.services.email_service import _dispatch_email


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

    def first(self):
        return self._rows[0] if self._rows else None

    def scalars(self):
        rows = self._rows

        class _Scalars:
            def all(self_inner):
                return rows

        return _Scalars()

    def all(self):
        return self._rows


class _FakeJoinedSqlResult(Result):
    """Test Result subclass exercising dependencies.py's single-query isinstance(result, Result) path."""

    def __init__(self, row):  # noqa: D107
        self._row = row

    def first(self):
        return self._row


class _FakeSession:
    def __init__(self, execute_fn=None) -> None:
        self._execute_fn = execute_fn
        self.rolled_back = False

    async def rollback(self) -> None:
        self.rolled_back = True

    def expunge(self, _obj: object) -> None:
        pass

    async def execute(self, stmt, *_args, **_kwargs):
        if self._execute_fn is None:
            return _FakeResult()
        return self._execute_fn(stmt)


def _override_db(session: _FakeSession) -> None:
    async def _gen() -> AsyncGenerator[_FakeSession, None]:
        yield session

    app.dependency_overrides[get_db] = _gen


def _make_institute(
    *,
    plan_status: str = "Active",
    is_active: bool = True,
    trial_ends_at: datetime | None = None,
) -> Institute:
    now = datetime.now(timezone.utc)
    return Institute(
        id=uuid4(),
        institute_name="V23 Alpha Academy",
        address="10 MG Road, Bengaluru",
        phone="+91-9876543210",
        upi_id="v23@upi",
        plan_status=plan_status,
        trial_ends_at=trial_ends_at,
        is_active=is_active,
        created_by=None,
        updated_by=None,
        created_at=now,
        updated_at=now,
    )


def _make_user(
    role: str = "admin",
    institute_id=None,
    *,
    is_active: bool = True,
    token_version: int = 1,
    password: str = "StrongPass@123",
) -> User:
    now = datetime.now(timezone.utc)
    uid = uuid4()
    resolved_inst = None if role == "super_admin" else (institute_id or uuid4())
    return User(
        id=uid,
        institute_id=resolved_inst,
        full_name=f"V23 {role.title()}",
        email=f"v23.{role}.{uid.hex[:6]}@classpulse.local",
        password_hash=hash_password(password),
        role=role,
        is_active=is_active,
        token_version=token_version,
        created_by=None,
        updated_by=None,
        created_at=now,
        updated_at=now,
    )


def _make_request() -> Request:
    return Request({"type": "http", "method": "GET", "path": "/api/v1/auth/me", "headers": []})


# ---------------------------------------------------------------------------
# 1. Request Logging Middleware Hygiene
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_v23_request_logging_middleware_redacts_secrets_and_pii(caplog) -> None:
    """http_request middleware logs only safe identifiers and never leaks passwords, JWTs, or query PII."""
    app.dependency_overrides.clear()
    inst = _make_institute()
    secret_pw = "UltraSecretPass!987"
    admin = _make_user("admin", institute_id=inst.id, password=secret_pw)

    def exec_fn(stmt):
        sql = str(stmt)
        if "FROM users" in sql and "JOIN institutes" in sql:
            return _FakeJoinedSqlResult((admin, inst))
        if "FROM users" in sql:
            return _FakeResult(value=admin)
        if "FROM institutes" in sql:
            return _FakeResult(value=inst)
        return _FakeResult(value=0, rows=[])

    _override_db(_FakeSession(execute_fn=exec_fn))
    token, _ = create_access_token(
        user_id=admin.id,
        email=admin.email,
        full_name=admin.full_name,
        role=admin.role,
        institute_id=admin.institute_id,
        token_version=admin.token_version,
    )
    caplog.set_level(logging.INFO, logger="classpulse")

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            r_login = await client.post(
                "/api/v1/auth/login",
                json={"email": admin.email, "password": secret_pw},
            )
            assert r_login.status_code == 200

            r_students = await client.get(
                "/api/v1/students?search=9876543210",
                headers={"Authorization": f"Bearer {token}"},
            )
            assert r_students.status_code == 200

        http_logs = [rec.getMessage() for rec in caplog.records if "http_request" in rec.getMessage()]
        assert len(http_logs) >= 2
        all_log_text = "\n".join(rec.getMessage() for rec in caplog.records)

        assert any(
            f"institute_id={inst.id}" in msg and f"user_id={admin.id}" in msg and "role=admin" in msg
            for msg in http_logs
        )
        assert any("method=POST path=/api/v1/auth/login status=200" in msg for msg in http_logs)

        assert secret_pw not in all_log_text
        assert token not in all_log_text
        assert "Bearer" not in all_log_text
        assert "9876543210" not in all_log_text
        assert admin.email not in all_log_text
    finally:
        app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# 2. Single-Query get_current_user Security Checks
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_v23_single_query_get_current_user_enforces_all_security_gates() -> None:
    """dependencies.py single-query Result path enforces active user, token_version, institute match, and plan status."""
    inst = _make_institute(plan_status="Active", is_active=True)
    user = _make_user("operator", institute_id=inst.id, is_active=True, token_version=2)

    token, _ = create_access_token(
        user_id=user.id,
        email=user.email,
        full_name=user.full_name,
        role=user.role,
        institute_id=user.institute_id,
        token_version=2,
    )
    creds = SimpleNamespace(scheme="Bearer", credentials=token)

    # 2a. Valid single-query tuple succeeds and populates safe request.state tags
    req_ok = _make_request()
    resolved = await get_current_user(
        req_ok,
        credentials=creds,
        db=_FakeSession(lambda _s: _FakeJoinedSqlResult((user, inst))),
    )
    assert resolved.id == user.id
    assert req_ok.state.auth_user_id == str(user.id)
    assert req_ok.state.auth_role == "operator"
    assert req_ok.state.auth_institute_id == str(inst.id)

    # 2b. Inactive user -> 401 UNAUTHORIZED
    inactive_user = _make_user("operator", institute_id=inst.id, is_active=False, token_version=2)
    inactive_user.id = user.id
    with pytest.raises(AppException) as exc_inactive:
        await get_current_user(
            _make_request(),
            credentials=creds,
            db=_FakeSession(lambda _s: _FakeJoinedSqlResult((inactive_user, inst))),
        )
    assert exc_inactive.value.status_code == 401

    # 2c. Stale token_version -> 401 UNAUTHORIZED
    bumped_user = _make_user("operator", institute_id=inst.id, is_active=True, token_version=3)
    bumped_user.id = user.id
    with pytest.raises(AppException) as exc_tv:
        await get_current_user(
            _make_request(),
            credentials=creds,
            db=_FakeSession(lambda _s: _FakeJoinedSqlResult((bumped_user, inst))),
        )
    assert exc_tv.value.status_code == 401

    # 2d. Tenant institute_id mismatch between JWT and DB -> 401 UNAUTHORIZED
    other_inst = _make_institute()
    moved_user = _make_user("operator", institute_id=other_inst.id, is_active=True, token_version=2)
    moved_user.id = user.id
    with pytest.raises(AppException) as exc_inst_mismatch:
        await get_current_user(
            _make_request(),
            credentials=creds,
            db=_FakeSession(lambda _s: _FakeJoinedSqlResult((moved_user, other_inst))),
        )
    assert exc_inst_mismatch.value.status_code == 401

    # 2e. Suspended / missing institute -> 403 INSTITUTE_SUSPENDED
    suspended_inst = _make_institute(plan_status="Suspended", is_active=False)
    for bad_inst in (None, suspended_inst):
        with pytest.raises(AppException) as exc_susp:
            await get_current_user(
                _make_request(),
                credentials=creds,
                db=_FakeSession(lambda _s, b=bad_inst: _FakeJoinedSqlResult((user, b))),
            )
        assert exc_susp.value.status_code == 403
        assert exc_susp.value.error_code == "INSTITUTE_SUSPENDED"

    # 2f. Expired Trial institute -> 403 TRIAL_EXPIRED
    expired_trial_inst = _make_institute(
        plan_status="Trial",
        is_active=True,
        trial_ends_at=now_ist() - timedelta(minutes=5),
    )
    with pytest.raises(AppException) as exc_trial:
        await get_current_user(
            _make_request(),
            credentials=creds,
            db=_FakeSession(lambda _s: _FakeJoinedSqlResult((user, expired_trial_inst))),
        )
    assert exc_trial.value.status_code == 403
    assert exc_trial.value.error_code == "TRIAL_EXPIRED"


# ---------------------------------------------------------------------------
# 3. SMTP Error Handling (502 EMAIL_DELIVERY_FAILED without Leaks)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_v23_smtp_error_502_no_credential_or_traceback_leak(caplog) -> None:
    """Production SMTP failure raises 502 EMAIL_DELIVERY_FAILED with zero secrets/hosts/tracebacks leaked."""
    secret_host = "smtp.internal-aiven-mail.example"
    secret_user = "smtp_service_acct_42"
    secret_pass = "SuperSecretSmtpPwd#2026"
    prod_settings = SimpleNamespace(
        ENVIRONMENT="production",
        SMTP_HOST=secret_host,
        SMTP_PORT=465,
        SMTP_USE_TLS=True,
        SMTP_USER=secret_user,
        SMTP_PASSWORD=secret_pass,
        SMTP_FROM_EMAIL="noreply@classpulse.local",
    )

    caplog.set_level(logging.WARNING, logger="classpulse")
    smtp_exc = smtplib.SMTPAuthenticationError(
        535,
        f"5.7.8 Auth failed for {secret_user} on {secret_host} password={secret_pass}".encode(),
    )

    with (
        patch("app.services.email_service.get_settings", return_value=prod_settings),
        patch("app.services.email_service._send_smtp_sync", side_effect=smtp_exc),
    ):
        with pytest.raises(AppException) as exc_info:
            await _dispatch_email(
                to_email="parent@example.com",
                subject="Verification Code",
                text_body="OTP: 123456",
                event_name="REGISTRATION_OTP",
            )

    err = exc_info.value
    assert err.status_code == 502
    assert err.error_code == "EMAIL_DELIVERY_FAILED"
    assert secret_pass not in err.detail
    assert secret_user not in err.detail
    assert secret_host not in err.detail
    assert "Traceback" not in err.detail

    warn_logs = "\n".join(rec.getMessage() for rec in caplog.records)
    assert "SMTPAuthenticationError" in warn_logs
    assert secret_pass not in warn_logs
    assert secret_user not in warn_logs
    assert secret_host not in warn_logs
    assert "123456" not in warn_logs


# ---------------------------------------------------------------------------
# 4. Backup Script Hygiene & Gitignore Verification
# ---------------------------------------------------------------------------


def test_v23_backup_script_no_hardcoded_secrets_and_gitignore() -> None:
    """backup_aiven.ps1 has no hardcoded credentials/URLs, enforces sslmode=require, and backups/ is gitignored."""
    repo_root = Path(__file__).resolve().parents[3]
    script_text = (repo_root / "backend" / "scripts" / "backup_aiven.ps1").read_text(encoding="utf-8")
    gitignore_lines = {
        line.strip()
        for line in (repo_root / ".gitignore").read_text(encoding="utf-8").splitlines()
    }

    assert "backups/" in gitignore_lines
    assert "*.dump" in gitignore_lines

    lowered = script_text.lower()
    assert "avnadmin" not in lowered
    assert "aivencloud.com" not in lowered
    assert "pgpassword" not in lowered
    assert "$env:DATABASE_URL" in script_text
    assert "sslmode=require" in script_text
    # Ensure pg_dump URL is never echoed to console logs
    assert "$PgUrl" not in "\n".join(
        line for line in script_text.splitlines() if "Write-Host" in line
    )


# ---------------------------------------------------------------------------
# 5. Frontend Onboarding Checklist Dismissal Key Tenant Scoping
# ---------------------------------------------------------------------------


def test_v23_frontend_onboarding_dismiss_key_scoped_by_institute() -> None:
    """DashboardPage scopes onboarding dismissal localStorage key by user?.institute_id and syncs on change."""
    repo_root = Path(__file__).resolve().parents[3]
    dashboard_tsx = (repo_root / "frontend" / "src" / "pages" / "DashboardPage.tsx").read_text(
        encoding="utf-8"
    )

    assert "classpulse_onboarding_dismissed_${user?.institute_id || 'default'}" in dashboard_tsx
    assert "window.localStorage.getItem(onboardingDismissKey)" in dashboard_tsx
    assert "window.localStorage.setItem(onboardingDismissKey, 'true')" in dashboard_tsx
    assert "[onboardingDismissKey]" in dashboard_tsx

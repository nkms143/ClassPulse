"""Tests for pre-enrollment attendance roster filtering and bulk upsert validation."""

from collections.abc import AsyncGenerator
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient

from app.core.database import get_db
from app.core.security import create_access_token, hash_password
from app.core.utils import today_ist
from app.main import app
from app.models.attendance import Attendance
from app.models.user import User


class _FakeResult:
    def __init__(self, value=None, rows=None):
        self._value = value
        self._rows = rows if rows is not None else []

    def scalar_one(self):
        return self._value

    def scalar_one_or_none(self):
        return self._value

    def scalars(self):
        rows = self._rows

        class _Scalars:
            def all(self_inner):
                return rows

        return _Scalars()


class _FakeTx:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return False


class _FakeSession:
    def __init__(self, execute_fn):
        self._execute_fn = execute_fn
        self.added = []
        self.stmts = []

    def begin(self):
        return _FakeTx()

    def add(self, obj):
        if getattr(obj, "id", None) is None:
            setattr(obj, "id", uuid4())
        self.added.append(obj)

    async def flush(self):
        pass

    async def rollback(self):
        pass

    def expunge(self, _obj):
        pass

    async def execute(self, stmt, *_args, **_kwargs):
        self.stmts.append(stmt)
        return self._execute_fn(stmt)


def _make_admin() -> User:
    now = datetime.now(timezone.utc)
    return User(
        id=uuid4(),
        institute_id=uuid4(),
        full_name="Roster Admin",
        email=f"roster.admin.{uuid4().hex[:6]}@classpulse.local",
        password_hash=hash_password("StrongPass@123"),
        role="admin",
        is_active=True,
        token_version=1,
        created_by=None,
        updated_by=None,
        created_at=now,
        updated_at=now,
    )


def _override_db(session: _FakeSession) -> None:
    async def _gen() -> AsyncGenerator[_FakeSession, None]:
        yield session

    app.dependency_overrides[get_db] = _gen


@pytest.mark.asyncio
async def test_attendance_sheet_roster_excludes_students_enrolled_after_date() -> None:
    """Roster query must filter Student.enrollment_date <= attendance_date (and respect batch.start_date)."""
    admin = _make_admin()
    today = today_ist()
    yesterday = today - timedelta(days=1)
    two_days_ago = today - timedelta(days=2)

    batch = SimpleNamespace(id=uuid4(), batch_name="Science Batch", is_active=True)
    stu_enrolled_before = SimpleNamespace(
        id=uuid4(),
        student_code="CP-2026-0001",
        full_name="Enrolled Earlier",
        parent_name="Parent One",
        parent_whatsapp="9876543210",
        batch_id=batch.id,
        enrollment_date=two_days_ago,
        status="Active",
    )
    stu_enrolled_today = SimpleNamespace(
        id=uuid4(),
        student_code="CP-2026-0002",
        full_name="Enrolled Today",
        parent_name="Parent Two",
        parent_whatsapp="9876543211",
        batch_id=batch.id,
        enrollment_date=today,
        status="Active",
    )
    all_students = [stu_enrolled_before, stu_enrolled_today]

    def exec_fn(stmt):
        sql = str(stmt)
        if "FROM users" in sql:
            return _FakeResult(value=admin)
        if "FROM institutes" in sql:
            return _FakeResult(
                value=SimpleNamespace(
                    id=admin.institute_id,
                    plan_status="Active",
                    trial_ends_at=None,
                    is_active=True,
                )
            )
        if "FROM batches" in sql:
            return _FakeResult(value=batch)
        if "FROM students" in sql:
            assert "students.enrollment_date <=" in sql
            params = stmt.compile().params
            date_param = next(v for v in params.values() if hasattr(v, "year"))
            filtered = [
                s for s in all_students if s.status == "Active" and s.enrollment_date <= date_param
            ]
            return _FakeResult(rows=filtered)
        return _FakeResult(rows=[])

    session = _FakeSession(exec_fn)
    _override_db(session)
    token, _ = create_access_token(
        user_id=admin.id,
        email=admin.email,
        full_name=admin.full_name,
        role="admin",
        institute_id=admin.institute_id,
    )
    headers = {"Authorization": f"Bearer {token}"}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # Yesterday: excludes stu_enrolled_today
        r_yest = await client.get(
            f"/api/v1/attendance/sheet?batch_id={batch.id}&attendance_date={yesterday.isoformat()}",
            headers=headers,
        )
        assert r_yest.status_code == 200
        yest_ids = [s["student_id"] for s in r_yest.json()["students"]]
        assert yest_ids == [str(stu_enrolled_before.id)]

        # Today: includes both
        r_today = await client.get(
            f"/api/v1/attendance/sheet?batch_id={batch.id}&attendance_date={today.isoformat()}",
            headers=headers,
        )
        assert r_today.status_code == 200
        today_ids = [s["student_id"] for s in r_today.json()["students"]]
        assert today_ids == [str(stu_enrolled_before.id), str(stu_enrolled_today.id)]

        # Batch with start_date after target date -> empty roster
        batch.start_date = today
        r_before_batch = await client.get(
            f"/api/v1/attendance/sheet?batch_id={batch.id}&attendance_date={yesterday.isoformat()}",
            headers=headers,
        )
        assert r_before_batch.status_code == 200
        assert r_before_batch.json()["students"] == []

    app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_bulk_attendance_rejects_pre_enrollment_date_with_422_and_allows_on_or_after() -> None:
    """PUT /api/v1/attendance/bulk returns 422 before enrollment_date and 200 on/after enrollment_date."""
    admin = _make_admin()
    today = today_ist()
    yesterday = today - timedelta(days=1)
    two_days_ago = today - timedelta(days=2)
    now = datetime.now(timezone.utc)

    batch = SimpleNamespace(id=uuid4(), batch_name="Maths Batch", is_active=True)
    student = SimpleNamespace(
        id=uuid4(),
        student_code="CP-2026-0010",
        full_name="Aarav Verma",
        parent_name="Suresh Verma",
        parent_whatsapp="9876543215",
        batch_id=batch.id,
        enrollment_date=yesterday,
        status="Active",
    )

    def exec_fn(stmt):
        sql = str(stmt)
        if "FROM users" in sql:
            return _FakeResult(value=admin)
        if "FROM institutes" in sql:
            return _FakeResult(
                value=SimpleNamespace(
                    id=admin.institute_id,
                    plan_status="Active",
                    trial_ends_at=None,
                    is_active=True,
                )
            )
        if "FROM batches" in sql:
            return _FakeResult(value=batch)
        if "FROM students" in sql:
            return _FakeResult(rows=[student])
        if "nextval('attendance_code_seq')" in sql:
            return _FakeResult(value=1)
        if "INSERT INTO attendance" in sql:
            params = stmt.compile().params
            att_date = next(v for v in params.values() if hasattr(v, "year"))
            att = Attendance(
                id=uuid4(),
                attendance_code=f"ATT-{att_date.strftime('%Y%m%d')}-00001",
                attendance_date=att_date,
                batch_id=batch.id,
                student_id=student.id,
                status="Present",
                marked_by=admin.id,
                alert_sent=False,
                alert_sent_at=None,
                created_by=admin.id,
                updated_by=admin.id,
                created_at=now,
                updated_at=now,
            )
            return _FakeResult(rows=[att])
        return _FakeResult(rows=[])

    _override_db(_FakeSession(exec_fn))
    token, _ = create_access_token(
        user_id=admin.id,
        email=admin.email,
        full_name=admin.full_name,
        role="admin",
        institute_id=admin.institute_id,
    )
    headers = {"Authorization": f"Bearer {token}"}

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # 1. Pre-enrollment date (two_days_ago < yesterday) -> 422
        r_pre = await client.put(
            "/api/v1/attendance/bulk",
            json={
                "batch_id": str(batch.id),
                "attendance_date": two_days_ago.isoformat(),
                "records": [{"student_id": str(student.id), "status": "Present"}],
            },
            headers=headers,
        )
        assert r_pre.status_code == 422
        assert r_pre.json()["detail"] == "Attendance date cannot be earlier than student enrollment date"

        # 2. Exact enrollment date (yesterday == yesterday) -> 200
        r_on = await client.put(
            "/api/v1/attendance/bulk",
            json={
                "batch_id": str(batch.id),
                "attendance_date": yesterday.isoformat(),
                "records": [{"student_id": str(student.id), "status": "Present"}],
            },
            headers=headers,
        )
        assert r_on.status_code == 200
        assert r_on.json()["total_processed"] == 1

        # 3. After enrollment date (today > yesterday) -> 200
        r_after = await client.put(
            "/api/v1/attendance/bulk",
            json={
                "batch_id": str(batch.id),
                "attendance_date": today.isoformat(),
                "records": [{"student_id": str(student.id), "status": "Present"}],
            },
            headers=headers,
        )
        assert r_after.status_code == 200
        assert r_after.json()["total_processed"] == 1

    app.dependency_overrides.clear()

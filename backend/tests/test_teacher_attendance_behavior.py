"""Behavioral tests for non-collecting teacher (can_collect_fees=False) across API-008, API-015..API-018."""

from collections.abc import AsyncGenerator
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.dialects import postgresql

from app.core.database import get_db
from app.core.security import create_access_token, hash_password
from app.core.utils import today_ist
from app.main import app
from app.models.attendance import Attendance
from app.models.audit_log import AuditLog
from app.models.batch import Batch
from app.models.institute import Institute
from app.models.student import Student
from app.models.teacher_assignment import TeacherClassAssignment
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


class _FakeTx:
    async def __aenter__(self):
        return self

    async def __aexit__(self, _exc_type, _exc_val, _exc_tb):
        return False


class FakeSession:
    def __init__(self, execute_fn) -> None:
        self._execute_fn = execute_fn
        self.added: list[object] = []

    def begin(self) -> _FakeTx:
        return _FakeTx()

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
        return None

    def expunge(self, _obj: object) -> None:
        return None

    async def rollback(self) -> None:
        return None

    async def execute(self, stmt, *_args, **_kwargs):
        sql = str(stmt.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))
        return self._execute_fn(stmt, sql)


def _token_for(user: User) -> dict[str, str]:
    tok, _ = create_access_token(
        user_id=user.id,
        institute_id=user.institute_id,
        role=user.role,
        email=user.email,
        full_name=user.full_name,
        token_version=user.token_version,
    )
    return {"Authorization": f"Bearer {tok}"}


def _build_fixture():
    now = datetime.now(timezone.utc)
    today = today_ist()
    inst = Institute(
        id=uuid4(),
        institute_name="Teacher Att Test School",
        phone="9876543210",
        address="12 Park Street",
        upi_id="att@upi",
        plan_status="Active",
        trial_ends_at=None,
        is_active=True,
        institute_type="school",
        features={},
        created_at=now,
        updated_at=now,
    )
    teacher = User(
        id=uuid4(),
        institute_id=inst.id,
        full_name="Class A Teacher",
        email="teacher.a@classpulse.local",
        password_hash=hash_password("Pass@1234"),
        role="teacher",
        is_active=True,
        token_version=1,
        can_collect_fees=False,
        allow_multiple_classes=False,
        created_at=now,
        updated_at=now,
    )
    batch_a = Batch(
        id=uuid4(),
        institute_id=inst.id,
        batch_name="Class A",
        schedule_description="Morning",
        default_monthly_fee=Decimal("1000.00"),
        academic_year="2026-27",
        is_active=True,
        created_by=teacher.id,
        updated_by=teacher.id,
        created_at=now,
        updated_at=now,
    )
    batch_b = Batch(
        id=uuid4(),
        institute_id=inst.id,
        batch_name="Class B",
        schedule_description="Afternoon",
        default_monthly_fee=Decimal("1200.00"),
        academic_year="2026-27",
        is_active=True,
        created_by=teacher.id,
        updated_by=teacher.id,
        created_at=now,
        updated_at=now,
    )
    stu_a = Student(
        id=uuid4(),
        institute_id=inst.id,
        student_code="STU-A01",
        full_name="Aarav A",
        batch_id=batch_a.id,
        parent_name="Parent A",
        parent_whatsapp="9876543210",
        enrollment_date=today - timedelta(days=30),
        monthly_fee_amount=Decimal("1000.00"),
        billing_cycle_day=5,
        status="Active",
        created_at=now,
        updated_at=now,
    )
    stu_b = Student(
        id=uuid4(),
        institute_id=inst.id,
        student_code="STU-B01",
        full_name="Bhavna B",
        batch_id=batch_b.id,
        parent_name="Parent B",
        parent_whatsapp="9876543211",
        enrollment_date=today - timedelta(days=30),
        monthly_fee_amount=Decimal("1200.00"),
        billing_cycle_day=5,
        status="Active",
        created_at=now,
        updated_at=now,
    )
    att_a_absent = Attendance(
        id=uuid4(),
        institute_id=inst.id,
        attendance_code="ATT-A-00001",
        attendance_date=today,
        batch_id=batch_a.id,
        student_id=stu_a.id,
        status="Absent",
        marked_by=teacher.id,
        alert_sent=False,
        alert_sent_at=None,
        created_by=teacher.id,
        updated_by=teacher.id,
        created_at=now,
        updated_at=now,
    )
    att_b_absent = Attendance(
        id=uuid4(),
        institute_id=inst.id,
        attendance_code="ATT-B-00001",
        attendance_date=today,
        batch_id=batch_b.id,
        student_id=stu_b.id,
        status="Absent",
        marked_by=teacher.id,
        alert_sent=False,
        alert_sent_at=None,
        created_by=teacher.id,
        updated_by=teacher.id,
        created_at=now,
        updated_at=now,
    )
    return inst, teacher, batch_a, batch_b, stu_a, stu_b, att_a_absent, att_b_absent, today, now


@pytest.mark.asyncio
async def test_non_collecting_teacher_daily_attendance_and_class_scoping() -> None:
    """Verify API-008, API-015..API-018 for a non-collecting teacher assigned to class A only."""
    app.dependency_overrides.clear()
    inst, teacher, batch_a, batch_b, stu_a, stu_b, att_a, att_b, today, now = _build_fixture()
    seq_no = 1

    def execute_fn(_stmt, sql: str):
        nonlocal seq_no
        if "FROM users" in sql:
            return _FakeResult(value=teacher)
        if "FROM institutes" in sql:
            return _FakeResult(value=inst)
        if "FROM batches" in sql:
            if "LEFT OUTER JOIN" in sql:
                return _FakeResult(rows=[(batch_a, 1)])
            if str(batch_b.id) in sql:
                return _FakeResult(value=batch_b)
            return _FakeResult(value=batch_a)
        if "FROM teacher_class_assignments" in sql:
            # Assigned to batch_a only
            if str(batch_b.id) in sql:
                return _FakeResult(value=None, rows=[batch_a.id])
            if str(batch_a.id) in sql:
                return _FakeResult(value=uuid4(), rows=[batch_a.id])
            return _FakeResult(rows=[batch_a.id])
        if "FROM students" in sql:
            if str(stu_a.id) in sql:
                return _FakeResult(rows=[stu_a])
            if str(batch_a.id) in sql:
                return _FakeResult(rows=[stu_a])
            if str(batch_b.id) in sql:
                return _FakeResult(rows=[stu_b])
            return _FakeResult(rows=[stu_a])
        if "nextval('attendance_code_seq')" in sql:
            seq_no += 1
            return _FakeResult(value=seq_no)
        if sql.startswith("INSERT INTO attendance"):
            upserted = Attendance(
                id=uuid4(),
                institute_id=inst.id,
                attendance_code=f"ATT-UP-{seq_no:05d}",
                attendance_date=today,
                batch_id=batch_a.id,
                student_id=stu_a.id,
                status="Present",
                marked_by=teacher.id,
                alert_sent=False,
                alert_sent_at=None,
                created_by=teacher.id,
                updated_by=teacher.id,
                created_at=now,
                updated_at=now,
            )
            return _FakeResult(rows=[upserted])
        if "FROM attendance" in sql:
            if "JOIN students" in sql and "JOIN batches" in sql and "FOR UPDATE" in sql:
                if str(att_b.id) in sql:
                    return _FakeResult(value=(att_b, stu_b, batch_b))
                return _FakeResult(value=(att_a, stu_a, batch_a))
            if "count(" in sql.lower():
                return _FakeResult(value=1)
            if "JOIN users" in sql:
                return _FakeResult(
                    rows=[
                        (
                            att_a,
                            batch_a.batch_name,
                            stu_a.student_code,
                            stu_a.full_name,
                            stu_a.parent_whatsapp,
                            teacher.full_name,
                            batch_a.academic_year,
                        )
                    ]
                )
            return _FakeResult(rows=[att_a])
        return _FakeResult(value=None, rows=[])

    session = FakeSession(execute_fn)

    async def _override_db() -> AsyncGenerator[FakeSession, None]:
        yield session

    app.dependency_overrides[get_db] = _override_db
    hdrs = _token_for(teacher)
    yesterday = today - timedelta(days=1)
    two_days_ago = today - timedelta(days=2)
    tomorrow = today + timedelta(days=1)

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # 1. API-008: returns ONLY class A and omits default_monthly_fee
            r_batches = await client.get("/api/v1/batches", headers=hdrs)
            assert r_batches.status_code == 200
            items = r_batches.json()["items"]
            assert len(items) == 1
            assert items[0]["id"] == str(batch_a.id)
            assert "default_monthly_fee" not in items[0]

            # 2. API-015: GET /api/v1/attendance/sheet
            r_sh_today = await client.get(
                f"/api/v1/attendance/sheet?batch_id={batch_a.id}&attendance_date={today.isoformat()}",
                headers=hdrs,
            )
            assert r_sh_today.status_code == 200
            assert r_sh_today.json()["is_editable"] is True

            r_sh_yest = await client.get(
                f"/api/v1/attendance/sheet?batch_id={batch_a.id}&attendance_date={yesterday.isoformat()}",
                headers=hdrs,
            )
            assert r_sh_yest.status_code == 200
            assert r_sh_yest.json()["is_editable"] is True

            r_sh_old = await client.get(
                f"/api/v1/attendance/sheet?batch_id={batch_a.id}&attendance_date={two_days_ago.isoformat()}",
                headers=hdrs,
            )
            assert r_sh_old.status_code == 200
            assert r_sh_old.json()["is_editable"] is False

            r_sh_fut = await client.get(
                f"/api/v1/attendance/sheet?batch_id={batch_a.id}&attendance_date={tomorrow.isoformat()}",
                headers=hdrs,
            )
            assert r_sh_fut.status_code == 422
            assert r_sh_fut.json()["error_code"] == "FUTURE_ATTENDANCE_DATE"

            r_sh_b = await client.get(
                f"/api/v1/attendance/sheet?batch_id={batch_b.id}&attendance_date={today.isoformat()}",
                headers=hdrs,
            )
            assert r_sh_b.status_code == 403
            assert r_sh_b.json()["error_code"] == "FORBIDDEN"

            # 3. API-016: PUT /api/v1/attendance/bulk
            for target_dt in (today, yesterday):
                session.added.clear()
                r_bulk = await client.put(
                    "/api/v1/attendance/bulk",
                    json={
                        "batch_id": str(batch_a.id),
                        "attendance_date": target_dt.isoformat(),
                        "records": [{"student_id": str(stu_a.id), "status": "Present"}],
                    },
                    headers=hdrs,
                )
                assert r_bulk.status_code == 200
                audits = [o for o in session.added if isinstance(o, AuditLog)]
                assert len(audits) == 1
                assert audits[0].actor_role == "teacher"

            r_bulk_old = await client.put(
                "/api/v1/attendance/bulk",
                json={
                    "batch_id": str(batch_a.id),
                    "attendance_date": two_days_ago.isoformat(),
                    "records": [{"student_id": str(stu_a.id), "status": "Present"}],
                },
                headers=hdrs,
            )
            assert r_bulk_old.status_code == 403
            assert r_bulk_old.json()["error_code"] == "DATE_WINDOW_FORBIDDEN"

            r_bulk_fut = await client.put(
                "/api/v1/attendance/bulk",
                json={
                    "batch_id": str(batch_a.id),
                    "attendance_date": tomorrow.isoformat(),
                    "records": [{"student_id": str(stu_a.id), "status": "Present"}],
                },
                headers=hdrs,
            )
            assert r_bulk_fut.status_code == 422
            assert r_bulk_fut.json()["error_code"] == "FUTURE_ATTENDANCE_DATE"

            r_bulk_b = await client.put(
                "/api/v1/attendance/bulk",
                json={
                    "batch_id": str(batch_b.id),
                    "attendance_date": today.isoformat(),
                    "records": [{"student_id": str(stu_b.id), "status": "Present"}],
                },
                headers=hdrs,
            )
            assert r_bulk_b.status_code == 403
            assert r_bulk_b.json()["error_code"] == "FORBIDDEN"

            # 4. API-017: GET /api/v1/attendance
            r_logs_a = await client.get("/api/v1/attendance", headers=hdrs)
            assert r_logs_a.status_code == 200
            log_items = r_logs_a.json()["items"]
            assert len(log_items) == 1
            assert log_items[0]["batch_id"] == str(batch_a.id)

            r_logs_b = await client.get(f"/api/v1/attendance?batch_id={batch_b.id}", headers=hdrs)
            assert r_logs_b.status_code == 403
            assert r_logs_b.json()["error_code"] == "FORBIDDEN"

            # 5. API-018: POST /api/v1/attendance/{id}/absent-alert
            r_alert_a = await client.post(
                f"/api/v1/attendance/{att_a.id}/absent-alert", headers=hdrs
            )
            assert r_alert_a.status_code == 200
            assert r_alert_a.json()["alert_sent"] is True

            r_alert_b = await client.post(
                f"/api/v1/attendance/{att_b.id}/absent-alert", headers=hdrs
            )
            assert r_alert_b.status_code == 403
            assert r_alert_b.json()["error_code"] == "FORBIDDEN"
    finally:
        app.dependency_overrides.clear()

"""Regression tests for pre-release smoke-test bug: API-039 prior-dues with monthly non-Tuition overrides."""

from collections.abc import AsyncGenerator
from datetime import date, datetime, timezone
from decimal import Decimal
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.dialects import postgresql

from app.core.database import get_db
from app.core.security import create_access_token, hash_password
from app.core.utils import today_ist
from app.main import app
from app.models.batch import Batch
from app.models.fee_head import FeeHead
from app.models.fee_receipt import FeeReceipt
from app.models.institute import Institute
from app.models.student import Student
from app.models.student_fee_override import StudentFeeOverride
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


def _setup_fixture():
    now = datetime.now(timezone.utc)
    inst = Institute(
        id=uuid4(),
        institute_name="Smoke Test School",
        phone="9876543210",
        address="10 MG Road",
        upi_id="smoke@upi",
        plan_status="Active",
        trial_ends_at=None,
        is_active=True,
        institute_type="school",
        features={},
        created_at=now,
        updated_at=now,
    )
    admin = User(
        id=uuid4(),
        institute_id=inst.id,
        full_name="Smoke Admin",
        email="admin.smoke@classpulse.local",
        password_hash=hash_password("Pass@1234"),
        role="admin",
        is_active=True,
        token_version=1,
        can_collect_fees=False,
        allow_multiple_classes=False,
        created_at=now,
        updated_at=now,
    )
    batch = Batch(
        id=uuid4(),
        institute_id=inst.id,
        batch_name="Class 5",
        schedule_description="Morning",
        default_monthly_fee=Decimal("1000.00"),
        academic_year="2026-27",
        is_active=True,
        created_by=admin.id,
        updated_by=admin.id,
        created_at=now,
        updated_at=now,
    )
    stu = Student(
        id=uuid4(),
        institute_id=inst.id,
        student_code="CP-2026-0016",
        full_name="Smoke Student",
        batch_id=batch.id,
        parent_name="Parent",
        parent_whatsapp="9876543210",
        enrollment_date=date(2026, 11, 1),
        monthly_fee_amount=Decimal("1000.00"),
        billing_cycle_day=5,
        status="Active",
        created_at=now,
        updated_at=now,
    )
    tuition = FeeHead(
        id=uuid4(),
        institute_id=inst.id,
        head_name="Tuition Fee",
        default_amount=Decimal("1000.00"),
        is_monthly=True,
        is_system_default=True,
        is_active=True,
        created_at=now,
        updated_at=now,
    )
    bus = FeeHead(
        id=uuid4(),
        institute_id=inst.id,
        head_name="Bus-Fee",
        default_amount=Decimal("150.00"),
        is_monthly=True,
        is_system_default=False,
        is_active=True,
        created_at=now,
        updated_at=now,
    )
    bus_ov_dec = StudentFeeOverride(
        id=uuid4(),
        institute_id=inst.id,
        student_id=stu.id,
        fee_head_id=bus.id,
        is_enrolled=True,
        amount=Decimal("150.00"),
        effective_from=date(2026, 12, 1),
        created_by=admin.id,
        updated_by=admin.id,
        created_at=now,
        updated_at=now,
    )
    return inst, admin, batch, stu, tuition, bus, bus_ov_dec


@pytest.mark.asyncio
async def test_api_019_and_069_exclude_bus_fee_before_effective_from() -> None:
    """API-019 excludes Bus-Fee in 2026-11 and API-069 returns 422 NOT_ENROLLED_IN_FEE_HEAD with 0 inserts/nextval."""
    app.dependency_overrides.clear()
    inst, admin, batch, stu, tuition, bus, bus_ov_dec = _setup_fixture()
    nextval_calls = 0

    def execute_fn(_stmt, sql: str):
        nonlocal nextval_calls
        if "FROM users" in sql:
            return _FakeResult(value=admin)
        if "FROM institutes" in sql:
            return _FakeResult(value=inst)
        if "FROM batches" in sql:
            return _FakeResult(value=batch)
        if "FROM students" in sql:
            if "JOIN batches" in sql:
                return _FakeResult(rows=[(stu, batch.batch_name, batch.academic_year)])
            return _FakeResult(value=stu)
        if "FROM fee_heads" in sql:
            return _FakeResult(value=bus if str(bus.id) in sql else tuition)
        if "FROM student_fee_overrides" in sql:
            # 2026-11 query has effective_from <= '2026-11-01', so Dec override does not match
            if "'2026-11-01'" in sql:
                return _FakeResult(value=None, rows=[])
            return _FakeResult(value=bus_ov_dec, rows=[bus_ov_dec])
        if "nextval('receipt_no_seq')" in sql:
            nextval_calls += 1
            return _FakeResult(value=nextval_calls)
        return _FakeResult(value=None, rows=[])

    session = FakeSession(execute_fn)

    async def _override_db() -> AsyncGenerator[FakeSession, None]:
        yield session

    app.dependency_overrides[get_db] = _override_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            r_ledger = await client.get(
                f"/api/v1/fees/ledger?fee_month=2026-11&fee_head_id={bus.id}",
                headers=_token_for(admin),
            )
            assert r_ledger.status_code == 200
            assert r_ledger.json()["items"] == []

            r_bulk = await client.post(
                "/api/v1/fees/receipts/bulk",
                json={
                    "student_id": str(stu.id),
                    "payment_mode": "Cash",
                    "payment_date": today_ist().isoformat(),
                    "idempotency_key": "bus-nov-reject-01",
                    "items": [{"fee_head_id": str(bus.id), "fee_month": "2026-11", "amount_paid": 150}],
                },
                headers=_token_for(admin),
            )
            assert r_bulk.status_code == 422
            assert r_bulk.json()["error_code"] == "NOT_ENROLLED_IN_FEE_HEAD"
            assert nextval_calls == 0
            assert len(session.added) == 0
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_api_039_prior_dues_respects_monthly_non_tuition_overrides_and_keeps_tuition_unchanged() -> None:
    """API-039 resolves monthly non-Tuition overrides per month (opt-in date, rate change, unenroll) and leaves Tuition unchanged."""
    app.dependency_overrides.clear()
    inst, admin, batch, stu, tuition, bus, bus_ov_dec = _setup_fixture()
    now = datetime.now(timezone.utc)
    bus_ov_feb_rate = StudentFeeOverride(
        id=uuid4(),
        institute_id=inst.id,
        student_id=stu.id,
        fee_head_id=bus.id,
        is_enrolled=True,
        amount=Decimal("200.00"),
        effective_from=date(2027, 2, 1),
        created_by=admin.id,
        updated_by=admin.id,
        created_at=now,
        updated_at=now,
    )
    bus_ov_feb_stop = StudentFeeOverride(
        id=uuid4(),
        institute_id=inst.id,
        student_id=stu.id,
        fee_head_id=bus.id,
        is_enrolled=False,
        amount=Decimal("150.00"),
        effective_from=date(2027, 2, 1),
        created_by=admin.id,
        updated_by=admin.id,
        created_at=now,
        updated_at=now,
    )

    state: dict[str, list[StudentFeeOverride] | list[FeeReceipt]] = {
        "overrides": [bus_ov_dec],
        "receipts": [],
    }

    def execute_fn(_stmt, sql: str):
        if "FROM users" in sql:
            return _FakeResult(value=admin)
        if "FROM institutes" in sql:
            return _FakeResult(value=inst)
        if "FROM students" in sql:
            return _FakeResult(rows=[(stu, batch.batch_name, batch.academic_year)])
        if "FROM fee_heads" in sql:
            return _FakeResult(value=bus if str(bus.id) in sql else tuition)
        if "FROM student_fee_overrides" in sql:
            return _FakeResult(rows=list(state["overrides"]))
        if "FROM fee_receipts" in sql:
            return _FakeResult(rows=list(state["receipts"]))
        return _FakeResult(rows=[])

    session = FakeSession(execute_fn)

    async def _override_db() -> AsyncGenerator[FakeSession, None]:
        yield session

    app.dependency_overrides[get_db] = _override_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # 1. before_month=2026-12 (checks Nov only) -> Bus-Fee NOT listed
            r_nov = await client.get(
                f"/api/v1/fees/prior-dues?before_month=2026-12&fee_head_id={bus.id}",
                headers=_token_for(admin),
            )
            assert r_nov.status_code == 200
            assert r_nov.json()["items"] == []
            assert Decimal(str(r_nov.json()["total_prior_due_amount"])) == Decimal("0.00")

            # 2. before_month=2027-01 (checks Nov & Dec) -> Dec only (150.00)
            r_dec = await client.get(
                f"/api/v1/fees/prior-dues?before_month=2027-01&fee_head_id={bus.id}",
                headers=_token_for(admin),
            )
            assert r_dec.status_code == 200
            assert len(r_dec.json()["items"]) == 1
            assert r_dec.json()["items"][0]["overdue_months"] == ["2026-12"]
            assert Decimal(str(r_dec.json()["items"][0]["prior_due_amount"])) == Decimal("150.00")

            # 3. Mid-year rate change (150 from Dec, 200 from Feb), before_month=2027-04 -> 150+150+200+200 = 700
            state["overrides"] = [bus_ov_dec, bus_ov_feb_rate]
            r_rate = await client.get(
                f"/api/v1/fees/prior-dues?before_month=2027-04&fee_head_id={bus.id}",
                headers=_token_for(admin),
            )
            assert r_rate.status_code == 200
            assert r_rate.json()["items"][0]["overdue_months"] == ["2026-12", "2027-01", "2027-02", "2027-03"]
            assert Decimal(str(r_rate.json()["items"][0]["prior_due_amount"])) == Decimal("700.00")

            # 4. Unenroll row (is_enrolled=False from Feb), before_month=2027-04 -> Dec & Jan only (300.00)
            state["overrides"] = [bus_ov_dec, bus_ov_feb_stop]
            r_stop = await client.get(
                f"/api/v1/fees/prior-dues?before_month=2027-04&fee_head_id={bus.id}",
                headers=_token_for(admin),
            )
            assert r_stop.status_code == 200
            assert r_stop.json()["items"][0]["overdue_months"] == ["2026-12", "2027-01"]
            assert Decimal(str(r_stop.json()["items"][0]["prior_due_amount"])) == Decimal("300.00")

            # 5. Tuition (fee_head_id omitted), before_month=2027-01 -> Nov & Dec unchanged (2000.00)
            r_tui = await client.get(
                "/api/v1/fees/prior-dues?before_month=2027-01",
                headers=_token_for(admin),
            )
            assert r_tui.status_code == 200
            assert r_tui.json()["items"][0]["overdue_months"] == ["2026-11", "2026-12"]
            assert Decimal(str(r_tui.json()["items"][0]["prior_due_amount"])) == Decimal("2000.00")
    finally:
        app.dependency_overrides.clear()

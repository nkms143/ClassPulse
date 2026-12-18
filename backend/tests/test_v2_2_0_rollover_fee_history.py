"""Focused tests for ClassPulse v2.2.0: student_fee_history, non_billing_months, rollover, and audit filters."""

from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient

from app.core.database import get_db
from app.core.security import create_access_token
from app.main import app
from app.models.audit_log import AuditLog
from app.models.batch import Batch
from app.models.non_billing_month import NonBillingMonth
from app.models.rollover import RolloverRun, StudentPromotion
from app.models.student_fee_history import StudentFeeHistory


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
    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        return False


class _FakeSession:
    def __init__(self, execute_fn):
        self._execute_fn = execute_fn
        self.added: list[object] = []

    def begin(self):
        return _FakeTx()

    def add(self, obj):
        if getattr(obj, "id", None) is None:
            setattr(obj, "id", uuid4())
        now = datetime.now(timezone.utc)
        if getattr(obj, "created_at", None) is None:
            setattr(obj, "created_at", now)
        if getattr(obj, "updated_at", None) is None:
            setattr(obj, "updated_at", now)
        self.added.append(obj)

    async def execute(self, stmt, *args, **kwargs):
        return self._execute_fn(stmt)

    async def flush(self):
        pass

    async def rollback(self):
        pass

    def expunge(self, _obj):
        pass


def _make_user(role: str = "admin", institute_id=None):
    return SimpleNamespace(
        id=uuid4(),
        institute_id=institute_id or uuid4(),
        full_name="Admin User",
        email=f"{role}@school.com",
        role=role,
        is_active=True,
        token_version=1,
    )


def _make_institute(inst_id):
    now = datetime.now(timezone.utc)
    return SimpleNamespace(
        id=inst_id,
        institute_name="Bright Future School",
        address="Bengaluru",
        phone="+91-9876543210",
        upi_id="school@upi",
        plan_status="Active",
        trial_ends_at=None,
        is_active=True,
        institute_type="school",
        features={},
        created_by=None,
        updated_by=None,
        created_at=now,
        updated_at=now,
    )


def _auth_headers(user) -> dict[str, str]:
    token, _ = create_access_token(
        user_id=user.id,
        email=user.email,
        full_name=user.full_name,
        role=user.role,
        institute_id=user.institute_id,
    )
    return {"Authorization": f"Bearer {token}"}


def _override_db(session: _FakeSession) -> None:
    async def _gen():
        yield session

    app.dependency_overrides[get_db] = _gen


@pytest.mark.asyncio
async def test_fee_increase_on_promotion_preserves_unpaid_prior_month_at_old_rate() -> None:
    """Fee rate increase on promotion keeps unpaid prior months at old student_fee_history rate."""
    app.dependency_overrides.clear()
    admin = _make_user("admin")
    inst = _make_institute(admin.institute_id)
    batch_new_id = uuid4()
    stu = SimpleNamespace(
        id=uuid4(),
        institute_id=admin.institute_id,
        student_code="CP-2026-0001",
        full_name="Aarav",
        batch_id=batch_new_id,
        monthly_fee_amount=Decimal("2500.00"),  # new rate after promotion
        enrollment_date=date(2026, 10, 1),
        status="Active",
    )
    # 2026-10..2026-11 at 1500.00, 2026-12+ at 2500.00
    hist = [
        SimpleNamespace(
            student_id=stu.id,
            batch_id=uuid4(),
            monthly_fee_amount=Decimal("1500.00"),
            effective_from=date(2026, 10, 1),
            effective_to=date(2026, 11, 30),
        ),
        SimpleNamespace(
            student_id=stu.id,
            batch_id=batch_new_id,
            monthly_fee_amount=Decimal("2500.00"),
            effective_from=date(2026, 12, 1),
            effective_to=None,
        ),
    ]

    def exec_fn(stmt):
        sql = str(stmt)
        if "FROM users" in sql:
            return _FakeResult(value=admin)
        if "FROM institutes" in sql:
            return _FakeResult(value=inst)
        if "FROM students" in sql:
            return _FakeResult(rows=[(stu, "Class 6")])
        if "FROM student_fee_history" in sql:
            return _FakeResult(rows=hist)
        if "FROM fee_receipts" in sql or "FROM non_billing_months" in sql:
            return _FakeResult(rows=[])
        return _FakeResult(rows=[])

    _override_db(_FakeSession(exec_fn))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        resp = await client.get(
            "/api/v1/fees/prior-dues?before_month=2026-12",
            headers=_auth_headers(admin),
        )

    assert resp.status_code == 200
    data = resp.json()
    # 2 unpaid months (2026-10, 2026-11) at old rate 1500.00 each = 3000.00 (NOT 5000.00)
    assert Decimal(str(data["total_prior_due_amount"])) == Decimal("3000.00")
    assert data["items"][0]["overdue_months"] == ["2026-10", "2026-11"]
    app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_non_billing_months_skips_prior_dues_and_reminder_link() -> None:
    """Non-billing months are excluded from prior-dues and reminder-link checks."""
    app.dependency_overrides.clear()
    admin = _make_user("admin")
    inst = _make_institute(admin.institute_id)
    batch_id = uuid4()
    stu = SimpleNamespace(
        id=uuid4(),
        institute_id=admin.institute_id,
        student_code="CP-2026-0002",
        full_name="Diya",
        parent_name="Raj",
        parent_whatsapp="9876543210",
        batch_id=batch_id,
        monthly_fee_amount=Decimal("2000.00"),
        enrollment_date=date(2026, 10, 1),
        status="Active",
    )

    # Mark 2026-11 as institute-wide non-billing month
    nb_rows = [(None, "2026-11")]

    def exec_fn(stmt):
        sql = str(stmt)
        if "FROM users" in sql:
            return _FakeResult(value=admin)
        if "FROM institutes" in sql:
            return _FakeResult(value=inst)
        if "FROM students" in sql:
            if "students.id =" in sql:
                return _FakeResult(value=stu)
            return _FakeResult(rows=[(stu, "Class 5")])
        if "FROM non_billing_months" in sql:
            return _FakeResult(rows=nb_rows)
        if "FROM student_fee_history" in sql or "FROM fee_receipts" in sql:
            return _FakeResult(rows=[])
        return _FakeResult(rows=[])

    _override_db(_FakeSession(exec_fn))
    headers = _auth_headers(admin)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r_prior = await client.get("/api/v1/fees/prior-dues?before_month=2026-12", headers=headers)
        assert r_prior.status_code == 200
        # Only 2026-10 is due (2000.00); 2026-11 is skipped as non-billing
        assert Decimal(str(r_prior.json()["total_prior_due_amount"])) == Decimal("2000.00")
        assert r_prior.json()["items"][0]["overdue_months"] == ["2026-10"]

        # Reminder link for non-billing month 2026-11 returns 400 NO_BALANCE_DUE
        r_rem = await client.get(
            f"/api/v1/fees/reminder-link?student_id={stu.id}&fee_month=2026-11",
            headers=headers,
        )
        assert r_rem.status_code == 400
        assert r_rem.json()["error_code"] == "NO_BALANCE_DUE"
    app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_rollover_preview_no_mutations_and_execute_idempotent() -> None:
    """API-053 preview mutates nothing; API-054 execute is idempotent on duplicate idempotency_key."""
    app.dependency_overrides.clear()
    admin = _make_user("admin")
    inst = _make_institute(admin.institute_id)
    b_src = SimpleNamespace(
        id=uuid4(),
        institute_id=admin.institute_id,
        batch_name="Class 5",
        schedule_description="Morning",
        default_monthly_fee=Decimal("1500.00"),
        is_active=True,
        academic_year="2026-27",
    )
    b_dst = SimpleNamespace(
        id=uuid4(),
        institute_id=admin.institute_id,
        batch_name="Class 6",
        schedule_description="Morning",
        default_monthly_fee=Decimal("2000.00"),
        is_active=True,
        academic_year="2027-28",
    )
    stu = SimpleNamespace(
        id=uuid4(),
        institute_id=admin.institute_id,
        student_code="CP-2026-0005",
        full_name="Kabir",
        batch_id=b_src.id,
        monthly_fee_amount=Decimal("1500.00"),
        enrollment_date=date(2026, 6, 1),
        status="Active",
        updated_by=admin.id,
        updated_at=datetime.now(timezone.utc),
    )
    open_hist = SimpleNamespace(
        id=uuid4(),
        student_id=stu.id,
        batch_id=b_src.id,
        monthly_fee_amount=Decimal("1500.00"),
        effective_from=date(2026, 6, 1),
        effective_to=None,
    )

    completed_run = None

    def exec_fn(stmt):
        sql = str(stmt)
        if "FROM users" in sql:
            return _FakeResult(value=admin)
        if "FROM institutes" in sql:
            return _FakeResult(value=inst)
        if "FROM rollover_runs" in sql:
            if "rollover_runs.idempotency_key =" in sql:
                return _FakeResult(value=completed_run)
            return _FakeResult(value=completed_run)
        if "FROM student_promotions" in sql:
            return _FakeResult(rows=["promote"])
        if "FROM batches" in sql:
            if "batches.id =" in sql:
                return _FakeResult(value=b_src)
            return _FakeResult(rows=[b_src, b_dst])
        if "FROM students" in sql:
            if "count(students.id)" in sql:
                return _FakeResult(value=0)
            if "GROUP BY students.batch_id" in sql:
                return _FakeResult(rows=[(b_src.id, 1)])
            return _FakeResult(rows=[stu])
        if "FROM student_fee_history" in sql:
            return _FakeResult(rows=[open_hist])
        if "FROM non_billing_months" in sql or "FROM fee_receipts" in sql:
            return _FakeResult(rows=[])
        return _FakeResult(rows=[])

    session = _FakeSession(exec_fn)
    _override_db(session)
    headers = _auth_headers(admin)

    preview_payload = {
        "from_academic_year": "2026-27",
        "to_academic_year": "2027-28",
        "first_billable_month": "2027-04",
        "batch_mappings": [
            {
                "from_batch_id": str(b_src.id),
                "to_batch_id": str(b_dst.id),
                "new_default_monthly_fee": 2000,
                "archive_source_batch": True,
            }
        ],
        "student_actions": [
            {
                "student_id": str(stu.id),
                "action": "promote",
                "to_batch_id": str(b_dst.id),
                "new_monthly_fee_amount": 2000,
            }
        ],
    }

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # 1. Preview -> zero mutations
        r_prev = await client.post("/api/v1/rollover/preview", json=preview_payload, headers=headers)
        assert r_prev.status_code == 200
        assert session.added == []
        assert r_prev.json()["summary"]["promote_count"] == 1
        assert len(r_prev.json()["fee_changes"]) == 1
        assert len(r_prev.json()["batches_to_archive"]) == 1

        # 2. Execute -> creates RolloverRun, StudentPromotion, closes old fee history, opens new fee history
        exec_payload = {**preview_payload, "idempotency_key": "rollover-2026-27-001"}
        r_exec = await client.post("/api/v1/rollover/execute", json=exec_payload, headers=headers)
        assert r_exec.status_code == 200
        assert r_exec.json()["run"]["status"] == "completed"
        assert r_exec.json()["promotion_summary"]["promote_count"] == 1
        assert stu.batch_id == b_dst.id
        assert stu.monthly_fee_amount == Decimal("2000.00")
        assert open_hist.effective_to == date(2027, 3, 31)
        assert any(isinstance(o, StudentFeeHistory) for o in session.added)
        assert any(isinstance(o, StudentPromotion) for o in session.added)
        assert any(isinstance(o, AuditLog) and o.entity_type == "rollover_run" for o in session.added)

        # 3. Duplicate idempotency_key -> returns completed run without re-executing
        completed_run = next(o for o in session.added if isinstance(o, RolloverRun))
        added_before = len(session.added)
        r_dup = await client.post("/api/v1/rollover/execute", json=exec_payload, headers=headers)
        assert r_dup.status_code == 200
        assert r_dup.json()["run"]["idempotency_key"] == "rollover-2026-27-001"
        assert len(session.added) == added_before

    app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_audit_logs_v2_2_0_entity_type_filters() -> None:
    """API-031: GET /api/v1/audit-logs accepts entity_type=non_billing_month and rollover_run."""
    app.dependency_overrides.clear()
    admin = _make_user("admin")
    inst = _make_institute(admin.institute_id)

    def exec_fn(stmt):
        sql = str(stmt)
        if "FROM users" in sql and "users.id =" in sql:
            return _FakeResult(value=admin)
        if "FROM institutes" in sql:
            return _FakeResult(value=inst)
        if "count(audit_logs.id)" in sql:
            return _FakeResult(value=0)
        return _FakeResult(rows=[])

    _override_db(_FakeSession(exec_fn))
    headers = _auth_headers(admin)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r1 = await client.get("/api/v1/audit-logs?entity_type=non_billing_month", headers=headers)
        r2 = await client.get("/api/v1/audit-logs?entity_type=rollover_run", headers=headers)
        assert r1.status_code == 200
        assert r2.status_code == 200
    app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_tuition_institute_non_billing_months_rbac_and_replace() -> None:
    """API-051 & API-052: PUT /settings/non-billing-months is admin-only (403 for operator/viewer) and replaces atomically."""
    app.dependency_overrides.clear()
    admin = _make_user("admin")
    op = _make_user("operator", institute_id=admin.institute_id)
    inst = _make_institute(admin.institute_id)
    current_actor = op

    def exec_fn(stmt):
        sql = str(stmt)
        if "FROM users" in sql:
            return _FakeResult(value=current_actor)
        if "FROM institutes" in sql:
            return _FakeResult(value=inst)
        return _FakeResult(rows=[])

    session = _FakeSession(exec_fn)
    _override_db(session)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r_403 = await client.put(
            "/api/v1/settings/non-billing-months",
            json={"academic_year": "2026-27", "fee_months": ["2026-05"]},
            headers=_auth_headers(op),
        )
        assert r_403.status_code == 403

        current_actor = admin
        r_200 = await client.put(
            "/api/v1/settings/non-billing-months",
            json={"academic_year": "2026-27", "fee_months": ["2026-05", "2026-06"]},
            headers=_auth_headers(admin),
        )
        assert r_200.status_code == 200
        assert r_200.json()["updated_count"] == 2
        assert len([o for o in session.added if isinstance(o, NonBillingMonth)]) == 2
        assert any(isinstance(o, AuditLog) and o.entity_type == "non_billing_month" for o in session.added)

    app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_vuln_016_duplicate_student_id_rejected_and_vuln_015_no_orphans() -> None:
    """VULN-016: duplicate student_id -> 422; VULN-015: invalid student_id leaves no orphan batch/running run, and mid-run error marks failed."""
    app.dependency_overrides.clear()
    admin = _make_user("admin")
    inst = _make_institute(admin.institute_id)
    b_src = SimpleNamespace(
        id=uuid4(),
        institute_id=admin.institute_id,
        batch_name="Class 5",
        schedule_description="Morning",
        default_monthly_fee=Decimal("1500.00"),
        is_active=True,
        academic_year="2026-27",
    )
    stu_id = uuid4()
    missing_stu_id = uuid4()

    raise_in_chunk = False
    stu_obj = SimpleNamespace(
        id=stu_id,
        institute_id=admin.institute_id,
        student_code="CP-2026-0099",
        full_name="Tester",
        batch_id=b_src.id,
        monthly_fee_amount=Decimal("1500.00"),
        enrollment_date=date(2026, 6, 1),
        status="Active",
        updated_by=admin.id,
        updated_at=datetime.now(timezone.utc),
    )

    def exec_fn(stmt):
        sql = str(stmt)
        if "FROM users" in sql:
            return _FakeResult(value=admin)
        if "FROM institutes" in sql:
            return _FakeResult(value=inst)
        if "FROM rollover_runs" in sql:
            if "rollover_runs.id =" in sql:
                return _FakeResult(value=None)
            return _FakeResult(value=None)
        if "FROM batches" in sql:
            return _FakeResult(rows=[b_src])
        if "FROM students" in sql:
            if raise_in_chunk and "FOR UPDATE" in sql:
                raise RuntimeError("Simulated mid-rollover DB failure")
            return _FakeResult(rows=[stu_obj])
        return _FakeResult(rows=[])

    session = _FakeSession(exec_fn)
    _override_db(session)
    headers = _auth_headers(admin)

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        # 1. VULN-016: Duplicate student_id -> 422 on both preview and execute
        dup_payload = {
            "from_academic_year": "2026-27",
            "to_academic_year": "2027-28",
            "first_billable_month": "2027-04",
            "batch_mappings": [{"from_batch_id": str(b_src.id)}],
            "student_actions": [
                {"student_id": str(stu_id), "action": "promote"},
                {"student_id": str(stu_id), "action": "retain"},
            ],
        }
        assert (
            await client.post("/api/v1/rollover/preview", json=dup_payload, headers=headers)
        ).status_code == 422
        assert (
            await client.post(
                "/api/v1/rollover/execute",
                json={**dup_payload, "idempotency_key": "dup-test-key-001"},
                headers=headers,
            )
        ).status_code == 422

        # 2. VULN-015: Invalid student_id with new_batch_name -> 400 and NO orphan Batch or RolloverRun
        bad_payload = {
            "idempotency_key": "invalid-stu-key-001",
            "from_academic_year": "2026-27",
            "to_academic_year": "2027-28",
            "first_billable_month": "2027-04",
            "batch_mappings": [
                {
                    "from_batch_id": str(b_src.id),
                    "new_batch_name": "Should Not Be Created",
                }
            ],
            "student_actions": [
                {"student_id": str(missing_stu_id), "action": "promote"},
            ],
        }
        r_bad = await client.post("/api/v1/rollover/execute", json=bad_payload, headers=headers)
        assert r_bad.status_code == 400
        assert not any(isinstance(o, (Batch, RolloverRun)) for o in session.added)

        # 3. VULN-015: Unexpected chunk error marks RolloverRun.status == 'failed' (never stuck 'running')
        raise_in_chunk = True
        fail_payload = {
            "idempotency_key": "mid-fail-key-001",
            "from_academic_year": "2026-27",
            "to_academic_year": "2027-28",
            "first_billable_month": "2027-04",
            "batch_mappings": [{"from_batch_id": str(b_src.id)}],
            "student_actions": [{"student_id": str(stu_id), "action": "promote"}],
        }
        with pytest.raises(RuntimeError, match="Simulated mid-rollover DB failure"):
            await client.post("/api/v1/rollover/execute", json=fail_payload, headers=headers)
        runs = [o for o in session.added if isinstance(o, RolloverRun)]
        assert len(runs) == 1
        assert runs[0].status == "failed"

        # 4. Batch mapping with new_batch_name and zero targeting student_actions creates NO empty Batch
        raise_in_chunk = False
        session.added.clear()
        empty_batch_payload = {
            "idempotency_key": "no-empty-batch-key-001",
            "from_academic_year": "2026-27",
            "to_academic_year": "2027-28",
            "first_billable_month": "2027-04",
            "batch_mappings": [
                {
                    "from_batch_id": str(b_src.id),
                    "new_batch_name": "Unused Empty Batch",
                }
            ],
            "student_actions": [{"student_id": str(stu_id), "action": "graduate"}],
        }
        r_no_empty = await client.post(
            "/api/v1/rollover/execute", json=empty_batch_payload, headers=headers
        )
        assert r_no_empty.status_code == 200
        assert not any(isinstance(o, Batch) for o in session.added)

    app.dependency_overrides.clear()

"""Adversarial security verification suite for ClassPulse v2.2.0 additions.

Covers the four v2.2.0 red-team audit pillars:
1. Cross-Tenant IDOR & SQL institute_id Scoping (API-050..API-054)
2. RBAC Escalation (operator, viewer, super_admin, suspended tenant, unauthenticated)
3. Concurrency, Idempotency Replay, & Lock Ordering (fee receipts + rollover + student updates)
4. Input Validation & Immutable Audit Integrity (academic_year, fee_month, pro_rata_amount,
   effective_from mid-month mass-assignment/DB checks, audit_logs rows, plus VULN-015/VULN-016 PoCs)
"""

from collections.abc import AsyncGenerator
from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy.dialects import postgresql

from app.core.database import get_db
from app.core.security import create_access_token, hash_password
from app.core.utils import today_ist
from app.main import app
from app.models.audit_log import AuditLog
from app.models.batch import Batch
from app.models.institute import Institute
from app.models.non_billing_month import NonBillingMonth
from app.models.rollover import RolloverRun, StudentPromotion
from app.models.student import Student
from app.models.student_fee_history import StudentFeeHistory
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
    def __init__(self, session: "FakeSession") -> None:
        self.session = session

    async def __aenter__(self):
        return self

    async def __aexit__(self, exc_type, _exc_val, _exc_tb):
        if exc_type is not None:
            self.session.rolled_back = True
        else:
            self.session.commits += 1
        return False


class FakeSession:
    def __init__(self, execute_fn=None) -> None:
        self._execute_fn = execute_fn
        self.added: list[object] = []
        self.executed_stmts: list[object] = []
        self.rolled_back = False
        self.commits = 0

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
        self.commits += 1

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


def _compile_sql(stmt) -> str:
    return str(stmt.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))


def _make_institute(
    *,
    plan_status: str = "Active",
    is_active: bool = True,
    trial_ends_at: datetime | None = None,
) -> Institute:
    now = datetime.now(timezone.utc)
    return Institute(
        id=uuid4(),
        institute_name="Tenant A Academy",
        address="10 MG Road, Bengaluru",
        phone="+91-9876543210",
        upi_id="tenanta@upi",
        plan_status=plan_status,
        trial_ends_at=trial_ends_at,
        is_active=is_active,
        institute_type="school",
        features={"academic_rollover": True},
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
        full_name=f"V22 {role.title()}",
        email=f"v22.{role}.{uid.hex[:6]}@classpulse.local",
        password_hash=hash_password("StrongPass@123"),
        role=role,
        is_active=is_active,
        token_version=1,
        created_by=None,
        updated_by=None,
        created_at=now,
        updated_at=now,
    )


def _make_batch(*, institute_id, name: str = "Batch 2026", fee: str = "2000.00") -> Batch:
    now = datetime.now(timezone.utc)
    return Batch(
        id=uuid4(),
        institute_id=institute_id,
        batch_name=name,
        schedule_description="Mon-Fri",
        default_monthly_fee=Decimal(fee),
        academic_year="2026-27",
        is_active=True,
        created_by=None,
        updated_by=None,
        created_at=now,
        updated_at=now,
    )


def _make_student(*, institute_id, batch_id, fee_amount: str = "2000.00") -> Student:
    now = datetime.now(timezone.utc)
    sid = uuid4()
    return Student(
        id=sid,
        institute_id=institute_id,
        student_code=f"STU-{sid.hex[:6].upper()}",
        full_name="Aarav Sharma",
        batch_id=batch_id,
        parent_name="Rajesh Sharma",
        parent_whatsapp="9876543210",
        date_of_birth=date(2009, 5, 14),
        enrollment_date=date(2026, 4, 1),
        monthly_fee_amount=Decimal(fee_amount),
        status="Active",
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


# ---------------------------------------------------------------------------
# 1. Cross-Tenant IDOR & SQL institute_id Scoping (API-050..API-054)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_v22_cross_tenant_idor_and_sql_institute_scoping() -> None:
    """Foreign student_id/batch_id cannot be read or mutated across API-050..API-054."""
    app.dependency_overrides.clear()
    inst_a = _make_institute()
    admin_a = _make_user("admin", institute_id=inst_a.id)

    foreign_student_id = uuid4()
    foreign_batch_id = uuid4()
    own_batch = _make_batch(institute_id=inst_a.id, name="Class 10")
    own_student = _make_student(institute_id=inst_a.id, batch_id=own_batch.id)

    compiled_queries: list[str] = []

    def exec_fn(stmt):
        sql_lit = _compile_sql(stmt)
        compiled_queries.append(sql_lit)
        if "FROM users" in sql_lit and "users.id =" in sql_lit:
            return _FakeResult(value=admin_a)
        if "FROM institutes" in sql_lit:
            return _FakeResult(value=inst_a)
        if "FROM batches" in sql_lit and str(inst_a.id) in sql_lit:
            if str(foreign_batch_id) in sql_lit:
                return _FakeResult(value=None, rows=[])
            return _FakeResult(value=own_batch.id, rows=[own_batch])
        if "FROM students" in sql_lit and str(inst_a.id) in sql_lit:
            if str(foreign_student_id) in sql_lit:
                return _FakeResult(value=None, rows=[])
            return _FakeResult(value=own_student.id, rows=[own_student])
        return _FakeResult(value=None, rows=[])

    _override_db(FakeSession(execute_fn=exec_fn))
    headers = _token_for(admin_a)

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # API-050: foreign student_id -> 404 STUDENT_NOT_FOUND
            compiled_queries.clear()
            r_hist = await client.get(f"/api/v1/students/{foreign_student_id}/fee-history", headers=headers)
            assert r_hist.status_code == 404
            assert r_hist.json()["error_code"] == "STUDENT_NOT_FOUND"
            assert any("students.institute_id" in q and str(inst_a.id) in q for q in compiled_queries)

            # API-051: GET non-billing-months filters strictly by institute_id (returns empty list for foreign batch)
            compiled_queries.clear()
            r_nb_get = await client.get(
                f"/api/v1/settings/non-billing-months?batch_id={foreign_batch_id}",
                headers=headers,
            )
            assert r_nb_get.status_code == 200
            assert r_nb_get.json()["items"] == []
            assert any(
                "non_billing_months.institute_id" in q and str(inst_a.id) in q
                for q in compiled_queries
            )

            # API-052: PUT non-billing-months with foreign batch_id -> 404 BATCH_NOT_FOUND
            r_nb_put = await client.put(
                "/api/v1/settings/non-billing-months",
                json={"academic_year": "2026-27", "batch_id": str(foreign_batch_id), "fee_months": ["2026-05"]},
                headers=headers,
            )
            assert r_nb_put.status_code == 404
            assert r_nb_put.json()["error_code"] == "BATCH_NOT_FOUND"

            # API-053: rollover preview with foreign from_batch_id -> 400 INVALID_ROLLOVER_CONFIG
            r_prev_bad_batch = await client.post(
                "/api/v1/rollover/preview",
                json={
                    "from_academic_year": "2026-27",
                    "to_academic_year": "2027-28",
                    "first_billable_month": "2027-04",
                    "batch_mappings": [{"from_batch_id": str(foreign_batch_id), "to_batch_id": str(own_batch.id)}],
                    "student_actions": [],
                },
                headers=headers,
            )
            assert r_prev_bad_batch.status_code == 400
            assert r_prev_bad_batch.json()["error_code"] == "INVALID_ROLLOVER_CONFIG"

            # API-053: rollover preview with foreign student_id -> 400 INVALID_ROLLOVER_CONFIG
            r_prev_bad_stu = await client.post(
                "/api/v1/rollover/preview",
                json={
                    "from_academic_year": "2026-27",
                    "to_academic_year": "2027-28",
                    "first_billable_month": "2027-04",
                    "batch_mappings": [{"from_batch_id": str(own_batch.id), "to_batch_id": str(own_batch.id)}],
                    "student_actions": [{"student_id": str(foreign_student_id), "action": "promote"}],
                },
                headers=headers,
            )
            assert r_prev_bad_stu.status_code == 400
            assert r_prev_bad_stu.json()["error_code"] == "INVALID_ROLLOVER_CONFIG"

            # API-054: rollover execute with foreign from_batch_id -> 400 INVALID_ROLLOVER_CONFIG
            r_exec_bad_batch = await client.post(
                "/api/v1/rollover/execute",
                json={
                    "idempotency_key": "idor-batch-check-0001",
                    "from_academic_year": "2026-27",
                    "to_academic_year": "2027-28",
                    "first_billable_month": "2027-04",
                    "batch_mappings": [{"from_batch_id": str(foreign_batch_id), "to_batch_id": str(own_batch.id)}],
                    "student_actions": [],
                },
                headers=headers,
            )
            assert r_exec_bad_batch.status_code == 400
            assert r_exec_bad_batch.json()["error_code"] == "INVALID_ROLLOVER_CONFIG"
    finally:
        app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# 2. RBAC Escalation (operator, viewer, super_admin, suspended, unauthenticated)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_v22_rbac_escalation_blocked_for_operator_viewer_and_super_admin() -> None:
    """operator/viewer get 403 on PUT non-billing-months, POST rollover/preview, POST rollover/execute."""
    app.dependency_overrides.clear()
    inst = _make_institute()
    operator = _make_user("operator", institute_id=inst.id)
    viewer = _make_user("viewer", institute_id=inst.id)
    super_admin = _make_user("super_admin")
    suspended_inst = _make_institute(plan_status="Suspended", is_active=False)
    suspended_admin = _make_user("admin", institute_id=suspended_inst.id)

    current_actor = operator
    current_inst: Institute | None = inst

    def exec_fn(stmt):
        sql = str(stmt)
        if "FROM users" in sql:
            return _FakeResult(value=current_actor)
        if "FROM institutes" in sql:
            return _FakeResult(value=current_inst)
        return _FakeResult(value=None, rows=[])

    _override_db(FakeSession(execute_fn=exec_fn))
    some_id = uuid4()

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            nb_payload = {"academic_year": "2026-27", "batch_id": None, "fee_months": ["2026-05"]}
            preview_payload = {
                "from_academic_year": "2026-27",
                "to_academic_year": "2027-28",
                "first_billable_month": "2027-04",
                "batch_mappings": [{"from_batch_id": str(some_id), "to_batch_id": str(some_id)}],
                "student_actions": [],
            }
            execute_payload = {"idempotency_key": "rbac-test-key-0001", **preview_payload}

            # Unauthenticated -> 401
            assert (await client.get(f"/api/v1/students/{some_id}/fee-history")).status_code == 401
            assert (await client.get("/api/v1/settings/non-billing-months")).status_code == 401
            assert (await client.put("/api/v1/settings/non-billing-months", json=nb_payload)).status_code == 401
            assert (await client.post("/api/v1/rollover/preview", json=preview_payload)).status_code == 401
            assert (await client.post("/api/v1/rollover/execute", json=execute_payload)).status_code == 401

            # operator and viewer -> 403 on all 3 admin-only endpoints
            for actor in (operator, viewer):
                current_actor = actor
                current_inst = inst
                hdrs = _token_for(actor)

                for method, path, body in (
                    ("PUT", "/api/v1/settings/non-billing-months", nb_payload),
                    ("POST", "/api/v1/rollover/preview", preview_payload),
                    ("POST", "/api/v1/rollover/execute", execute_payload),
                ):
                    resp = await client.request(method, path, json=body, headers=hdrs)
                    assert resp.status_code == 403, f"{actor.role} got {resp.status_code} on {method} {path}"
                    assert resp.json()["error_code"] == "FORBIDDEN"

            # super_admin -> 403 across all 5 v2.2.0 tenant endpoints
            current_actor = super_admin
            current_inst = None
            sa_hdrs = _token_for(super_admin)
            for method, path, body in (
                ("GET", f"/api/v1/students/{some_id}/fee-history", None),
                ("GET", "/api/v1/settings/non-billing-months", None),
                ("PUT", "/api/v1/settings/non-billing-months", nb_payload),
                ("POST", "/api/v1/rollover/preview", preview_payload),
                ("POST", "/api/v1/rollover/execute", execute_payload),
            ):
                resp = await client.request(method, path, json=body, headers=sa_hdrs)
                assert resp.status_code == 403
                assert resp.json()["error_code"] == "FORBIDDEN"

            # Suspended tenant -> 403 INSTITUTE_SUSPENDED
            current_actor = suspended_admin
            current_inst = suspended_inst
            susp_hdrs = _token_for(suspended_admin)
            resp_susp = await client.put("/api/v1/settings/non-billing-months", json=nb_payload, headers=susp_hdrs)
            assert resp_susp.status_code == 403
            assert resp_susp.json()["error_code"] == "INSTITUTE_SUSPENDED"
    finally:
        app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# 3. Concurrency, Idempotency Replay & Deterministic Student Lock Ordering
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_v22_rollover_idempotency_replay_and_lock_ordering() -> None:
    """Duplicate idempotency_key replays safely; rollover and receipt locking acquire Student locks deterministically."""
    app.dependency_overrides.clear()
    inst = _make_institute()
    admin = _make_user("admin", institute_id=inst.id)
    batch_old = _make_batch(institute_id=inst.id, name="Class 9", fee="2000.00")
    batch_new = _make_batch(institute_id=inst.id, name="Class 10", fee="2500.00")

    stu_hi = _make_student(institute_id=inst.id, batch_id=batch_old.id)
    stu_lo = _make_student(institute_id=inst.id, batch_id=batch_old.id)
    # Force deterministic unsorted vs sorted order check
    if str(stu_lo.id) > str(stu_hi.id):
        stu_lo, stu_hi = stu_hi, stu_lo

    hist_lo = StudentFeeHistory(
        id=uuid4(),
        institute_id=inst.id,
        student_id=stu_lo.id,
        batch_id=batch_old.id,
        monthly_fee_amount=Decimal("2000.00"),
        effective_from=date(2026, 4, 1),
        effective_to=None,
        reason="Initial enrollment",
        created_by=admin.id,
        created_at=datetime.now(timezone.utc),
    )
    hist_hi = StudentFeeHistory(
        id=uuid4(),
        institute_id=inst.id,
        student_id=stu_hi.id,
        batch_id=batch_old.id,
        monthly_fee_amount=Decimal("2000.00"),
        effective_from=date(2026, 4, 1),
        effective_to=None,
        reason="Initial enrollment",
        created_by=admin.id,
        created_at=datetime.now(timezone.utc),
    )

    stored_runs: list[RolloverRun] = []
    stored_promotions: list[StudentPromotion] = []
    for_update_lock_sequence: list[str] = []

    def exec_fn(stmt):
        sql_lit = _compile_sql(stmt)
        if "FOR UPDATE" in sql_lit:
            if "FROM students" in sql_lit:
                for_update_lock_sequence.append(f"students:{'ORDER BY students.id ASC' in sql_lit}")
            elif "FROM student_fee_history" in sql_lit:
                for_update_lock_sequence.append(
                    f"student_fee_history:{'ORDER BY student_fee_history.student_id ASC' in sql_lit}"
                )

        if "FROM users" in sql_lit:
            return _FakeResult(value=admin)
        if "FROM institutes" in sql_lit:
            return _FakeResult(value=inst)
        if "FROM rollover_runs" in sql_lit:
            return _FakeResult(value=stored_runs[0] if stored_runs else None)
        if "FROM student_promotions" in sql_lit:
            return _FakeResult(rows=[p.action for p in stored_promotions])
        if "FROM batches" in sql_lit:
            return _FakeResult(value=batch_old, rows=[batch_old, batch_new])
        if "FROM students" in sql_lit:
            return _FakeResult(value=stu_lo, rows=[stu_lo, stu_hi])
        if "FROM student_fee_history" in sql_lit:
            return _FakeResult(rows=[hist_lo, hist_hi])
        if "FROM fee_receipts" in sql_lit:
            return _FakeResult(rows=[])
        if "nextval('receipt_no_seq')" in sql_lit:
            return _FakeResult(value=501)
        return _FakeResult(value=0, rows=[])

    session = FakeSession(execute_fn=exec_fn)
    _override_db(session)
    headers = _token_for(admin)

    # Supply student_actions in REVERSE UUID order to prove service sorts deterministically
    payload = {
        "idempotency_key": "idem-replay-key-2026-27",
        "from_academic_year": "2026-27",
        "to_academic_year": "2027-28",
        "first_billable_month": "2027-04",
        "batch_mappings": [{"from_batch_id": str(batch_old.id), "to_batch_id": str(batch_new.id)}],
        "student_actions": [
            {"student_id": str(stu_hi.id), "action": "promote"},
            {"student_id": str(stu_lo.id), "action": "promote"},
        ],
    }

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # 3a. Initial execution
            r1 = await client.post("/api/v1/rollover/execute", json=payload, headers=headers)
            assert r1.status_code == 200
            assert r1.json()["promotion_summary"]["total_processed"] == 2

            # Verify deterministic lock acquisition: students locked FIRST sorted ASC, then student_fee_history sorted ASC
            assert for_update_lock_sequence[:2] == [
                "students:True",
                "student_fee_history:True",
            ]

            stored_runs.extend(o for o in session.added if isinstance(o, RolloverRun))
            stored_promotions.extend(o for o in session.added if isinstance(o, StudentPromotion))
            added_count_after_first = len(session.added)

            # 3b. Replay identical idempotency_key -> returns cached completion summary with ZERO new rows
            r2 = await client.post("/api/v1/rollover/execute", json=payload, headers=headers)
            assert r2.status_code == 200
            assert r2.json()["run"]["id"] == r1.json()["run"]["id"]
            assert r2.json()["promotion_summary"] == r1.json()["promotion_summary"]
            assert len(session.added) == added_count_after_first

            # 3c. In-progress/failed idempotency_key conflict -> 409 ROLLOVER_CONFLICT
            stored_runs[0].status = "running"
            r3 = await client.post("/api/v1/rollover/execute", json=payload, headers=headers)
            assert r3.status_code == 409
            assert r3.json()["error_code"] == "ROLLOVER_CONFLICT"

            # 3d. Concurrent receipt creation locks Student BEFORE reading StudentFeeHistory (no AB-BA deadlock)
            for_update_lock_sequence.clear()
            with patch(
                "app.services.fee_service.generate_fee_receipt_pdf",
                return_value=(b"%PDF-1.4", "r.pdf"),
            ):
                r_rcpt = await client.post(
                    "/api/v1/fees/receipts",
                    json={
                        "student_id": str(stu_lo.id),
                        "fee_month": "2027-04",
                        "amount_paid": 2500,
                        "payment_mode": "UPI",
                        "payment_date": today_ist().isoformat(),
                    },
                    headers=headers,
                )
                assert r_rcpt.status_code == 201
                assert for_update_lock_sequence == ["students:False"]
                # Effective fee for 2027-04 resolved cleanly from StudentFeeHistory / updated Student (2500.00)
                assert Decimal(str(r_rcpt.json()["amount_due"])) == Decimal("2500.00")
    finally:
        app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# 4. Input Validation & Audit Log Integrity
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_v22_input_validation_effective_from_bounds_and_audit_logs() -> None:
    """Reject malformed academic_year/fee_month, negative pro_rata_amount, guard effective_from, and verify audit logs."""
    app.dependency_overrides.clear()
    inst = _make_institute()
    admin = _make_user("admin", institute_id=inst.id)
    batch = _make_batch(institute_id=inst.id, name="Class 11", fee="2200.00")
    stu = _make_student(institute_id=inst.id, batch_id=batch.id, fee_amount="2200.00")

    def exec_fn(stmt):
        sql = str(stmt)
        if "FROM users" in sql:
            return _FakeResult(value=admin)
        if "FROM institutes" in sql:
            return _FakeResult(value=inst)
        if "FROM batches" in sql:
            return _FakeResult(value=batch.id, rows=[batch])
        if "FROM students" in sql:
            return _FakeResult(value=stu, rows=[stu])
        if "FROM rollover_runs" in sql:
            return _FakeResult(value=None)
        return _FakeResult(value=0, rows=[])

    session = FakeSession(execute_fn=exec_fn)
    _override_db(session)
    headers = _token_for(admin)

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            # 4a. Malformed academic_year rejected (422)
            for bad_ay in ("2026-2027", "abcd-ef", "26-27", "2026-2", "2026-27 "):
                assert (
                    await client.get(f"/api/v1/settings/non-billing-months?academic_year={bad_ay}", headers=headers)
                ).status_code == 422
                assert (
                    await client.put(
                        "/api/v1/settings/non-billing-months",
                        json={"academic_year": bad_ay, "fee_months": ["2026-05"]},
                        headers=headers,
                    )
                ).status_code == 422

            # 4b. Malformed fee_month / first_billable_month rejected (422)
            for bad_month in ("2026-13", "2026-00", "1999-05", "2026-5", "not-a-month"):
                assert (
                    await client.put(
                        "/api/v1/settings/non-billing-months",
                        json={"academic_year": "2026-27", "fee_months": [bad_month]},
                        headers=headers,
                    )
                ).status_code == 422
                assert (
                    await client.post(
                        "/api/v1/rollover/preview",
                        json={
                            "from_academic_year": "2026-27",
                            "to_academic_year": "2027-28",
                            "first_billable_month": bad_month,
                            "batch_mappings": [],
                            "student_actions": [],
                        },
                        headers=headers,
                    )
                ).status_code == 422

            # 4c. Negative, >1M, or >2-decimal pro_rata_amount rejected (422)
            for bad_pro_rata in (-1, -0.01, 1000000.01, "100.123"):
                assert (
                    await client.post(
                        "/api/v1/rollover/preview",
                        json={
                            "from_academic_year": "2026-27",
                            "to_academic_year": "2027-28",
                            "first_billable_month": "2027-04",
                            "pro_rata_amount": bad_pro_rata,
                            "batch_mappings": [],
                            "student_actions": [],
                        },
                        headers=headers,
                    )
                ).status_code == 422

            # 4d. Same from/to academic_year rejected cleanly (400 INVALID_ROLLOVER_CONFIG)
            r_same_yr = await client.post(
                "/api/v1/rollover/preview",
                json={
                    "from_academic_year": "2026-27",
                    "to_academic_year": "2026-27",
                    "first_billable_month": "2027-04",
                    "batch_mappings": [],
                    "student_actions": [],
                },
                headers=headers,
            )
            assert r_same_yr.status_code == 400
            assert r_same_yr.json()["error_code"] == "INVALID_ROLLOVER_CONFIG"

            # 4e. Client-supplied mid-month effective_from cannot override server-computed 1st-of-month
            # and DB CHECK constraint enforces EXTRACT(DAY FROM effective_from) = 1
            ck_names = {c.name for c in StudentFeeHistory.__table__.constraints}
            assert "ck_student_fee_history_effective_from" in ck_names
            assert "ck_student_fee_history_effective_to" in ck_names

            session.added.clear()
            r_exec = await client.post(
                "/api/v1/rollover/execute",
                json={
                    "idempotency_key": "audit-eff-from-check-01",
                    "from_academic_year": "2026-27",
                    "to_academic_year": "2027-28",
                    "first_billable_month": "2027-04",
                    "effective_from": "2027-04-15",  # attempt mid-month mass assignment
                    "batch_mappings": [{"from_batch_id": str(batch.id), "to_batch_id": str(batch.id)}],
                    "student_actions": [
                        {
                            "student_id": str(stu.id),
                            "action": "promote",
                            "new_monthly_fee_amount": 2500,
                            "effective_from": "2027-04-19",  # attempt mid-month injection
                        }
                    ],
                },
                headers=headers,
            )
            assert r_exec.status_code == 200
            hist_created = [o for o in session.added if isinstance(o, StudentFeeHistory)]
            assert len(hist_created) == 1
            assert hist_created[0].effective_from == date(2027, 4, 1)

            # 4f. Verify rollover_run and non_billing_month mutations write immutable AuditLog entries
            rollover_logs = [
                o for o in session.added if isinstance(o, AuditLog) and o.entity_type == "rollover_run"
            ]
            assert len(rollover_logs) == 1
            assert rollover_logs[0].action == "CREATE"

            session.added.clear()
            r_nb = await client.put(
                "/api/v1/settings/non-billing-months",
                json={"academic_year": "2026-27", "batch_id": str(batch.id), "fee_months": ["2026-05"]},
                headers=headers,
            )
            assert r_nb.status_code == 200
            assert any(isinstance(o, NonBillingMonth) for o in session.added)
            nb_logs = [
                o for o in session.added if isinstance(o, AuditLog) and o.entity_type == "non_billing_month"
            ]
            assert len(nb_logs) == 1
            assert nb_logs[0].action == "UPDATE"
    finally:
        app.dependency_overrides.clear()


# ---------------------------------------------------------------------------
# 5. Executable Proofs for Discovered v2.2.0 MEDIUM Integrity Defects
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_vuln_015_execute_rollover_prevalidates_student_actions_atomically() -> None:
    """VULN-015 fixed: pre-validation rejects invalid/foreign student_actions before creating Batch or RolloverRun."""
    app.dependency_overrides.clear()
    inst = _make_institute()
    admin = _make_user("admin", institute_id=inst.id)
    own_batch = _make_batch(institute_id=inst.id, name="Class 9")
    foreign_student_id = uuid4()

    def exec_fn(stmt):
        sql = str(stmt)
        if "FROM users" in sql:
            return _FakeResult(value=admin)
        if "FROM institutes" in sql:
            return _FakeResult(value=inst)
        if "FROM rollover_runs" in sql:
            return _FakeResult(value=None)
        if "FROM batches" in sql:
            return _FakeResult(rows=[own_batch])
        if "FROM students" in sql:
            return _FakeResult(rows=[])  # Foreign student excluded by institute_id filter
        return _FakeResult(rows=[])

    session = FakeSession(execute_fn=exec_fn)
    _override_db(session)
    headers = _token_for(admin)

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            r = await client.post(
                "/api/v1/rollover/execute",
                json={
                    "idempotency_key": "vuln-015-stuck-run-01",
                    "from_academic_year": "2026-27",
                    "to_academic_year": "2027-28",
                    "first_billable_month": "2027-04",
                    "batch_mappings": [{"from_batch_id": str(own_batch.id), "new_batch_name": "Class 10"}],
                    "student_actions": [{"student_id": str(foreign_student_id), "action": "promote"}],
                },
                headers=headers,
            )
            assert r.status_code == 400
            assert r.json()["error_code"] == "INVALID_ROLLOVER_CONFIG"
            # Pre-validation rejects foreign student_id BEFORE creating Batch or RolloverRun(status='running')
            assert not any(isinstance(o, (Batch, RolloverRun)) for o in session.added)
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_vuln_016_rollover_rejects_duplicate_student_ids_in_student_actions() -> None:
    """VULN-016 fixed: RolloverPreviewRequest/RolloverExecuteRequest reject duplicate student_id with HTTP 422."""
    app.dependency_overrides.clear()
    inst = _make_institute()
    admin = _make_user("admin", institute_id=inst.id)
    batch = _make_batch(institute_id=inst.id, name="Class 9")
    stu = _make_student(institute_id=inst.id, batch_id=batch.id)

    def exec_fn(stmt):
        sql = str(stmt)
        if "FROM users" in sql:
            return _FakeResult(value=admin)
        if "FROM institutes" in sql:
            return _FakeResult(value=inst)
        if "FROM batches" in sql:
            return _FakeResult(rows=[batch])
        if "FROM students" in sql:
            if "GROUP BY" in sql:
                return _FakeResult(rows=[(batch.id, 1)])
            return _FakeResult(rows=[stu])
        return _FakeResult(rows=[])

    _override_db(FakeSession(execute_fn=exec_fn))
    headers = _token_for(admin)

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            r = await client.post(
                "/api/v1/rollover/preview",
                json={
                    "from_academic_year": "2026-27",
                    "to_academic_year": "2027-28",
                    "first_billable_month": "2027-04",
                    "batch_mappings": [{"from_batch_id": str(batch.id), "to_batch_id": str(batch.id)}],
                    "student_actions": [
                        {"student_id": str(stu.id), "action": "promote"},
                        {"student_id": str(stu.id), "action": "graduate"},
                    ],
                },
                headers=headers,
            )
            # Duplicate student_id in student_actions is rejected with HTTP 422
            assert r.status_code == 422
    finally:
        app.dependency_overrides.clear()

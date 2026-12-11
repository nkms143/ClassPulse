"""Concurrency and race-condition security verification tests (EDGE-004, EDGE-005, EDGE-006)."""

import asyncio
from datetime import date, datetime, timezone
from decimal import Decimal
import inspect
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient

from app.core.database import get_db
from app.core.security import create_access_token, hash_password
from app.core.utils import today_ist
from app.main import app
from app.models.fee_receipt import FeeReceipt
from app.models.user import User
from app.services import attendance_service, batch_service, fee_service


def _make_user(role: str) -> User:
    now = datetime.now(timezone.utc)
    uid = uuid4()
    return User(
        id=uid,
        institute_id=None if role == "super_admin" else uuid4(),
        full_name=f"Conc {role.title()}",
        email=f"conc.{role}.{uid.hex[:6]}@classpulse.local",
        password_hash=hash_password("StrongPass@123"),
        role=role,
        is_active=True,
        created_by=None,
        updated_by=None,
        created_at=now,
        updated_at=now,
    )


@pytest.mark.asyncio
async def test_concurrent_partial_payments_acquire_student_row_lock() -> None:
    """EDGE-004: Two concurrent INR 1,500 partial payments against INR 2,000 fee serialize via Student FOR UPDATE."""
    op = _make_user("operator")
    today = today_ist()
    now = datetime.now(timezone.utc)
    batch = SimpleNamespace(id=uuid4(), batch_name="Maths", is_active=True)
    stu = SimpleNamespace(
        id=uuid4(),
        student_code="CP-2026-0001",
        full_name="Aarav",
        parent_name="Rajesh",
        parent_whatsapp="9876543210",
        batch_id=batch.id,
        monthly_fee_amount=Decimal("2000.00"),
    )
    inst = SimpleNamespace(
        id=uuid4(),
        institute_name="ClassPulse",
        address="Bengaluru",
        phone="+91-9876543210",
        upi_id="cp@upi",
        plan_status="Active",
        trial_ends_at=None,
        is_active=True,
        created_by=None,
        updated_by=None,
        created_at=now,
        updated_at=now,
    )

    student_lock = asyncio.Lock()
    committed_receipts: list[FeeReceipt] = []
    seq_counter = 0

    class _Tx:
        def __init__(self, session):
            self.session = session

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, *_a):
            if exc_type is None:
                committed_receipts.extend(self.session.pending_receipts)
            if self.session.holds_student_lock:
                self.session.holds_student_lock = False
                student_lock.release()
            return False

    class _Result:
        def __init__(self, val=None, rows=None):
            self._v = val
            self._r = rows or []

        def scalar_one(self):
            return self._v

        def scalar_one_or_none(self):
            return self._v

        def scalars(self):
            rows = self._r

            class _S:
                def all(self):
                    return rows

            return _S()

    class _Session:
        def __init__(self):
            self.pending_receipts: list[FeeReceipt] = []
            self.holds_student_lock = False

        def begin(self):
            return _Tx(self)

        def add(self, obj):
            if getattr(obj, "id", None) is None:
                setattr(obj, "id", uuid4())
            if isinstance(obj, FeeReceipt):
                self.pending_receipts.append(obj)

        async def flush(self):
            pass

        async def rollback(self):
            pass

        def expunge(self, _o):
            pass

        async def execute(self, stmt, *_a, **_kw):
            nonlocal seq_counter
            sql = str(stmt)
            if "FROM users" in sql:
                return _Result(val=op)
            if "FROM students" in sql:
                if "FOR UPDATE" in sql and not self.holds_student_lock:
                    await student_lock.acquire()
                    self.holds_student_lock = True
                return _Result(val=stu)
            if "FROM batches" in sql:
                return _Result(val=batch)
            if "FROM institutes" in sql:
                return _Result(val=inst)
            if "nextval('receipt_no_seq')" in sql:
                seq_counter += 1
                return _Result(val=seq_counter)
            if "FROM fee_receipts" in sql:
                await asyncio.sleep(0.02)
                return _Result(rows=list(committed_receipts))
            return _Result()

    async def override_db():
        yield _Session()

    app.dependency_overrides[get_db] = override_db
    token, _ = create_access_token(
        user_id=op.id,
        email=op.email,
        full_name=op.full_name,
        role="operator",
        institute_id=op.institute_id,
    )
    headers = {"Authorization": f"Bearer {token}"}
    payload = {
        "student_id": str(stu.id),
        "fee_month": "2026-12",
        "amount_paid": 1500,
        "payment_mode": "UPI",
        "payment_date": today.isoformat(),
    }

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        r1, r2 = await asyncio.gather(
            client.post("/api/v1/fees/receipts", json=payload, headers=headers),
            client.post("/api/v1/fees/receipts", json=payload, headers=headers),
        )

    app.dependency_overrides.clear()
    statuses = sorted([r1.status_code, r2.status_code])
    assert statuses == [201, 400]
    assert sum(r.amount_paid for r in committed_receipts) == Decimal("1500.00")


@pytest.mark.asyncio
async def test_vuln_001_concurrent_void_and_payment_must_serialize_on_student_lock() -> None:
    """VULN-001: void_fee_receipt must lock Student FOR UPDATE to prevent Paid-status corruption during concurrent payment."""
    admin = _make_user("admin")
    op = _make_user("operator")
    today = today_ist()
    now = datetime.now(timezone.utc)
    batch = SimpleNamespace(id=uuid4(), batch_name="Maths", is_active=True)
    stu = SimpleNamespace(
        id=uuid4(),
        student_code="CP-2026-0001",
        full_name="Aarav",
        parent_name="Rajesh",
        parent_whatsapp="9876543210",
        batch_id=batch.id,
        monthly_fee_amount=Decimal("2000.00"),
    )
    inst = SimpleNamespace(
        id=uuid4(),
        institute_name="ClassPulse",
        address="Bengaluru",
        phone="+91-9876543210",
        upi_id="cp@upi",
        plan_status="Active",
        trial_ends_at=None,
        is_active=True,
        created_by=None,
        updated_by=None,
        created_at=now,
        updated_at=now,
    )
    r1 = FeeReceipt(
        id=uuid4(),
        receipt_no="RCPT-202612-00001",
        student_id=stu.id,
        batch_id=batch.id,
        fee_month="2026-12",
        amount_due=Decimal("2000.00"),
        amount_paid=Decimal("1000.00"),
        payment_mode="UPI",
        transaction_ref_no=None,
        payment_date=today,
        status="Partial",
        remarks=None,
        pdf_storage_key=None,
        void_reason=None,
        voided_by=None,
        voided_at=None,
        created_by=op.id,
        updated_by=op.id,
        created_at=now,
        updated_at=now,
    )
    # Track committed status separately from uncommitted ORM attribute mutations (READ COMMITTED semantics)
    committed_status: dict[object, str] = {r1.id: "Partial"}
    receipts_db: list[FeeReceipt] = [r1]
    student_lock = asyncio.Lock()
    receipt_lock = asyncio.Lock()
    barrier = asyncio.Barrier(2)
    commit_order: list[str] = []
    active_lock_holders = 0
    max_concurrent_holders = 0

    class _Tx:
        def __init__(self, session):
            self.session = session

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, *_a):
            nonlocal active_lock_holders
            if exc_type is None:
                for nr in self.session.new_receipts:
                    committed_status[nr.id] = nr.status
                    receipts_db.append(nr)
                if self.session.is_void_flow:
                    committed_status[r1.id] = r1.status
                    commit_order.append("void")
                else:
                    commit_order.append("pay")
            if self.session.holds_receipt_lock:
                self.session.holds_receipt_lock = False
                receipt_lock.release()
            if self.session.holds_student_lock:
                self.session.holds_student_lock = False
                active_lock_holders -= 1
                student_lock.release()
            return False

    class _Result:
        def __init__(self, val=None, rows=None):
            self._v = val
            self._r = rows or []

        def scalar_one(self):
            return self._v

        def scalar_one_or_none(self):
            return self._v

        def scalars(self):
            rows = self._r

            class _S:
                def all(self):
                    return rows

            return _S()

    class _Session:
        def __init__(self, actor_user: User, is_void_flow: bool):
            self.actor_user = actor_user
            self.is_void_flow = is_void_flow
            self.new_receipts: list[FeeReceipt] = []
            self.holds_student_lock = False
            self.holds_receipt_lock = False
            self.acquired_student_lock = False

        def begin(self):
            return _Tx(self)

        def add(self, obj):
            if getattr(obj, "id", None) is None:
                setattr(obj, "id", uuid4())
            if isinstance(obj, FeeReceipt):
                self.new_receipts.append(obj)

        async def flush(self):
            pass

        async def rollback(self):
            pass

        def expunge(self, _o):
            pass

        async def execute(self, stmt, *_a, **_kw):
            nonlocal active_lock_holders, max_concurrent_holders
            sql = str(stmt)
            if "FROM users" in sql:
                params = stmt.compile().params
                uid = next(iter(params.values()), None)
                return _Result(val=admin if uid == admin.id else op)
            if "FROM students" in sql:
                if "FOR UPDATE" in sql and not self.holds_student_lock:
                    await student_lock.acquire()
                    self.holds_student_lock = True
                    self.acquired_student_lock = True
                    active_lock_holders += 1
                    max_concurrent_holders = max(max_concurrent_holders, active_lock_holders)
                return _Result(val=stu)
            if "FROM fee_receipts" in sql and "fee_receipts.id =" in sql:
                if "FOR UPDATE" in sql:
                    if not self.holds_receipt_lock:
                        await receipt_lock.acquire()
                        self.holds_receipt_lock = True
                    try:
                        # Wait only when both flows ran concurrently without waiting on Student lock
                        await asyncio.wait_for(barrier.wait(), timeout=0.05)
                    except asyncio.TimeoutError:
                        pass
                return _Result(val=r1)
            if "FROM fee_receipts" in sql:
                if not self.is_void_flow:
                    try:
                        await asyncio.wait_for(barrier.wait(), timeout=0.05)
                    except asyncio.TimeoutError:
                        pass
                else:
                    # Simulate transaction work (PDF render / DB flush) prior to commit
                    await asyncio.sleep(0.02)
                # Under PostgreSQL READ COMMITTED, uncommitted void is invisible until commit
                visible = [r for r in receipts_db if committed_status.get(r.id) != "Voided"]
                return _Result(rows=visible)
            if "FROM batches" in sql:
                return _Result(val=batch)
            if "FROM institutes" in sql:
                return _Result(val=inst)
            if "nextval('receipt_no_seq')" in sql:
                return _Result(val=2)
            return _Result()

    pay_session = _Session(op, False)
    void_session = _Session(admin, True)

    res_pay, res_void = await asyncio.gather(
        fee_service.create_fee_receipt(
            pay_session,
            fee_service.FeeReceiptCreateRequest(
                student_id=stu.id,
                fee_month="2026-12",
                amount_paid=Decimal("1000.00"),
                payment_mode="UPI",
                payment_date=today,
            ),
            op,
        ),
        fee_service.void_fee_receipt(
            void_session,
            r1.id,
            fee_service.FeeReceiptVoidRequest(void_reason="Duplicate entry"),
            admin,
        ),
    )

    assert pay_session.acquired_student_lock is True
    assert void_session.acquired_student_lock is True
    assert max_concurrent_holders == 1
    assert len(commit_order) == 2

    if commit_order[0] == "void":
        assert res_void.status == "Voided"
        assert res_pay.status == "Partial"
        assert res_pay.balance_remaining == Decimal("1000.00")
    else:
        assert res_pay.status == "Paid"
        assert res_pay.balance_remaining == Decimal("0.00")
        assert res_void.status == "Voided"


@pytest.mark.asyncio
async def test_vuln_004_get_receipt_pdf_does_not_overwrite_disk_pdf() -> None:
    """VULN-004: Read-only GET /pdf must not overwrite persisted receipt PDFs on disk (prevents void PDF overwrite race)."""
    src = inspect.getsource(fee_service.get_fee_receipt_pdf)
    assert "persist_to_disk=False" in src, (
        "VULN-004: get_fee_receipt_pdf writes to disk during GET (persist_to_disk=True), risking non-atomic overwrite of VOID PDFs"
    )


def test_vuln_005_batch_deactivation_locks_batch_row() -> None:
    """VULN-005: update_batch must acquire FOR UPDATE on Batch before checking active_student_count."""
    src = inspect.getsource(batch_service.update_batch)
    assert "with_for_update" in src, (
        "VULN-005: batch_service.update_batch does not lock Batch row (with_for_update) before active student check"
    )


def test_vuln_006_bulk_attendance_sorts_records_to_prevent_deadlock() -> None:
    """VULN-006: bulk_upsert_attendance must sort records deterministically by student_id to avoid Postgres deadlocks."""
    src = inspect.getsource(attendance_service.bulk_upsert_attendance)
    assert "sorted(" in src and "student_id" in src, (
        "VULN-006: bulk_upsert_attendance processes payload.records in client-supplied order without deterministic sorting"
    )

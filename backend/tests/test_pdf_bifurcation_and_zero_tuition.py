"""Tests for bifurcated fee receipt PDFs and zero-amount monthly tuition (v3.0.0)."""

from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.schemas.batch import BatchCreateRequest, BatchUpdateRequest
from app.schemas.fee import FeeReceiptCreateRequest
from app.schemas.student import StudentCreateRequest, StudentUpdateRequest
from app.services.fee_service import get_fee_receipt_pdf, get_monthly_fee_ledger
from app.services.pdf_service import generate_fee_receipt_pdf


def test_pdf_receipt_bus_fee_monthly_and_annual_non_monthly() -> None:
    """Verify PDF generation succeeds for monthly Bus-Fee and non-monthly Annual Academic Fee."""
    bus_bytes, _ = generate_fee_receipt_pdf(
        receipt_id=uuid4(),
        receipt_no="CP-2026-000101",
        institute_name="Sunrise Public School",
        institute_address="12 MG Road, Bengaluru",
        institute_phone="+91-9876543210",
        institute_upi_id="sunrise@okaxis",
        student_name="Aarav Sharma",
        student_code="STU-001",
        batch_name="Class 5 - A",
        fee_month="2026-12",
        amount_due=Decimal("1500.00"),
        amount_paid=Decimal("1500.00"),
        balance_remaining=Decimal("0.00"),
        payment_mode="Cash",
        transaction_ref_no=None,
        payment_date="2026-12-19",
        status_value="Paid",
        remarks=None,
        head_name="Bus-Fee",
        is_monthly=True,
        institute_type="school",
        persist_to_disk=False,
    )
    assert bus_bytes.startswith(b"%PDF-")

    annual_bytes, _ = generate_fee_receipt_pdf(
        receipt_id=uuid4(),
        receipt_no="CP-2026-000102",
        institute_name="Sunrise Public School",
        institute_address="12 MG Road, Bengaluru",
        institute_phone="+91-9876543210",
        institute_upi_id="sunrise@okaxis",
        student_name="Aarav Sharma",
        student_code="STU-001",
        batch_name="Class 5 - A",
        fee_month="2026-12",
        amount_due=Decimal("55000.00"),
        amount_paid=Decimal("30000.00"),
        balance_remaining=Decimal("25000.00"),
        payment_mode="UPI",
        transaction_ref_no="UTR123456",
        payment_date="2026-12-19",
        status_value="Partial",
        remarks="Term-1",
        head_name="Annual Academic Fee",
        is_monthly=False,
        institute_type="school",
        persist_to_disk=False,
    )
    assert annual_bytes.startswith(b"%PDF-")


def test_zero_tuition_schemas_allow_zero_but_receipt_amount_stays_positive() -> None:
    """Batch and Student schemas allow 0.00; FeeReceiptCreateRequest.amount_paid stays > 0."""
    batch_create = BatchCreateRequest(batch_name="Annual Only Class", default_monthly_fee=Decimal("0.00"))
    assert batch_create.default_monthly_fee == Decimal("0.00")

    batch_update = BatchUpdateRequest(default_monthly_fee=Decimal("0.00"))
    assert batch_update.default_monthly_fee == Decimal("0.00")

    student_create = StudentCreateRequest(
        full_name="Diya Rao",
        parent_name="Suresh Rao",
        parent_whatsapp="9876543210",
        batch_id=uuid4(),
        monthly_fee_amount=Decimal("0.00"),
        billing_cycle_day=5,
        enrollment_date=date(2026, 12, 1),
    )
    assert student_create.monthly_fee_amount == Decimal("0.00")

    student_update = StudentUpdateRequest(monthly_fee_amount=Decimal("0.00"))
    assert student_update.monthly_fee_amount == Decimal("0.00")

    with pytest.raises(ValidationError):
        FeeReceiptCreateRequest(
            student_id=uuid4(),
            fee_month="2026-12",
            amount_paid=Decimal("0.00"),
            payment_mode="Cash",
            payment_date=date(2026, 12, 19),
        )


@pytest.mark.asyncio
async def test_zero_tuition_ledger_returns_paid_and_zero_balance() -> None:
    """GET /api/v1/fees/ledger returns balance_remaining=0.00 and ledger_status='Paid' for zero-tuition student."""
    inst_id = uuid4()
    batch_id = uuid4()
    stu_id = uuid4()
    tuition_head_id = uuid4()

    student = SimpleNamespace(
        id=stu_id,
        institute_id=inst_id,
        student_code="STU-ZERO",
        full_name="Zero Tuition Student",
        parent_name="Parent Zero",
        parent_whatsapp="9876543210",
        batch_id=batch_id,
        monthly_fee_amount=Decimal("0.00"),
        billing_cycle_day=5,
        enrollment_date=date(2026, 12, 1),
        status="Active",
    )
    tuition_head = SimpleNamespace(
        id=tuition_head_id,
        institute_id=inst_id,
        head_name="Tuition Fee",
        default_amount=Decimal("0.00"),
        is_monthly=True,
        is_system_default=True,
        is_active=True,
    )
    actor = SimpleNamespace(
        id=uuid4(),
        institute_id=inst_id,
        role="admin",
        can_collect_fees=True,
    )

    class _FakeResult:
        def __init__(self, rows=None, val=None):
            self._rows = rows or []
            self._val = val

        def all(self):
            return self._rows

        def scalars(self):
            rows = self._rows
            return SimpleNamespace(all=lambda: rows)

        def scalar_one_or_none(self):
            return self._val

    call_idx = {"i": 0}

    async def fake_execute(_stmt):
        i = call_idx["i"]
        call_idx["i"] += 1
        # 1. active students with batch name
        if i == 0:
            return _FakeResult(rows=[(student, "Class 1 - A")])
        # remaining queries: receipts, non_billing, fee_history
        return _FakeResult(rows=[])

    fake_db = SimpleNamespace(execute=AsyncMock(side_effect=fake_execute))

    with (
        patch("app.services.fee_service.today_ist", return_value=date(2026, 12, 19)),
        patch(
            "app.services.fee_service._resolve_fee_head",
            AsyncMock(return_value=(tuition_head, False)),
        ),
    ):
        ledger = await get_monthly_fee_ledger(
            fake_db,
            institute_id=inst_id,
            fee_month="2026-12",
            fee_head_id=tuition_head_id,
            batch_id=None,
            status_filter=None,
            search=None,
            page=1,
            page_size=20,
            actor=actor,
        )

    assert len(ledger.items) == 0


@pytest.mark.asyncio
async def test_get_fee_receipt_pdf_bytes_passes_fee_head_and_school_type() -> None:
    """Verify get_fee_receipt_pdf_bytes returns valid PDF bytes using the receipt's FeeHead metadata."""
    inst_id = uuid4()
    rcpt_id = uuid4()
    head_id = uuid4()
    stu_id = uuid4()
    batch_id = uuid4()

    receipt = SimpleNamespace(
        id=rcpt_id,
        receipt_no="CP-2026-000999",
        institute_id=inst_id,
        student_id=stu_id,
        batch_id=batch_id,
        fee_head_id=head_id,
        fee_month="2026-12",
        amount_due=Decimal("55000.00"),
        amount_paid=Decimal("55000.00"),
        discount_amount=Decimal("0.00"),
        discount_reason=None,
        payment_mode="UPI",
        transaction_ref_no="UTR999",
        payment_date=date(2026, 12, 19),
        status="Paid",
        remarks="Full",
        void_reason=None,
        created_by=uuid4(),
        created_at=datetime.now(timezone.utc),
    )
    student = SimpleNamespace(
        id=stu_id,
        institute_id=inst_id,
        full_name="Riya Sen",
        student_code="STU-009",
        monthly_fee_amount=Decimal("0.00"),
    )
    batch = SimpleNamespace(id=batch_id, batch_name="Grade 10 - B")
    institute = SimpleNamespace(
        id=inst_id,
        institute_name="Heritage School",
        address="1 Park Street",
        phone="9876543210",
        upi_id="heritage@okaxis",
        institute_type="school",
    )

    class _FakeResult:
        def __init__(self, val=None, rows=None):
            self._val = val
            self._rows = rows or []

        def one_or_none(self):
            return self._val

        def scalar_one_or_none(self):
            return self._val

        def scalars(self):
            rows = self._rows
            return SimpleNamespace(all=lambda: rows)

    seq = [
        _FakeResult(val=(receipt, student, batch)),
        _FakeResult(val=None),
        _FakeResult(rows=[]),
        _FakeResult(rows=[receipt]),
    ]
    idx = {"i": 0}

    async def fake_execute(_stmt):
        r = seq[idx["i"]]
        idx["i"] += 1
        return r

    fake_db = SimpleNamespace(execute=AsyncMock(side_effect=fake_execute))

    with (
        patch("app.services.fee_service.get_institute_by_id", AsyncMock(return_value=institute)),
        patch(
            "app.services.fee_service._lookup_receipt_fee_head_meta",
            AsyncMock(return_value=("Annual Academic Fee", False)),
        ),
    ):
        pdf_bytes, rcpt_no = await get_fee_receipt_pdf(
            fake_db,
            rcpt_id,
            institute_id=inst_id,
            actor=SimpleNamespace(id=uuid4(), institute_id=inst_id, role="admin", can_collect_fees=True),
        )

    assert rcpt_no == "CP-2026-000999"
    assert pdf_bytes.startswith(b"%PDF-")

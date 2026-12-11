"""Tests for PDF receipt generation (with VOID watermark) and CSV/XLSX formula safety."""

import io
from datetime import date
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from openpyxl import load_workbook
from pypdf import PdfReader

from app.core.utils import format_display_date, format_fee_month
from app.services.export_service import (
    _to_csv_bytes,
    _to_xlsx_bytes,
    export_monthly_attendance_report,
    export_monthly_fee_ledger,
)
from app.services.pdf_service import generate_fee_receipt_pdf, safe_receipt_pdf_path


def test_pdf_receipt_paid_and_void_watermark(temp_pdf_dir: Path) -> None:
    """REQ-011 / EDGE-006: Paid receipt renders cleanly; Voided receipt renders VOID watermark & reason."""
    receipt_id = uuid4()
    paid_bytes, storage_key = generate_fee_receipt_pdf(
        receipt_id=receipt_id,
        receipt_no="RCPT-202612-00001",
        institute_name="ClassPulse Academy",
        institute_address="42 MG Road, Bengaluru",
        institute_phone="+91-9876543210",
        institute_upi_id="academy@upi",
        student_name="Aarav Sharma",
        student_code="CP-2026-0001",
        batch_name="Grade 10 Maths",
        fee_month="2026-12",
        amount_due=Decimal("2500.00"),
        amount_paid=Decimal("2500.00"),
        balance_remaining=Decimal("0.00"),
        payment_mode="UPI",
        transaction_ref_no="UPI123456",
        payment_date="2026-12-09",
        status_value="Paid",
        remarks="December full fee",
        persist_to_disk=True,
    )
    assert storage_key == f"{receipt_id}.pdf"
    assert (temp_pdf_dir / storage_key).exists()

    paid_text = "\n".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(paid_bytes)).pages)
    assert "ClassPulse Academy" in paid_text
    assert "academy@upi" in paid_text
    assert "RCPT-202612-00001" in paid_text
    assert "December - 2026" in paid_text
    assert "09-12-2026" in paid_text
    assert "VOID" not in paid_text

    # Now render voided state
    void_bytes, _ = generate_fee_receipt_pdf(
        receipt_id=receipt_id,
        receipt_no="RCPT-202612-00001",
        institute_name="ClassPulse Academy",
        institute_address="42 MG Road, Bengaluru",
        institute_phone="+91-9876543210",
        institute_upi_id="academy@upi",
        student_name="Aarav Sharma",
        student_code="CP-2026-0001",
        batch_name="Grade 10 Maths",
        fee_month="2026-12",
        amount_due=Decimal("2500.00"),
        amount_paid=Decimal("2500.00"),
        balance_remaining=Decimal("2500.00"),
        payment_mode="UPI",
        transaction_ref_no="UPI123456",
        payment_date="2026-12-09",
        status_value="Voided",
        remarks="December full fee",
        void_reason="Wrong amount entered",
        persist_to_disk=True,
    )
    void_text = "\n".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(void_bytes)).pages)
    assert "VOID" in void_text
    assert "Wrong amount entered" in void_text


def test_safe_receipt_pdf_path_stays_inside_storage_dir(temp_pdf_dir: Path) -> None:
    """REQ-011: Ensure UUID-based PDF storage path never escapes PDF_STORAGE_DIR."""
    rid = uuid4()
    resolved = safe_receipt_pdf_path(rid)
    assert resolved.parent == temp_pdf_dir.resolve()
    assert resolved.name == f"{rid}.pdf"


def test_csv_and_xlsx_neutralize_formula_injection() -> None:
    """REQ-014: Exported CSV and XLSX cells starting with formula triggers are single-quote prefixed."""
    headers = ["Student Name", "Remarks"]
    rows = [["=HYPERLINK(\"http://evil\")", "+SUM(1,2)"]]

    csv_text = _to_csv_bytes(headers, rows).decode("utf-8")
    assert "'=HYPERLINK" in csv_text
    assert "'+SUM(1,2)" in csv_text

    xlsx_bytes = _to_xlsx_bytes("Test", headers, rows)
    wb = load_workbook(io.BytesIO(xlsx_bytes))
    ws = wb.active
    assert ws.cell(row=2, column=1).value == "'=HYPERLINK(\"http://evil\")"
    assert ws.cell(row=2, column=2).value == "'+SUM(1,2)"


@pytest.mark.asyncio
async def test_export_reports_render_human_readable_month_and_dates() -> None:
    """Fee ledger and attendance exports format month as 'Month - YYYY' and dates as 'DD-MM-YYYY'."""
    assert format_fee_month("2026-12") == "December - 2026"
    assert format_display_date(date(2026, 12, 10)) == "10-12-2026"
    assert format_display_date("2026-12-10") == "10-12-2026"

    rcpt = SimpleNamespace(
        id=uuid4(),
        receipt_no="RCPT-202612-00001",
        student_id=uuid4(),
        batch_id=uuid4(),
        fee_month="2026-12",
        amount_due=Decimal("2000.00"),
        amount_paid=Decimal("1000.00"),
        payment_mode="UPI",
        transaction_ref_no="UTR999",
        payment_date=date(2026, 12, 10),
        status="Partial",
        void_reason=None,
    )

    fee_db = AsyncMock()
    fee_res = MagicMock()
    fee_res.all.return_value = [(rcpt, "CP-2026-0001", "Aarav Sharma", "Maths")]
    fee_db.execute.return_value = fee_res

    inst_id = uuid4()
    pdf_bytes, _, filename = await export_monthly_fee_ledger(
        fee_db, institute_id=inst_id, fee_month="2026-12", batch_id=None, export_format="pdf"
    )
    assert filename == "fee_ledger_2026-12.pdf"
    fee_pdf_text = "\n".join(p.extract_text() or "" for p in PdfReader(io.BytesIO(pdf_bytes)).pages)
    assert "Monthly Fee Collection Ledger" in fee_pdf_text
    assert "December - 2026" in fee_pdf_text
    assert "10-12-2026" in fee_pdf_text

    csv_bytes, _, _ = await export_monthly_fee_ledger(
        fee_db, institute_id=inst_id, fee_month="2026-12", batch_id=None, export_format="csv"
    )
    csv_text = csv_bytes.decode("utf-8")
    assert "December - 2026" in csv_text
    assert "10-12-2026" in csv_text

    att_db = AsyncMock()
    att_res_empty = MagicMock()
    att_res_empty.scalars.return_value.all.return_value = []
    att_res_students = MagicMock()
    att_res_students.all.return_value = []
    att_db.execute.side_effect = [att_res_empty, att_res_students]

    att_pdf, _, att_filename = await export_monthly_attendance_report(
        att_db, institute_id=inst_id, fee_month="2026-12", batch_id=None, export_format="pdf"
    )
    assert att_filename == "attendance_report_2026-12.pdf"
    att_pdf_text = "\n".join(p.extract_text() or "" for p in PdfReader(io.BytesIO(att_pdf)).pages)
    assert "Monthly Attendance Summary" in att_pdf_text
    assert "December - 2026" in att_pdf_text

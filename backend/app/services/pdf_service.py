"""ReportLab PDF generation for fee receipts (with VOID watermark) and report exports."""

import io
import os
import tempfile
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import UUID
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet

from app.core.config import get_settings
from app.core.utils import format_display_date, format_fee_month


def safe_receipt_pdf_path(receipt_id: UUID) -> Path:
    """Resolve PDF path strictly inside PDF_STORAGE_DIR to prevent path traversal."""
    storage_dir = get_settings().pdf_storage_path
    storage_dir.mkdir(parents=True, exist_ok=True)
    filename = f"{receipt_id}.pdf"
    candidate = (storage_dir / filename).resolve()
    if candidate.parent != storage_dir:
        raise ValueError("Invalid PDF storage path")
    return candidate


def generate_fee_receipt_pdf(
    *,
    receipt_id: UUID,
    receipt_no: str,
    institute_name: str,
    institute_address: str,
    institute_phone: str,
    institute_upi_id: str,
    student_name: str,
    student_code: str,
    batch_name: str,
    fee_month: str,
    amount_due: Decimal,
    amount_paid: Decimal,
    balance_remaining: Decimal,
    payment_mode: str,
    transaction_ref_no: str | None,
    payment_date: str,
    status_value: str,
    remarks: str | None,
    discount_amount: Decimal = Decimal("0.00"),
    discount_reason: str | None = None,
    void_reason: str | None = None,
    persist_to_disk: bool = True,
) -> tuple[bytes, str]:
    """Render a fee receipt PDF in memory and persist safely to disk."""
    buffer = io.BytesIO()
    c = canvas.Canvas(buffer, pagesize=A4)
    width, height = A4

    # Header banner
    c.setFillColor(colors.HexColor("#1E293B"))
    c.rect(18 * mm, height - 42 * mm, width - 36 * mm, 24 * mm, fill=1, stroke=0)

    c.setFillColor(colors.white)
    c.setFont("Helvetica-Bold", 16)
    c.drawString(24 * mm, height - 27 * mm, institute_name[:60])
    c.setFont("Helvetica", 9)
    c.drawString(24 * mm, height - 33 * mm, f"{institute_address[:85]}")
    c.drawString(24 * mm, height - 38 * mm, f"Phone: {institute_phone}  |  UPI ID: {institute_upi_id}")

    # Receipt title
    c.setFillColor(colors.HexColor("#0F172A"))
    c.setFont("Helvetica-Bold", 14)
    c.drawString(20 * mm, height - 54 * mm, "OFFICIAL FEE RECEIPT")

    c.setFont("Helvetica-Bold", 10)
    c.drawRightString(width - 20 * mm, height - 54 * mm, f"Receipt No: {receipt_no}")

    # Divider line
    c.setStrokeColor(colors.HexColor("#CBD5E1"))
    c.line(20 * mm, height - 58 * mm, width - 20 * mm, height - 58 * mm)

    # Metadata rows
    y = height - 68 * mm
    rows = [
        ("Student Name", student_name),
        ("Student ID", student_code),
        ("Batch", batch_name),
        ("Fee Month & Year", format_fee_month(fee_month)),
        ("Payment Date", format_display_date(payment_date)),
        ("Payment Mode", payment_mode),
        ("Transaction Ref No", transaction_ref_no or "-"),
        ("Receipt Status", status_value),
        ("Amount Due (INR)", f"INR {amount_due:,.2f}"),
        (
            "Discount (INR)",
            f"INR {discount_amount:,.2f}" + (f" ({discount_reason})" if discount_reason else ""),
        ),
        ("Amount Paid (INR)", f"INR {amount_paid:,.2f}"),
        ("Balance Remaining (INR)", f"INR {balance_remaining:,.2f}"),
        ("Remarks", remarks or "-"),
    ]
    if status_value == "Voided" and void_reason:
        rows.append(("Void Reason", void_reason))

    for label, val in rows:
        c.setFont("Helvetica-Bold", 10)
        c.setFillColor(colors.HexColor("#475569"))
        c.drawString(22 * mm, y, f"{label}:")

        c.setFont("Helvetica", 10)
        if label in ("Receipt Status", "Void Reason") and status_value == "Voided":
            c.setFillColor(colors.HexColor("#DC2626"))
        else:
            c.setFillColor(colors.HexColor("#0F172A"))
        c.drawString(75 * mm, y, val[:85])

        c.setStrokeColor(colors.HexColor("#F1F5F9"))
        c.line(20 * mm, y - 3 * mm, width - 20 * mm, y - 3 * mm)
        y -= 9 * mm

    # Footer
    c.setFillColor(colors.HexColor("#64748B"))
    c.setFont("Helvetica-Oblique", 8)
    c.drawString(
        20 * mm,
        22 * mm,
        "This is a computer-generated receipt from ClassPulse. Please retain for your records.",
    )

    # Prominent VOID watermark when voided
    if status_value == "Voided":
        c.saveState()
        c.translate(width / 2, height / 2)
        c.rotate(45)
        c.setFillColor(colors.Color(0.86, 0.15, 0.15, alpha=0.25))
        c.setFont("Helvetica-Bold", 96)
        c.drawCentredString(0, 0, "VOID")
        c.restoreState()

    c.showPage()
    c.save()
    pdf_bytes = buffer.getvalue()

    storage_key = f"{receipt_id}.pdf"
    if persist_to_disk:
        target = safe_receipt_pdf_path(receipt_id)
        tmp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="wb",
                dir=target.parent,
                prefix=f".tmp_{receipt_id}_",
                suffix=".pdf",
                delete=False,
            ) as tmp_file:
                tmp_path = Path(tmp_file.name)
                tmp_file.write(pdf_bytes)
                tmp_file.flush()
                os.fsync(tmp_file.fileno())
            os.replace(tmp_path, target)
        except Exception:
            if tmp_path is not None and tmp_path.exists():
                tmp_path.unlink(missing_ok=True)
            raise

    return pdf_bytes, storage_key


def generate_table_report_pdf(
    *,
    title: str,
    subtitle: str,
    headers: list[str],
    rows: list[list[Any]],
) -> bytes:
    """Render a landscape A4 tabular PDF report for fee ledger or attendance exports."""
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=landscape(A4),
        leftMargin=12 * mm,
        rightMargin=12 * mm,
        topMargin=14 * mm,
        bottomMargin=14 * mm,
    )
    styles = getSampleStyleSheet()
    elements: list[Any] = [
        Paragraph(escape(title), styles["Heading2"]),
        Paragraph(escape(subtitle), styles["Normal"]),
        Spacer(1, 6 * mm),
    ]

    base_body = styles["BodyText"]
    cell_style = ParagraphStyle(
        "TableCell",
        parent=base_body,
        fontSize=8,
        leading=10,
        textColor=colors.HexColor("#0F172A"),
    )
    header_style = ParagraphStyle(
        "TableHeader",
        parent=cell_style,
        fontName="Helvetica-Bold",
        textColor=colors.white,
    )

    table_data = [[Paragraph(f"<b>{escape(h)}</b>", header_style) for h in headers]]
    for row in rows:
        table_data.append(
            [
                Paragraph(escape(str(cell if cell is not None else "-")), cell_style)
                for cell in row
            ]
        )

    table = Table(table_data, repeatRows=1)
    table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1E293B")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F8FAFC")]),
                ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#CBD5E1")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 4),
                ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    elements.append(table)
    doc.build(elements)
    return buffer.getvalue()

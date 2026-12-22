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


def _session_label_for_month(fee_month: str) -> str:
    """Return June-May academic session label (YYYY-YY) for a YYYY-MM string."""
    year_s, month_s = fee_month.split("-")
    year = int(year_s)
    month = int(month_s)
    start_year = year if month >= 6 else year - 1
    end_year = start_year + 1
    return f"{start_year}-{str(end_year)[-2:]}"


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
    head_name: str = "Tuition Fee",
    is_monthly: bool = True,
    institute_type: str = "tuition",
    batch_academic_year: str | None = None,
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

    # Receipt title & fee head subtitle
    clean_head_name = (head_name or "Tuition Fee").strip() or "Tuition Fee"
    c.setFillColor(colors.HexColor("#0F172A"))
    c.setFont("Helvetica-Bold", 14)
    c.drawString(20 * mm, height - 53 * mm, "OFFICIAL FEE RECEIPT")

    c.setFont("Helvetica-Bold", 10)
    c.drawRightString(width - 20 * mm, height - 53 * mm, f"Receipt No: {receipt_no}")

    c.setFillColor(colors.HexColor("#64748B"))
    c.setFont("Helvetica", 9)
    c.drawString(20 * mm, height - 58 * mm, f"Fee Category: {clean_head_name}")

    # Divider line
    c.setStrokeColor(colors.HexColor("#CBD5E1"))
    c.line(20 * mm, height - 62 * mm, width - 20 * mm, height - 62 * mm)

    # Bifurcated metadata labels/values
    batch_label = "Class & Section" if institute_type == "school" else "Batch"
    fee_head_display = (
        f"{clean_head_name} (Monthly)"
        if is_monthly
        else f"{clean_head_name} (One-Time / Term / Annual)"
    )

    if is_monthly:
        period_label = "Fee Month & Year"
        period_value = format_fee_month(fee_month)
    else:
        period_label = "Fee Type / Session"
        period_value = f"Session: {_session_label_for_month(fee_month)} (One-Time / Term / Annual)"

    if status_value == "Voided":
        status_display = "Voided"
    elif status_value == "Paid":
        status_display = "Paid (Full)" if balance_remaining == Decimal("0.00") else "Paid"
    elif status_value == "Partial":
        status_display = "Partial (Installment)"
    else:
        status_display = status_value

    # Metadata rows
    y = height - 70 * mm
    rows = [
        ("Student Name", student_name),
        ("Student ID", student_code),
        (batch_label, batch_name),
    ]
    if batch_academic_year:
        rows.append(("Academic Year", batch_academic_year))
    rows.extend(
        [
            ("Fee Head", fee_head_display),
            (period_label, period_value),
            ("Payment Date", format_display_date(payment_date)),
            ("Payment Mode", payment_mode),
            ("Transaction Ref No", transaction_ref_no or "-"),
            ("Receipt Status", status_display),
            ("Amount Due (INR)", f"INR {amount_due:,.2f}"),
            (
                "Discount (INR)",
                f"INR {discount_amount:,.2f}" + (f" ({discount_reason})" if discount_reason else ""),
            ),
            ("Amount Paid (INR)", f"INR {amount_paid:,.2f}"),
            ("Balance Remaining (INR)", f"INR {balance_remaining:,.2f}"),
            ("Remarks", remarks or "-"),
        ]
    )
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
        c.line(20 * mm, y - 2.5 * mm, width - 20 * mm, y - 2.5 * mm)
        y -= 8.5 * mm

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


def generate_consolidated_fee_receipt_pdf(
    *,
    institute_name: str,
    institute_address: str,
    institute_phone: str,
    institute_upi_id: str,
    institute_type: str,
    student_name: str,
    student_code: str,
    batch_name: str,
    batch_academic_year: str | None = None,
    payment_date: str,
    payment_mode: str,
    transaction_ref_no: str | None,
    collected_by: str,
    items: list[dict[str, Any]],
    total_amount_paid: Decimal,
    total_discount: Decimal,
    total_remaining_balance: Decimal,
    contains_voided: bool,
) -> bytes:
    """Render a 1-page (auto-paginating) consolidated A4 fee receipt PDF in memory."""
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=14 * mm,
        rightMargin=14 * mm,
        topMargin=14 * mm,
        bottomMargin=14 * mm,
    )
    styles = getSampleStyleSheet()
    base_body = styles["BodyText"]

    banner_title = ParagraphStyle(
        "BannerTitle",
        parent=base_body,
        fontName="Helvetica-Bold",
        fontSize=14,
        leading=17,
        textColor=colors.white,
    )
    banner_sub = ParagraphStyle(
        "BannerSub",
        parent=base_body,
        fontName="Helvetica",
        fontSize=8.5,
        leading=11,
        textColor=colors.HexColor("#E2E8F0"),
    )
    section_title = ParagraphStyle(
        "SectionTitle",
        parent=base_body,
        fontName="Helvetica-Bold",
        fontSize=12,
        leading=15,
        textColor=colors.HexColor("#0F172A"),
    )
    meta_style = ParagraphStyle(
        "MetaText",
        parent=base_body,
        fontName="Helvetica",
        fontSize=8.5,
        leading=11.5,
        textColor=colors.HexColor("#0F172A"),
    )
    cell_style = ParagraphStyle(
        "ConsCell",
        parent=base_body,
        fontSize=7.8,
        leading=10,
        textColor=colors.HexColor("#0F172A"),
    )
    void_cell_style = ParagraphStyle(
        "ConsVoidCell",
        parent=cell_style,
        fontName="Helvetica-Bold",
        textColor=colors.HexColor("#DC2626"),
    )
    header_style = ParagraphStyle(
        "ConsHeader",
        parent=cell_style,
        fontName="Helvetica-Bold",
        textColor=colors.white,
    )
    footer_note = ParagraphStyle(
        "FooterNote",
        parent=base_body,
        fontName="Helvetica-Oblique",
        fontSize=8,
        leading=10,
        textColor=colors.HexColor("#64748B"),
    )

    elements: list[Any] = []

    # 1. Institute header banner
    banner_table = Table(
        [
            [
                Paragraph(escape(institute_name[:70]), banner_title),
            ],
            [
                Paragraph(
                    f"{escape(institute_address[:100])}<br/>"
                    f"Phone: {escape(institute_phone)}  |  UPI ID: {escape(institute_upi_id)}",
                    banner_sub,
                )
            ],
        ],
        colWidths=[182 * mm],
    )
    banner_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#1E293B")),
                ("LEFTPADDING", (0, 0), (-1, -1), 10),
                ("RIGHTPADDING", (0, 0), (-1, -1), 10),
                ("TOPPADDING", (0, 0), (0, 0), 8),
                ("BOTTOMPADDING", (0, 0), (0, 0), 2),
                ("TOPPADDING", (0, 1), (0, 1), 0),
                ("BOTTOMPADDING", (0, 1), (0, 1), 8),
            ]
        )
    )
    elements.append(banner_table)
    elements.append(Spacer(1, 4 * mm))

    elements.append(Paragraph("CONSOLIDATED FEE RECEIPT", section_title))
    elements.append(Spacer(1, 2 * mm))

    if contains_voided:
        void_banner = Table(
            [[Paragraph("CONTAINS VOIDED RECEIPT", void_cell_style)]],
            colWidths=[182 * mm],
        )
        void_banner.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#FEE2E2")),
                    ("BOX", (0, 0), (-1, -1), 0.7, colors.HexColor("#DC2626")),
                    ("LEFTPADDING", (0, 0), (-1, -1), 8),
                    ("TOPPADDING", (0, 0), (-1, -1), 4),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                ]
            )
        )
        elements.append(void_banner)
        elements.append(Spacer(1, 3 * mm))

    # 2. Student & payment metadata block
    batch_label = "Class &amp; Section" if institute_type == "school" else "Batch"
    meta_rows = [
        [
            Paragraph(f"<b>Student Name:</b> {escape(student_name)}", meta_style),
            Paragraph(f"<b>Student Code:</b> {escape(student_code)}", meta_style),
        ],
        [
            Paragraph(f"<b>{batch_label}:</b> {escape(batch_name)}", meta_style),
            Paragraph(f"<b>Payment Date:</b> {escape(format_display_date(payment_date))}", meta_style),
        ],
    ]
    if batch_academic_year:
        meta_rows.append(
            [
                Paragraph(f"<b>Academic Year:</b> {escape(batch_academic_year)}", meta_style),
                Paragraph("", meta_style),
            ]
        )
    meta_rows.extend(
        [
            [
                Paragraph(f"<b>Payment Mode:</b> {escape(payment_mode)}", meta_style),
                Paragraph(
                    f"<b>Transaction Ref No:</b> {escape(transaction_ref_no or '-')}", meta_style
                ),
            ],
            [
                Paragraph(f"<b>Collected By:</b> {escape(collected_by)}", meta_style),
                Paragraph(f"<b>Receipts Included:</b> {len(items)}", meta_style),
            ],
        ]
    )
    meta_table = Table(meta_rows, colWidths=[91 * mm, 91 * mm])
    meta_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#F8FAFC")),
                ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#CBD5E1")),
                ("LEFTPADDING", (0, 0), (-1, -1), 6),
                ("RIGHTPADDING", (0, 0), (-1, -1), 6),
                ("TOPPADDING", (0, 0), (-1, -1), 3),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
            ]
        )
    )
    elements.append(meta_table)
    elements.append(Spacer(1, 4 * mm))

    # 3. Itemized table
    headers = [
        "Receipt No",
        "Fee Head",
        "Period / Month",
        "Amount Due",
        "Discount",
        "Amount Paid",
        "Status",
    ]
    table_data: list[list[Any]] = [
        [Paragraph(f"<b>{escape(h)}</b>", header_style) for h in headers]
    ]
    for item in items:
        head_tag = "(Monthly)" if item["is_monthly"] else "(One-Time / Term / Annual)"
        head_text = f"{item['head_name']} {head_tag}"
        period_text = (
            format_fee_month(item["fee_month"])
            if item["is_monthly"]
            else f"Session: {_session_label_for_month(item['fee_month'])}"
        )
        raw_status = item["status"]
        if raw_status == "Voided":
            reason_txt = item.get("void_reason") or ""
            status_cell = Paragraph(
                f"VOIDED{f' ({escape(reason_txt)})' if reason_txt else ''}",
                void_cell_style,
            )
        elif raw_status == "Paid":
            status_cell = Paragraph("Paid (Full)", cell_style)
        elif raw_status == "Partial":
            status_cell = Paragraph("Partial (Installment)", cell_style)
        else:
            status_cell = Paragraph(escape(str(raw_status)), cell_style)

        table_data.append(
            [
                Paragraph(escape(str(item["receipt_no"])), cell_style),
                Paragraph(escape(head_text), cell_style),
                Paragraph(escape(period_text), cell_style),
                Paragraph(f"INR {item['amount_due']:,.2f}", cell_style),
                Paragraph(f"INR {item['discount_amount']:,.2f}", cell_style),
                Paragraph(f"INR {item['amount_paid']:,.2f}", cell_style),
                status_cell,
            ]
        )

    item_table = Table(
        table_data,
        colWidths=[31 * mm, 41 * mm, 29 * mm, 21 * mm, 19 * mm, 21 * mm, 20 * mm],
        repeatRows=1,
    )
    item_table.setStyle(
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
    elements.append(item_table)
    elements.append(Spacer(1, 4 * mm))

    # 4. Summary footer
    summary_rows = [
        [
            Paragraph("<b>Total Amount Paid:</b>", meta_style),
            Paragraph(f"<b>INR {total_amount_paid:,.2f}</b>", meta_style),
        ]
    ]
    if total_discount > Decimal("0.00"):
        summary_rows.append(
            [
                Paragraph("<b>Total Discount:</b>", meta_style),
                Paragraph(f"INR {total_discount:,.2f}", meta_style),
            ]
        )
    summary_rows.append(
        [
            Paragraph("<b>Remaining Balance:</b>", meta_style),
            Paragraph(f"INR {total_remaining_balance:,.2f}", meta_style),
        ]
    )
    summary_table = Table(summary_rows, colWidths=[140 * mm, 42 * mm])
    summary_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#F1F5F9")),
                ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#CBD5E1")),
                ("LEFTPADDING", (0, 0), (-1, -1), 8),
                ("RIGHTPADDING", (0, 0), (-1, -1), 8),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                ("ALIGN", (1, 0), (1, -1), "RIGHT"),
            ]
        )
    )
    elements.append(summary_table)
    elements.append(Spacer(1, 5 * mm))
    elements.append(
        Paragraph(
            "This is a computer-generated consolidated receipt from ClassPulse. Please retain for your records.",
            footer_note,
        )
    )

    doc.build(elements)
    return buffer.getvalue()

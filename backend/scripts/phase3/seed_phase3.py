"""Phase 3 / UI scratch seed script: creates minimal test records in a localhost scratch DB ONLY.

Usage (PowerShell):
  $env:DB_NAME="classpulse_ui_scratch"
  $env:PHASE3_TEST_PHONE="91XXXXXXXXXX"   # or 10-digit Indian mobile
  .\.venv\Scripts\python.exe scripts/phase3/seed_phase3.py
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import secrets
import sys
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlparse, urlunparse
from uuid import uuid4

from dotenv import load_dotenv
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

BACKEND_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BACKEND_DIR))

from app.core.security import create_access_token, hash_password
from app.core.utils import today_ist
from app.models.attendance import Attendance
from app.models.batch import Batch
from app.models.exam import Exam
from app.models.exam_score import ExamScore
from app.models.fee_head import FeeHead
from app.models.fee_receipt import FeeReceipt
from app.models.institute import Institute
from app.models.student import Student
from app.models.teacher_assignment import TeacherClassAssignment
from app.models.user import User

CAPTURE_DIR = BACKEND_DIR / "phase3_capture"
SEED_INFO_PATH = CAPTURE_DIR / "seed_info.json"

ADMIN_EMAIL = "ui.admin@classpulse.local"
OPERATOR_EMAIL = "ui.operator@classpulse.local"
TEACHER_EMAIL = "ui.teacher@classpulse.local"


def _resolve_test_password(env_name: str) -> str:
    value = (os.getenv(env_name) or "").strip()
    return value if value else secrets.token_urlsafe(12)


def _normalize_10_digit(raw: str) -> str:
    digits = re.sub(r"\D", "", raw)
    if len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    if len(digits) != 10:
        raise SystemExit(
            "ERROR: PHASE3_TEST_PHONE must be a valid 10-digit (or 91+10-digit) Indian mobile number."
        )
    return digits


def _mask_digits(raw: str) -> str:
    digits = re.sub(r"\D", "", raw)
    return f"******{digits[-4:]}" if len(digits) >= 4 else "****"


async def main() -> None:
    load_dotenv(BACKEND_DIR / ".env")

    target_db = (os.getenv("DB_NAME") or "classpulse_phase3_scratch").strip()
    if not target_db or not re.fullmatch(r"[a-zA-Z0-9_]+", target_db):
        raise SystemExit(f"ERROR: Invalid DB_NAME: {target_db}")

    raw_db_url = os.getenv("DATABASE_URL", "")
    parsed = urlparse(raw_db_url)
    if parsed.hostname not in ("localhost", "127.0.0.1"):
        raise SystemExit(f"REFUSING to touch non-localhost DB host: {parsed.hostname}")

    scratch_url = urlunparse(parsed._replace(scheme="postgresql+asyncpg", path=f"/{target_db}"))
    print(f"DB_HOST={parsed.hostname} DB_PORT={parsed.port} DB_NAME={target_db}")

    raw_phone = (os.getenv("PHASE3_TEST_PHONE") or "").strip()
    if not raw_phone:
        raise SystemExit("ERROR: PHASE3_TEST_PHONE env var is required (never hardcoded).")

    integrated = re.sub(r"\D", "", os.getenv("MSG91_INTEGRATED_NUMBER") or "")
    student_phone_10 = _normalize_10_digit(raw_phone)
    student_phone_12 = f"91{student_phone_10}"
    if integrated and (student_phone_12 == integrated or student_phone_10 == integrated):
        raise SystemExit("REFUSING to seed: PHASE3_TEST_PHONE equals MSG91_INTEGRATED_NUMBER.")

    admin_pass = _resolve_test_password("PHASE3_ADMIN_PASSWORD")
    operator_pass = _resolve_test_password("PHASE3_OPERATOR_PASSWORD")
    teacher_pass = _resolve_test_password("PHASE3_TEACHER_PASSWORD")

    engine = create_async_engine(scratch_url, pool_size=2, max_overflow=0)
    sf = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    now = datetime.now(timezone.utc)
    today = today_ist()
    fee_month = f"{today.year:04d}-{today.month:02d}"

    async with sf() as s:
        inst = Institute(
            id=uuid4(),
            institute_name="ClassPulse Pilot Institute",
            address="Main Road, Hyderabad",
            phone="9100000000",
            upi_id="pilot@upi",
            plan_status="Active",
            is_active=True,
            institute_type="tuition",
            created_at=now,
            updated_at=now,
        )
        s.add(inst)
        await s.flush()

        admin = User(
            id=uuid4(),
            institute_id=inst.id,
            full_name="UI Test Admin",
            email=ADMIN_EMAIL,
            password_hash=hash_password(admin_pass),
            role="admin",
            is_active=True,
            token_version=1,
            created_at=now,
            updated_at=now,
        )
        operator = User(
            id=uuid4(),
            institute_id=inst.id,
            full_name="UI Test Operator",
            email=OPERATOR_EMAIL,
            password_hash=hash_password(operator_pass),
            role="operator",
            is_active=True,
            token_version=1,
            created_at=now,
            updated_at=now,
        )
        teacher = User(
            id=uuid4(),
            institute_id=inst.id,
            full_name="UI Test Teacher",
            email=TEACHER_EMAIL,
            password_hash=hash_password(teacher_pass),
            role="teacher",
            is_active=True,
            token_version=1,
            allow_multiple_classes=False,
            can_collect_fees=False,
            created_at=now,
            updated_at=now,
        )
        s.add_all([admin, operator, teacher])
        await s.flush()

        batch = Batch(
            id=uuid4(),
            institute_id=inst.id,
            batch_name="Class 10 A",
            academic_year="2026-27",
            default_monthly_fee=Decimal("1500.00"),
            is_active=True,
            created_by=admin.id,
            updated_by=admin.id,
            created_at=now,
            updated_at=now,
        )
        s.add(batch)
        await s.flush()

        s.add(
            TeacherClassAssignment(
                id=uuid4(),
                institute_id=inst.id,
                user_id=teacher.id,
                batch_id=batch.id,
                is_primary=True,
                created_by=admin.id,
                updated_by=admin.id,
                created_at=now,
                updated_at=now,
            )
        )
        await s.flush()

        fee_head = FeeHead(
            id=uuid4(),
            institute_id=inst.id,
            head_name="Tuition Fee",
            default_amount=Decimal("1500.00"),
            is_monthly=True,
            is_system_default=True,
            is_active=True,
            created_by=admin.id,
            updated_by=admin.id,
            created_at=now,
            updated_at=now,
        )
        s.add(fee_head)
        await s.flush()

        # Unique index uq_students_institute_name_whatsapp is on (institute_id, normalized_full_name, parent_whatsapp),
        # so two siblings with distinct full_name values can share PHASE3_TEST_PHONE cleanly.
        stu1 = Student(
            id=uuid4(),
            institute_id=inst.id,
            student_code="CP-UI-0001",
            full_name="Aarav Sharma",
            normalized_full_name="aarav sharma",
            parent_name="Rajesh Sharma",
            parent_whatsapp=student_phone_10,
            batch_id=batch.id,
            monthly_fee_amount=Decimal("1500.00"),
            billing_cycle_day=5,
            enrollment_date=date(today.year, today.month, 1),
            status="Active",
            whatsapp_opt_in=True,
            whatsapp_opt_in_at=now,
            whatsapp_opt_in_by=admin.id,
            whatsapp_opt_in_source="verbal_office",
            whatsapp_opt_in_note="phase3 test",
            created_by=admin.id,
            updated_by=admin.id,
            created_at=now,
            updated_at=now,
        )
        stu2 = Student(
            id=uuid4(),
            institute_id=inst.id,
            student_code="CP-UI-0002",
            full_name="Diya Sharma",
            normalized_full_name="diya sharma",
            parent_name="Rajesh Sharma",
            parent_whatsapp=student_phone_10,
            batch_id=batch.id,
            monthly_fee_amount=Decimal("1500.00"),
            billing_cycle_day=5,
            enrollment_date=date(today.year, today.month, 1),
            status="Active",
            whatsapp_opt_in=True,
            whatsapp_opt_in_at=now,
            whatsapp_opt_in_by=admin.id,
            whatsapp_opt_in_source="verbal_office",
            whatsapp_opt_in_note="phase3 test",
            created_by=admin.id,
            updated_by=admin.id,
            created_at=now,
            updated_at=now,
        )
        s.add_all([stu1, stu2])
        await s.flush()

        att1 = Attendance(
            id=uuid4(),
            institute_id=inst.id,
            attendance_code="ATT-UI-0001",
            attendance_date=today,
            batch_id=batch.id,
            student_id=stu1.id,
            status="Absent",
            alert_sent=False,
            marked_by=admin.id,
            created_by=admin.id,
            updated_by=admin.id,
            created_at=now,
            updated_at=now,
        )
        att2 = Attendance(
            id=uuid4(),
            institute_id=inst.id,
            attendance_code="ATT-UI-0002",
            attendance_date=today,
            batch_id=batch.id,
            student_id=stu2.id,
            status="Absent",
            alert_sent=False,
            marked_by=admin.id,
            created_by=admin.id,
            updated_by=admin.id,
            created_at=now,
            updated_at=now,
        )
        s.add_all([att1, att2])
        await s.flush()

        exam = Exam(
            id=uuid4(),
            institute_id=inst.id,
            batch_id=batch.id,
            exam_name="Phase 3 UI Unit Test",
            exam_date=today,
            max_marks=Decimal("50.00"),
            created_by=admin.id,
            updated_by=admin.id,
            created_at=now,
            updated_at=now,
        )
        s.add(exam)
        await s.flush()

        s.add_all(
            [
                ExamScore(
                    id=uuid4(),
                    institute_id=inst.id,
                    exam_id=exam.id,
                    student_id=stu1.id,
                    marks_obtained=Decimal("45.00"),
                    is_absent=False,
                    alert_sent=False,
                    created_by=admin.id,
                    updated_by=admin.id,
                    created_at=now,
                    updated_at=now,
                ),
                ExamScore(
                    id=uuid4(),
                    institute_id=inst.id,
                    exam_id=exam.id,
                    student_id=stu2.id,
                    marks_obtained=Decimal("42.00"),
                    is_absent=False,
                    alert_sent=False,
                    created_by=admin.id,
                    updated_by=admin.id,
                    created_at=now,
                    updated_at=now,
                ),
            ]
        )
        await s.flush()

        receipt = FeeReceipt(
            id=uuid4(),
            institute_id=inst.id,
            receipt_no=f"RCPT-{fee_month.replace('-', '')}-UI001",
            student_id=stu1.id,
            batch_id=batch.id,
            fee_head_id=fee_head.id,
            fee_month=fee_month,
            amount_due=Decimal("1500.00"),
            amount_paid=Decimal("1500.00"),
            discount_amount=Decimal("0.00"),
            payment_mode="UPI",
            payment_date=today,
            status="Paid",
            created_by=admin.id,
            updated_by=admin.id,
            created_at=now,
            updated_at=now,
        )
        s.add(receipt)
        await s.commit()

        token, _ = create_access_token(
            user_id=admin.id,
            email=admin.email,
            full_name=admin.full_name,
            role=admin.role,
            institute_id=inst.id,
            token_version=admin.token_version,
        )

        CAPTURE_DIR.mkdir(parents=True, exist_ok=True)
        seed_info = {
            "db_name": target_db,
            "institute_id": str(inst.id),
            "institute_name": inst.institute_name,
            "admin_id": str(admin.id),
            "operator_id": str(operator.id),
            "teacher_id": str(teacher.id),
            "batch_id": str(batch.id),
            "batch_name": batch.batch_name,
            "student_ids": [str(stu1.id), str(stu2.id)],
            "attendance_ids": [str(att1.id), str(att2.id)],
            "attendance_date": today.isoformat(),
            "exam_id": str(exam.id),
            "exam_name": exam.exam_name,
            "receipt_id": str(receipt.id),
            "receipt_no": receipt.receipt_no,
            "phone_masked": _mask_digits(student_phone_10),
        }
        SEED_INFO_PATH.write_text(json.dumps(seed_info, indent=2), encoding="utf-8")
        (CAPTURE_DIR / "admin_token.txt").write_text(token, encoding="utf-8")

        print(f"Seeded institute_id: {inst.id}")
        print("TEST ONLY, local scratch DB — generated/env logins (not written to any file):")
        print(f"  Admin login:    {ADMIN_EMAIL} / {admin_pass}")
        print(f"  Operator login: {OPERATOR_EMAIL} / {operator_pass}")
        print(f"  Teacher login:  {TEACHER_EMAIL} / {teacher_pass}")
        print(f"  Batch:          {batch.batch_name} ({batch.id})")
        print(f"  Student 1:      {stu1.full_name} ({stu1.id}, phone={seed_info['phone_masked']})")
        print(f"  Student 2:      {stu2.full_name} ({stu2.id}, phone={seed_info['phone_masked']})")
        print(f"  Attendance:     2 Absent rows for {today.isoformat()}")
        print(f"  Completed Exam: {exam.exam_name} ({exam.id}) — 45/50 & 42/50")
        print(f"  Fee Receipt:    {receipt.receipt_no} ({receipt.id}) — INR 1,500.00 Paid")

    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())

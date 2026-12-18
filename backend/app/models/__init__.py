"""SQLAlchemy ORM models matching 02_system_contract.yaml database_tables."""

from app.models.attendance import Attendance
from app.models.audit_log import AuditLog
from app.models.batch import Batch
from app.models.exam import Exam
from app.models.exam_score import ExamScore
from app.models.fee_receipt import FeeReceipt
from app.models.institute import Institute
from app.models.non_billing_month import NonBillingMonth
from app.models.registration_otp import RegistrationOtp
from app.models.rollover import RolloverRun, StudentPromotion
from app.models.student import Student
from app.models.student_fee_history import StudentFeeHistory
from app.models.user import User

__all__ = [
    "User",
    "Institute",
    "RegistrationOtp",
    "Batch",
    "Student",
    "Attendance",
    "FeeReceipt",
    "AuditLog",
    "Exam",
    "ExamScore",
    "StudentFeeHistory",
    "NonBillingMonth",
    "RolloverRun",
    "StudentPromotion",
]

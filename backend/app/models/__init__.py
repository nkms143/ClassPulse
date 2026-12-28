"""SQLAlchemy ORM models matching 02_system_contract.yaml database_tables."""

from app.models.attendance import Attendance
from app.models.audit_log import AuditLog
from app.models.batch import Batch
from app.models.exam import Exam
from app.models.exam_score import ExamScore
from app.models.fee_head import FeeHead
from app.models.fee_receipt import FeeReceipt
from app.models.institute import Institute
from app.models.message_log import MessageLog
from app.models.non_billing_month import NonBillingMonth
from app.models.notification_log import NotificationLog
from app.models.registration_otp import RegistrationOtp
from app.models.rollover import RolloverRun, StudentPromotion
from app.models.student import Student
from app.models.student_fee_history import StudentFeeHistory
from app.models.student_fee_override import StudentFeeOverride
from app.models.teacher_assignment import TeacherClassAssignment, TeacherFeeHeadPermission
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
    "FeeHead",
    "StudentFeeOverride",
    "TeacherClassAssignment",
    "TeacherFeeHeadPermission",
    "MessageLog",
    "NotificationLog",
]

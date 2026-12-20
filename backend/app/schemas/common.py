"""Shared Pydantic schema types and literals."""

from decimal import Decimal
from typing import Annotated, Literal

from pydantic import PlainSerializer

MoneyDecimal = Annotated[
    Decimal,
    PlainSerializer(lambda v: float(Decimal(v).quantize(Decimal("0.01"))), return_type=float, when_used="json"),
]

CanonicalRoleType = Literal["super_admin", "admin", "operator", "viewer", "teacher"]
RoleType = Literal["admin", "operator", "viewer", "teacher"]
InstituteType = Literal["tuition", "school"]
PlanStatusType = Literal["Trial", "Active", "Suspended"]
StudentStatusType = Literal["Active", "Inactive"]
AttendanceStatusType = Literal["Present", "Absent", "Late"]
PaymentModeType = Literal["UPI", "Cash", "Bank Transfer"]
ReceiptStatusType = Literal["Paid", "Partial", "Voided"]
LedgerStatusType = Literal["Paid", "Partial", "Pending"]
ExportFormatType = Literal["xlsx", "csv", "pdf"]
AuditEntityType = Literal[
    "user",
    "institute_settings",
    "institute",
    "batch",
    "student",
    "attendance",
    "fee_receipt",
    "exam",
    "exam_score",
    "non_billing_month",
    "rollover_run",
    "fee_head",
    "student_fee_override",
    "teacher_class_assignment",
    "teacher_fee_head_permission",
]
AuditActionType = Literal[
    "CREATE",
    "UPDATE",
    "DEACTIVATE",
    "REACTIVATE",
    "BULK_UPSERT",
    "ALERT_SENT",
    "VOID",
    "INSTITUTE_PROVISIONED",
    "INSTITUTE_SELF_REGISTERED",
    "INSTITUTE_ACTIVATED",
    "INSTITUTE_SUSPENDED",
    "TRIAL_EXTENDED",
    "PASSWORD_RESET",
    "TEACHER_FLAGS_UPDATED",
    "CLASS_ASSIGNED",
    "CLASS_UNASSIGNED",
    "FEE_HEAD_PERMISSION_UPDATED",
    "OVERRIDE_UPSERTED",
    "INSTITUTE_TYPE_UPDATED",
    "ROLLOVER_EXECUTED",
]

EMAIL_REGEX = r"^[^\s@]+@[^\s@]+\.[^\s@]+$"
NON_WHITESPACE_REGEX = r"^.*\S.*$"
FEE_MONTH_REGEX = r"^20[0-9]{2}-(0[1-9]|1[0-2])$"
ACADEMIC_YEAR_REGEX = r"^[0-9]{4}-[0-9]{2}$"
UPI_ID_REGEX = r"^[a-zA-Z0-9._-]+@[a-zA-Z0-9.-]+$"
INSTITUTE_PHONE_REGEX = r"^[0-9+\-\s()]{7,20}$"


def strip_if_str(value: object) -> object:
    """Strip leading/trailing whitespace before Pydantic min_length/pattern validation."""
    return value.strip() if isinstance(value, str) else value

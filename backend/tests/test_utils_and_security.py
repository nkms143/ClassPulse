"""Unit tests for timezone/clamping rules, phone/name normalization, formula safety, and JWT/bcrypt."""

from datetime import date
from decimal import Decimal
from uuid import uuid4

import jwt
import pytest

from app.core.security import (
    create_access_token,
    decode_access_token,
    hash_password,
    verify_password,
)
from app.core.utils import (
    build_whatsapp_url,
    clamp_billing_due_date,
    is_month_overdue,
    neutralize_formula,
    normalize_indian_phone,
    normalize_name,
)


def test_phone_normalization_variants() -> None:
    """EDGE-001 / EDGE-015: Normalize Indian phone numbers cleanly."""
    assert normalize_indian_phone("9876543210") == "9876543210"
    assert normalize_indian_phone("+91 98765-43210") == "9876543210"
    assert normalize_indian_phone("09876543210") == "9876543210"
    assert normalize_indian_phone("919876543210") == "9876543210"
    assert normalize_indian_phone("(+91) 98765 43210") == "9876543210"

    with pytest.raises(ValueError):
        normalize_indian_phone("123456789")


def test_name_normalization() -> None:
    """EDGE-001: Collapse internal whitespace and lowercase."""
    assert normalize_name("  Aarav   Kumar  Sharma ") == "aarav kumar sharma"


def test_billing_cycle_clamping_and_overdue_boundary() -> None:
    """EDGE-012: Billing cycle day 31 clamps to Feb 28 (non-leap) and overdue triggers on >7 days."""
    assert clamp_billing_due_date("2026-02", 31) == date(2026, 2, 28)
    assert clamp_billing_due_date("2024-02", 31) == date(2024, 2, 29)
    assert clamp_billing_due_date("2026-04", 31) == date(2026, 4, 30)

    # On March 7: exactly 7 days past Feb 28 -> NOT overdue
    overdue_mar7, due_feb, days_mar7 = is_month_overdue(
        "2026-02", 31, Decimal("1500.00"), reference_date=date(2026, 3, 7)
    )
    assert due_feb == date(2026, 2, 28)
    assert days_mar7 == 7
    assert overdue_mar7 is False

    # On March 8: 8 days past Feb 28 (>7) -> IS overdue
    overdue_mar8, _, days_mar8 = is_month_overdue(
        "2026-02", 31, Decimal("1500.00"), reference_date=date(2026, 3, 8)
    )
    assert days_mar8 == 8
    assert overdue_mar8 is True

    # Zero balance is never overdue
    overdue_paid, _, _ = is_month_overdue(
        "2026-02", 31, Decimal("0.00"), reference_date=date(2026, 3, 20)
    )
    assert overdue_paid is False


def test_whatsapp_url_strict_encoding() -> None:
    """EDGE-015: Ensure &, ?, %, and spaces are strictly percent-encoded."""
    url = build_whatsapp_url("9876543210", "Fee & Attendance: 100% due? Check now")
    assert url.startswith("https://wa.me/919876543210?text=")
    encoded_part = url.split("?text=", 1)[1]
    assert "&" not in encoded_part
    assert "?" not in encoded_part
    assert " " not in encoded_part
    assert "%26" in encoded_part
    assert "%3F" in encoded_part
    assert "%25" in encoded_part


def test_formula_injection_neutralization() -> None:
    """REQ-014: Prefix =, +, -, @, tab, CR with a single quote."""
    for payload in ["=CMD()", "+1+1", "-1+1", "@SUM(A1)", "\t=1", "\r=1"]:
        res = neutralize_formula(payload)
        assert res == f"'{payload}"
    assert neutralize_formula("Normal Name") == "Normal Name"
    assert neutralize_formula(1500.0) == 1500.0


def test_password_hashing_and_jwt_roundtrip() -> None:
    """REQ-001: Bcrypt >= 12 rounds up to 128 chars, and JWT claims match auth_spec."""
    long_pw = "S" * 128
    hashed = hash_password(long_pw)
    assert hashed.startswith("$2b$12$")
    assert verify_password(long_pw, hashed) is True
    assert verify_password(long_pw + "x", hashed) is False

    uid = uuid4()
    token, expires_in = create_access_token(
        user_id=uid,
        email="admin@classpulse.local",
        full_name="Admin User",
        role="admin",
    )
    assert expires_in == 480 * 60
    claims = decode_access_token(token)
    assert claims["sub"] == str(uid)
    assert claims["user_id"] == str(uid)
    assert claims["role"] == "admin"

    # Tampered token rejected
    tampered = token[:-4] + "abcd"
    with pytest.raises(jwt.PyJWTError):
        decode_access_token(tampered)

"""Timezone, normalization, billing cycle clamping, WhatsApp URL, and formula safety helpers."""

import calendar
import re
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any
from urllib.parse import quote
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")
CANONICAL_PHONE_RE = re.compile(r"^[0-9]{10}$")
FEE_MONTH_RE = re.compile(r"^20[0-9]{2}-(0[1-9]|1[0-2])$")
MIN_OPERATIONAL_DATE = date(2000, 1, 1)
FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r", "\n")


def now_ist() -> datetime:
    """Return current timezone-aware datetime in Asia/Kolkata."""
    return datetime.now(IST)


def today_ist() -> date:
    """Return current calendar date in Asia/Kolkata."""
    return now_ist().date()


def current_month_ist() -> str:
    """Return current YYYY-MM string in Asia/Kolkata."""
    return today_ist().strftime("%Y-%m")


def normalize_whitespace(value: str) -> str:
    """Trim leading/trailing whitespace and collapse internal consecutive spaces."""
    return re.sub(r"\s+", " ", value.strip())


def normalize_name(value: str) -> str:
    """Return normalized lowercase single-spaced string for uniqueness comparisons."""
    return normalize_whitespace(value).lower()


def normalize_indian_phone(raw_phone: str) -> str:
    """Normalize a phone input to canonical 10-digit Indian mobile digits or raise ValueError."""
    cleaned = re.sub(r"[\s\-()]", "", raw_phone.strip())
    if cleaned.startswith("+"):
        cleaned = cleaned[1:]
    if len(cleaned) > 10 and cleaned.startswith("91"):
        cleaned = cleaned[2:]
    if len(cleaned) == 11 and cleaned.startswith("0"):
        cleaned = cleaned[1:]
    if not CANONICAL_PHONE_RE.fullmatch(cleaned):
        raise ValueError("Parent WhatsApp number must normalize to exactly 10 digits.")
    return cleaned


def parse_fee_month(fee_month: str) -> tuple[int, int]:
    """Parse YYYY-MM (years 2000..2099) into (year, month)."""
    if not FEE_MONTH_RE.fullmatch(fee_month):
        raise ValueError("fee_month must match YYYY-MM (2000-2099).")
    year_str, month_str = fee_month.split("-")
    year, month = int(year_str), int(month_str)
    if not (2000 <= year <= 2099):
        raise ValueError("fee_month year must be between 2000 and 2099.")
    return year, month


def month_start_end(fee_month: str) -> tuple[date, date]:
    """Return (first_day, last_day) dates for a YYYY-MM string."""
    year, month = parse_fee_month(fee_month)
    last_day = calendar.monthrange(year, month)[1]
    return date(year, month, 1), date(year, month, last_day)


def clamp_billing_due_date(fee_month: str, billing_cycle_day: int) -> date:
    """Clamp billing_cycle_day (1-31) to the last day of fee_month."""
    year, month = parse_fee_month(fee_month)
    last_day = calendar.monthrange(year, month)[1]
    clamped_day = min(billing_cycle_day, last_day)
    return date(year, month, clamped_day)


def is_month_overdue(
    fee_month: str,
    billing_cycle_day: int,
    balance_remaining: Decimal,
    reference_date: date | None = None,
) -> tuple[bool, date, int]:
    """Evaluate billing_cycle_clamping_rule: overdue when reference_date > clamped_due_date + 7 days.

    Returns (is_overdue, clamped_due_date, days_past_due).
    """
    ref = reference_date or today_ist()
    due_date = clamp_billing_due_date(fee_month, billing_cycle_day)
    days_past_due = (ref - due_date).days
    overdue = balance_remaining > Decimal("0.00") and days_past_due > 7
    return overdue, due_date, days_past_due


def iter_months_inclusive(
    start_date: date, end_month_str: str, max_months: int = 1200
) -> list[str]:
    """Generate YYYY-MM strings from max(start_date, 2000-01-01) through end_month_str inclusive."""
    end_year, end_month = parse_fee_month(end_month_str)
    effective_start = max(start_date, MIN_OPERATIONAL_DATE)
    cur_year, cur_month = effective_start.year, effective_start.month
    months: list[str] = []
    while (cur_year, cur_month) <= (end_year, end_month) and len(months) < max_months:
        months.append(f"{cur_year:04d}-{cur_month:02d}")
        if cur_month == 12:
            cur_year += 1
            cur_month = 1
        else:
            cur_month += 1
    return months


def build_whatsapp_url(parent_whatsapp: str, message: str) -> str:
    """Construct zero-cost https://wa.me/91<10_digit_number>?text=<url_encoded_message>."""
    encoded = quote(message, safe="")
    return f"https://wa.me/91{parent_whatsapp}?text={encoded}"


def neutralize_formula(value: Any) -> Any:
    """Prefix string values starting with formula triggers (including after whitespace) with a single quote."""
    if isinstance(value, str) and len(value) > 0:
        if value[0] in FORMULA_PREFIXES or value.lstrip().startswith(("=", "+", "-", "@")):
            return f"'{value}"
    return value


def escape_ilike(term: str) -> str:
    """Escape SQL LIKE/ILIKE wildcard characters (\\, %, _) for literal substring search."""
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def ist_day_bounds_to_utc(day: date) -> tuple[datetime, datetime]:
    """Return [start_of_day_utc, end_of_day_utc_exclusive) for an IST calendar date."""
    start_ist = datetime(day.year, day.month, day.day, 0, 0, 0, tzinfo=IST)
    end_ist = start_ist + timedelta(days=1)
    return start_ist.astimezone(ZoneInfo("UTC")), end_ist.astimezone(ZoneInfo("UTC"))


def format_fee_month(ym: str) -> str:
    """Format 'YYYY-MM' (e.g. '2026-12') as human-readable 'December - 2026'."""
    return datetime.strptime(ym, "%Y-%m").strftime("%B - %Y")


def format_display_date(iso_date: date | str) -> str:
    """Format a date or 'YYYY-MM-DD' string (e.g. '2026-12-10') as '10-12-2026'."""
    if isinstance(iso_date, str):
        parsed = datetime.strptime(iso_date, "%Y-%m-%d").date()
        return parsed.strftime("%d-%m-%Y")
    return iso_date.strftime("%d-%m-%Y")
